# Copyright 2026 The Krkn Authors
# SPDX-License-Identifier: Apache-2.0

"""NVML policy lifecycle for SM clock and power limits."""

from pathlib import Path

from krkn_lib.gpu.models import Availability

from . import common, devices
from .limits import LimitControl
from .parameters import clock_mhz_values, power_limit_w_values
from .worker_support import (
    _capture_snapshot, _emit, _per_gpu, _select_worker_devices, _settings, _wait_for_start,
)


_CLOCK_FIELDS = (
    "sm_clock_mhz", "memory_clock_mhz", "power_limit_w", "power_draw_w",
    "gpu_temperature_c", "gpu_utilization_percent",
)
_POWER_FIELDS = (*_CLOCK_FIELDS, "power_enforced_limit_w", "sw_power_cap_active")


def run_limit_worker(environ, smi, pods_loader, emit, sleep, clock, start_file):
    """Apply a clock or power limit after release and restore policy on exit."""
    fault = environ["GPU_FAULT_TYPE"]
    power = fault == "power-limit"
    backend = LimitControl(fault)
    stop_file = Path(f"{start_file}-stop")
    observations, errors, records, restorations = {}, {}, {}, {}
    limit_targets, original_power_limits = {}, {}
    attempted = []
    failure = None

    def event(phase, **extra):
        _emit(emit, {
            "phase": phase, "fault_type": fault, "gpus": list(records.values()),
            "observations": dict(observations), "observation_errors": dict(errors),
            **extra,
        })

    def snapshot(phase, deadline):
        fields = _POWER_FIELDS if power else _CLOCK_FIELDS
        result = _capture_snapshot(smi, selected, phase, deadline - clock(), errors, fields)
        observations[phase] = result.to_dict()
        return result

    def verify_power_limit(uuid, target, record, deadline):
        deadline = min(deadline, clock() + 5)
        last_readback = "no successful readback"
        read_error = None
        while (remaining := deadline - clock()) > 0:
            if stop_file.exists():
                raise common.WorkerCancelled(f"GPU {fault} fault cancelled")
            try:
                configured, enforced = backend.call("read", uuid, remaining)
            except common.WorkerError as exc:
                read_error = exc
                break
            configured_w, enforced_w = configured / 1000, enforced / 1000
            record.update(applied_power_limit_w=configured_w, enforced_power_limit_w=enforced_w)
            if configured == enforced == target:
                return
            last_readback = f"configured {configured_w:g} W, enforced {enforced_w:g} W"
            sleep(max(0, min(0.2, deadline - clock())))
        reason = f"NVML read failed: {read_error}" if read_error else "verification timed out"
        raise common.WorkerError(
            f"GPU {uuid}: {target / 1000:g} W power cap not verified ({reason}; last NVML readback: {last_readback})"
        ) from read_error

    def restore_power_limit(uuid, deadline):
        original, original_enforced = original_power_limits[uuid]
        restored = backend.call("restore", uuid, min(5, deadline - clock()), original)
        last_readback = f"configured {restored} mW, enforced not yet read"
        while (remaining := deadline - clock()) > 0:
            configured, enforced = backend.call("read", uuid, remaining)
            if (configured, enforced) == (original, original_enforced):
                return
            last_readback = f"configured {configured} mW, enforced {enforced} mW"
            sleep(max(0, min(0.2, deadline - clock())))
        raise common.WorkerError(
            f"GPU {uuid}: expected configured {original} mW and enforced "
            f"{original_enforced} mW after restore; last NVML readback: {last_readback}"
        )

    try:
        settings = _settings(environ)
        setup_deadline = clock() + settings.setup_timeout
        smi = devices.NvidiaSmi() if smi is None else smi
        targets = settings.targets
        resource = settings.resource_name
        visible = list(smi.devices(deadline=setup_deadline, clock=clock).values())
        selected = _select_worker_devices(visible, settings, pods_loader, setup_deadline, clock)
        env_name, parse = (
            ("GPU_POWER_LIMIT_W", power_limit_w_values) if power
            else ("GPU_CLOCK_MHZ", clock_mhz_values)
        )
        values = _per_gpu(parse(environ.get(env_name)), len(selected), env_name)
        for device, requested in zip(selected, values, strict=True):
            uuid = device.uuid
            if device.compute_mode != "Default":
                raise common.WorkerError(f"unsupported compute mode on {uuid}: {device.compute_mode}")
            record = {"uuid": uuid, "index": device.index}
            if power:
                minimum, maximum, original, enforced = backend.call("inspect", uuid, min(5, setup_deadline - clock()))
                target = requested * 1000
                if not 0 < minimum <= original <= maximum or enforced <= 0:
                    raise common.WorkerError(f"GPU {uuid}: unusable power limits reported by NVML")
                if not minimum <= target <= maximum:
                    raise common.WorkerError(f"GPU {uuid}: {requested} W is outside {minimum / 1000:g}–{maximum / 1000:g} W")
                if target >= min(original, enforced):
                    raise common.WorkerError(f"GPU {uuid}: {requested} W must lower the current power limit")
                original_power_limits[uuid] = original, enforced
                record.update(
                    requested_power_limit_w=requested, original_power_limit_w=original / 1000,
                    original_enforced_power_limit_w=enforced / 1000,
                    min_power_limit_w=minimum / 1000, max_power_limit_w=maximum / 1000,
                )
            else:
                maximum, supported = backend.call("inspect", uuid, min(5, setup_deadline - clock()))
                if requested > maximum:
                    raise common.WorkerError(f"GPU {uuid}: {requested} MHz exceeds maximum {maximum} MHz")
                target = max((mhz for mhz in supported if 0 < mhz <= requested), default=None)
                if target is None:
                    raise common.WorkerError(f"GPU {uuid}: no supported SM clock at or below {requested} MHz")
                record.update(requested_sm_clock_mhz=requested, max_sm_clock_mhz=maximum, clock_target_observed=False)
            limit_targets[uuid] = target
            records[uuid] = record
            restorations[uuid] = {"status": "not_needed"}

        Path(start_file).unlink(missing_ok=True)
        event("ready")
        _wait_for_start(start_file, setup_deadline, sleep, clock, stop_file)
        devices.require_exclusive_gpus(visible, selected, targets, resource, min(5, setup_deadline - clock()))
        snapshot("baseline", setup_deadline)
        for uuid, record in records.items():
            if stop_file.exists():
                raise common.WorkerCancelled(f"GPU {fault} fault cancelled")
            if clock() >= setup_deadline:
                raise common.WorkerError(f"GPU {fault} setup timed out")
            attempted.append(uuid)
            target = limit_targets[uuid]
            backend.call("set", uuid, min(5, setup_deadline - clock()), target)
            if power:
                verify_power_limit(uuid, target, record, setup_deadline)
            else:
                record["applied_sm_clock_mhz"] = target
        deadline = clock() + settings.duration
        event("started")
        while clock() < deadline and not stop_file.exists():
            at_target = set()
            for measurement in snapshot("holding", deadline).measurements:
                uuid = measurement.device_uuid
                if uuid not in records or measurement.scope != "physical_gpu" or measurement.status != Availability.AVAILABLE:
                    continue
                record = records[uuid]
                if power and measurement.field == "sw_power_cap_active":
                    record["power_throttle_observed"] = record.get("power_throttle_observed", False) or measurement.value
                elif not power and measurement.field == "sm_clock_mhz" and measurement.value == record["applied_sm_clock_mhz"]:
                    record["clock_target_observed"] = True
                    at_target.add(uuid)
            if (power or len(at_target) == len(records)) and clock() < deadline and not stop_file.exists():
                event("holding")
            sample_at = min(clock() + 1, deadline)
            while clock() < sample_at and not stop_file.exists():
                sleep(max(0, min(0.2, sample_at - clock())))
        if stop_file.exists():
            raise common.WorkerCancelled(f"GPU {fault} fault cancelled")
        if not power and not all(record["clock_target_observed"] for record in records.values()):
            raise common.WorkerError("applied SM clocks were not observed on all selected GPUs")
    except BaseException as exc:
        failure = exc
    finally:
        if attempted:
            recovery_deadline = clock() + settings.recovery_timeout
            for i, uuid in enumerate(attempted):
                restoration = restorations[uuid]
                try:
                    now = clock()
                    budget = (recovery_deadline - now) / (len(attempted) - i)
                    if power:
                        restore_power_limit(uuid, now + budget)
                        restoration["status"] = "verified"
                    else:
                        # NVML reset clears custom locks; it cannot restore the prior range.
                        backend.call("reset", uuid, min(5, budget))
                        restoration["status"] = "reset_acknowledged"
                except Exception as exc:
                    restoration.update(status="unverified", reason=str(exc))
                    failure = failure or exc
            snapshot("after_release", recovery_deadline)

    safe = all(item["status"] != "unverified" for item in restorations.values())
    details = {"device_restorations": restorations, "restoration_safe": safe}
    if failure is not None:
        event("error", message=str(failure) or type(failure).__name__, **details)
        raise common.WorkerError(str(failure)) from failure
    return_event = {
        "phase": "complete", "fault_type": fault, "gpus": list(records.values()),
        "observations": observations, "observation_errors": errors, **details,
    }
    _emit(emit, return_event)
    return return_event
