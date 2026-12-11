# Copyright 2026 The Krkn Authors
# SPDX-License-Identifier: Apache-2.0

"""Threaded CUDA workload lifecycle for VRAM and compute pressure."""

import os
from dataclasses import replace

from krkn_lib.gpu.models import Availability

from . import common, devices
from .compute import ComputeLoad
from .cuda import CudaDriver
from .memory import Allocation
from .parameters import csv_values, memory_bytes
from .worker_support import (
    _capture_snapshot, _emit, _per_gpu, _record_observation_error,
    _select_worker_devices, _settings, _wait_for_start,
)


def _requested_sizes(vram, selected):
    values = _per_gpu(csv_values(vram), len(selected), "GPU_VRAM")
    return [memory_bytes(value, device.total_bytes) for value, device in zip(values, selected)]


def _discover_cuda_devices(driver, smi, settings, pods_loader, deadline, clock):
    """Match CUDA-visible devices to their host indices before selection."""
    nvidia_devices = smi.devices(deadline=deadline, clock=clock)
    cuda_devices = driver.devices()
    discovered = []
    for _, cuda_device_id, uuid in cuda_devices:
        normalized = devices.normalize_uuid(uuid)
        if normalized not in nvidia_devices:
            if settings.gpu_ids is not None or settings.targets:
                # A CUDA-only device cannot match an explicitly selected physical GPU.
                continue
            raise common.WorkerError(f"CUDA GPU {normalized} is missing from nvidia-smi")
        discovered.append(replace(nvidia_devices[normalized], ordinal=cuda_device_id))
    selected = _select_worker_devices(discovered, settings, pods_loader, deadline, clock)
    for device in selected:
        if device.compute_mode != "Default":
            raise common.WorkerError(f"unsupported compute mode on {device.uuid}: {device.compute_mode}")
    return selected


def _check_errors(jobs, stage):
    for job in jobs:
        if job.error is not None:
            raise common.WorkerError(
                f"GPU {job.device.uuid} worker failed {stage}: {job.error}"
            ) from job.error


def _await_ready(jobs, deadline, clock):
    while True:
        _check_errors(jobs, "during setup")
        remaining = deadline - clock()
        if remaining <= 0:
            raise common.WorkerError("GPU setup timed out")
        if all(job.ready.is_set() for job in jobs):
            if clock() >= deadline:
                raise common.WorkerError("GPU setup timed out")
            break
        for job in jobs:
            if not job.ready.is_set():
                job.ready.wait(min(0.05, remaining))
                break
    _check_errors(jobs, "during setup")
    return [job.ready_stats for job in jobs]


def _snapshot_available(snapshot, selected, field):
    available = {
        measurement.device_uuid
        for measurement in snapshot.measurements
        if measurement.scope == "physical_gpu"
        and measurement.field == field
        and measurement.status == Availability.AVAILABLE
    }
    return all(device.uuid in available for device in selected)


def _memory_samples(snapshot, selected):
    measurements = {}
    for measurement in snapshot.measurements:
        if measurement.scope != "physical_gpu" or measurement.field not in devices.MEMORY_FIELDS:
            continue
        uuid = measurement.device_uuid
        value = measurement.value
        if (
            uuid is None
            or measurement.status != Availability.AVAILABLE
            or isinstance(value, bool)
            or not isinstance(value, int)
            or value < 0
        ):
            continue
        measurements.setdefault(uuid, {})[measurement.field] = value
    records = []
    for device in selected:
        values = measurements.get(device.uuid, {})
        if any(field not in values for field in devices.MEMORY_FIELDS):
            raise common.WorkerError(f"nvidia-smi cannot observe selected GPU {device.uuid}")
        records.append({
            "uuid": device.uuid,
            "total_bytes": values["memory_total_bytes"],
            "free_bytes": values["memory_free_bytes"],
            "used_bytes": values["memory_used_bytes"],
        })
    return records


def _memory_by_uuid(snapshot, selected):
    return {
        record["uuid"]: record
        for record in _memory_samples(snapshot, selected)
    }



def _compute_samples(jobs, elapsed):
    records = [job.sample(elapsed) for job in jobs]
    return records if all(record["batches_completed"] for record in records) else None


def _hold(jobs, fault, started, deadline, observe, observations, observation_errors,
          emit, sleep, clock):
    next_observation = started
    last_records = None
    while (now := clock()) < deadline:
        _check_errors(jobs, "during hold")
        if now >= next_observation:
            elapsed = now - started
            records = observe(elapsed, max(0.0, deadline - now))
            if records is not None:
                last_records = records
            if last_records is not None:
                payload = {
                    "phase": "holding",
                    "fault_type": fault,
                    "elapsed_seconds": elapsed,
                    "gpus": last_records,
                    "observation_errors": dict(observation_errors),
                }
                if "holding" in observations:
                    payload["observations"] = {"holding": observations["holding"]}
                _emit(emit, payload)
            next_observation = clock() + (
                5.0 if records is not None or fault == "vram-pressure" else 0.05
            )
        sleep(max(0.0, min(0.2, min(deadline, next_observation) - clock())))


def _stop_and_join(jobs, deadline, clock):
    for job in jobs:
        job.stop()
    for job in jobs:
        if job.ident is not None:
            job.join(max(0.0, deadline - clock()))


def _collect_cleanup_stats(jobs):
    return {
        job.device.uuid: {
            **job.cleanup_stats,
            "cleanup_errors": list(job.cleanup_stats["cleanup_errors"]),
        }
        for job in jobs
    }


def _cleanup_errors(jobs):
    errors = []
    for job in jobs:
        uuid = job.device.uuid
        errors.extend(f"{uuid}: {error}" for error in job.cleanup_stats["cleanup_errors"])
        if job.error is not None:
            errors.append(f"{uuid}: worker failed: {job.error}")
        if job.is_alive():
            errors.append(f"{uuid}: cleanup exceeded GPU_RECOVERY_TIMEOUT")
    return errors


def _error_gpu_stats(jobs):
    records = []
    for job in jobs:
        record = {"uuid": job.device.uuid, **(job.ready_stats or {})}
        cleanup = job.cleanup_stats
        requested = getattr(job, "requested_bytes", None)
        if requested is not None:
            record["requested_bytes"] = requested
        if "freed_bytes" in cleanup:
            record["freed_bytes"] = cleanup["freed_bytes"]
        for source, target in (
            ("post_release_free_bytes", "post_release_cuda_free_bytes"),
            ("post_release_total_bytes", "post_release_cuda_total_bytes"),
            ("small_allocation_bytes", "small_allocation_bytes"),
        ):
            if source in cleanup:
                record[target] = cleanup[source]
        if cleanup.get("cleanup_errors"):
            record["cleanup_errors"] = list(cleanup["cleanup_errors"])
        records.append(record)
    return records


def _complete(allocations, selected, requested_sizes, baseline, final):
    released = []
    for allocation, device, requested in zip(allocations, selected, requested_sizes):
        cleanup = allocation.cleanup_stats
        if cleanup["freed_bytes"] != requested:
            raise common.WorkerError(
                f"GPU {allocation.device.uuid} freed {cleanup['freed_bytes']} of {requested} requested bytes"
            )
        if cleanup.get("small_allocation_bytes", 0) < min(common.SMALL_ALLOCATION_BYTES, allocation.reserve_bytes):
            raise common.WorkerError(f"GPU {allocation.device.uuid} post-release CUDA allocation probe was too small")
        before = baseline[device.uuid]["free_bytes"]
        after = final[device.uuid]["free_bytes"]
        delta = after - before
        tolerance = max(allocation.reserve_bytes, int(requested * 0.10))
        released.append({
            **allocation.ready_stats,
            "requested_bytes": requested,
            "freed_bytes": cleanup["freed_bytes"],
            "post_release_free_bytes": after,
            "baseline_free_bytes": before,
            "free_delta_bytes": delta,
            "free_delta_tolerance_bytes": tolerance,
            "post_release_cuda_free_bytes": cleanup.get("post_release_free_bytes"),
            "post_release_cuda_total_bytes": cleanup.get("post_release_total_bytes"),
            "small_allocation_bytes": cleanup.get("small_allocation_bytes"),
            "free_delta_within_tolerance": abs(delta) <= tolerance,
        })
    return {"phase": "complete", "gpus": released}


def run_load_worker(environ, driver, smi, pods_loader, emit, sleep, clock, start_file):
    """Run VRAM or compute pressure after release and verify CUDA cleanup."""
    jobs = []
    observations = {}
    observation_errors = {}
    recovery_timeout = common.DEFAULT_RECOVERY_TIMEOUT
    recovery_deadline = None
    try:
        settings = _settings(environ)
        recovery_timeout = settings.recovery_timeout
        setup_deadline = clock() + settings.setup_timeout
        driver = CudaDriver() if driver is None else driver
        smi = devices.NvidiaSmi() if smi is None else smi
        selected = _discover_cuda_devices(driver, smi, settings, pods_loader, setup_deadline, clock)
        requested_sizes = (
            _requested_sizes(settings.vram, selected)
            if settings.fault == "vram-pressure"
            else None
        )
        duty_cycles = (
            _per_gpu(settings.duty_cycles, len(selected), "GPU_COMPUTE_DUTY_CYCLE")
            if settings.fault == "compute-pressure"
            else None
        )
        if os.path.exists(start_file):
            os.unlink(start_file)
        _emit(emit, {
            "phase": "ready",
            "fault_type": settings.fault,
            "gpus": [{"uuid": device.uuid, "index": device.index} for device in selected],
            "observation_errors": dict(observation_errors),
        })
        _wait_for_start(start_file, setup_deadline, sleep, clock)

        baseline_snapshot = _capture_snapshot(
            smi, selected, "baseline", setup_deadline - clock(), observation_errors,
        )
        observations["baseline"] = baseline_snapshot.to_dict()
        baseline = None
        if settings.fault == "vram-pressure":
            try:
                baseline = _memory_by_uuid(baseline_snapshot, selected)
            except common.WorkerError as exc:
                _record_observation_error(observation_errors, "baseline", exc)
                raise
        if settings.fault == "vram-pressure":
            jobs = [
                Allocation(driver, device, requested, settings.reserve_bytes)
                for device, requested in zip(selected, requested_sizes)
            ]

            def observe(_elapsed, timeout_seconds):
                snapshot = _capture_snapshot(
                    smi, selected, "holding", timeout_seconds, observation_errors,
                )
                try:
                    records = _memory_samples(snapshot, selected)
                except common.WorkerError as exc:
                    _record_observation_error(observation_errors, "holding", exc)
                    return None
                observations["holding"] = snapshot.to_dict()
                return records
        else:
            driver.bind_compute()
            jobs = [
                ComputeLoad(driver, device, duty_cycle, clock)
                for device, duty_cycle in zip(selected, duty_cycles)
            ]

            def observe(elapsed, timeout_seconds):
                records = _compute_samples(jobs, elapsed)
                if records is not None:
                    snapshot = _capture_snapshot(
                        smi, selected, "holding", timeout_seconds, observation_errors,
                    )
                    if _snapshot_available(snapshot, selected, "gpu_utilization_percent"):
                        observations["holding"] = snapshot.to_dict()
                    else:
                        _record_observation_error(
                            observation_errors,
                            "holding",
                            "nvidia-smi cannot observe selected GPU utilization",
                        )
                return records
        for job in jobs:
            if clock() >= setup_deadline:
                raise common.WorkerError("GPU setup timed out")
            job.start()
        ready_stats = _await_ready(jobs, setup_deadline, clock)
        _emit(emit, {
            "phase": "started",
            "fault_type": settings.fault,
            "gpus": ready_stats,
            "observations": dict(observations),
            "observation_errors": dict(observation_errors),
        })
        started = clock()
        deadline = started + settings.duration
        if settings.fault == "compute-pressure":
            for job in jobs:
                job.start_load(deadline)
        _hold(
            jobs, settings.fault, started, deadline, observe, observations,
            observation_errors, emit, sleep, clock,
        )
        recovery_deadline = clock() + recovery_timeout
        _stop_and_join(jobs, recovery_deadline, clock)
        _check_errors(jobs, "during cleanup")
        errors = _cleanup_errors(jobs)
        if errors:
            raise common.WorkerError("; ".join(errors))
        after_release = _capture_snapshot(
            smi, selected, "after_release", recovery_deadline - clock(), observation_errors,
        )
        observations["after_release"] = after_release.to_dict()
        if settings.fault == "vram-pressure":
            try:
                final = _memory_by_uuid(after_release, selected)
            except common.WorkerError as exc:
                _record_observation_error(observation_errors, "after_release", exc)
                raise
            complete = _complete(jobs, selected, requested_sizes, baseline, final)
        else:
            records = [job.sample(settings.duration) for job in jobs]
            for record in records:
                if not record["batches_completed"]:
                    raise common.WorkerError(f"GPU {record['uuid']} completed no compute batches")
            complete = {"phase": "complete", "gpus": records}
        complete["fault_type"] = settings.fault
        complete["observations"] = dict(observations)
        complete["observation_errors"] = dict(observation_errors)
        _emit(emit, complete)
        return complete
    except BaseException as exc:
        if recovery_deadline is None:
            recovery_deadline = clock() + recovery_timeout
        _stop_and_join(jobs, recovery_deadline, clock)
        cleanup = _collect_cleanup_stats(jobs)
        errors = _cleanup_errors(jobs)
        message = str(exc) or exc.__class__.__name__
        record = {
            "phase": "error",
            "message": message,
            "cleanup": cleanup,
            "cleanup_errors": errors,
            "gpus": _error_gpu_stats(jobs),
            "observations": dict(observations),
            "observation_errors": dict(observation_errors),
        }
        _emit(emit, record)
        raise common.WorkerError(message) from exc
