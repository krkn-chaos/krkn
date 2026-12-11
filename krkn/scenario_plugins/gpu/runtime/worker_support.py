# Copyright 2026 The Krkn Authors
# SPDX-License-Identifier: Apache-2.0

"""Settings, release marker, and telemetry shared by GPU worker lifecycles."""

import json
import os
from dataclasses import dataclass

from krkn_lib.gpu.models import GpuSnapshot, utc_now

from . import common, devices
from .parameters import (
    DEFAULT_MEMORY_RESERVE,
    compute_duty_cycle_values,
    memory_reserve_bytes,
    parse_gpu_ids,
    positive_float,
    validate_fault,
)


_SNAPSHOT_FIELDS = (*devices.MEMORY_FIELDS, "gpu_utilization_percent")
_SNAPSHOT_TIMEOUT_SECONDS = 5.0


def _error_snapshot(message="GPU observation failed"):
    return GpuSnapshot(None, utc_now(), [], [message])


def _record_observation_error(observation_errors, phase, message):
    errors = observation_errors.setdefault(phase, [])
    message = str(message)
    if message not in errors:
        errors.append(message)


def _capture_snapshot(smi, selected, phase, timeout_seconds, observation_errors, fields=_SNAPSHOT_FIELDS):
    timeout_seconds = max(0.0, min(_SNAPSHOT_TIMEOUT_SECONDS, timeout_seconds))
    if timeout_seconds <= 0:
        snapshot = _error_snapshot("GPU observation timed out")
    else:
        try:
            snapshot = smi.snapshot(
                fields,
                device_uuids=[device.uuid for device in selected],
                timeout_seconds=timeout_seconds,
            )
        except Exception as exc:
            snapshot = _error_snapshot()
            _record_observation_error(observation_errors, phase, exc)
    for error in snapshot.errors:
        _record_observation_error(observation_errors, phase, error)
    return snapshot


@dataclass(frozen=True)
class _Settings:
    fault: str
    gpu_ids: list[str] | None
    vram: str | None
    duty_cycles: list[int] | None
    duration: float
    setup_timeout: float
    recovery_timeout: float
    reserve_bytes: int | None
    targets: list
    resource_name: str


def _worker_timings(environ) -> tuple[float, float, float]:
    return (
        positive_float(
            environ.get("GPU_SETUP_TIMEOUT"), "GPU_SETUP_TIMEOUT", default=common.DEFAULT_SETUP_TIMEOUT,
        ),
        positive_float(environ.get("GPU_DURATION"), "GPU_DURATION"),
        positive_float(
            environ.get("GPU_RECOVERY_TIMEOUT"), "GPU_RECOVERY_TIMEOUT", default=common.DEFAULT_RECOVERY_TIMEOUT,
        ),
    )


def _settings(environ):
    try:
        fault = validate_fault(environ.get("GPU_FAULT_TYPE", ""))
        gpu_ids = parse_gpu_ids(environ.get("GPU_IDS", "all"))
        vram = duty_cycles = reserve_bytes = None
        if fault == "vram-pressure":
            vram = environ.get("GPU_VRAM")
            if not vram:
                raise common.WorkerError("GPU_VRAM is required")
            reserve = environ.get("GPU_MEMORY_RESERVE", DEFAULT_MEMORY_RESERVE)
            reserve_bytes = memory_reserve_bytes(reserve, "GPU_MEMORY_RESERVE")
        elif fault == "compute-pressure":
            duty_cycles = compute_duty_cycle_values(environ.get("GPU_COMPUTE_DUTY_CYCLE"))
        setup_timeout, duration, recovery_timeout = _worker_timings(environ)
        return _Settings(
            fault=fault,
            gpu_ids=gpu_ids,
            vram=vram,
            duty_cycles=duty_cycles,
            duration=duration,
            setup_timeout=setup_timeout,
            recovery_timeout=recovery_timeout,
            reserve_bytes=reserve_bytes,
            targets=devices.parse_targets(environ.get("GPU_TARGET_PODS", "[]")),
            resource_name=environ.get("GPU_RESOURCE_NAME", common.DEFAULT_GPU_RESOURCE_NAME),
        )
    except ValueError as exc:
        raise common.WorkerError(str(exc)) from exc


def _select_worker_devices(visible, settings, pods_loader, deadline, clock):
    remaining = deadline - clock()
    if remaining <= 0:
        raise common.WorkerError("GPU discovery exceeded GPU_SETUP_TIMEOUT")
    allocated = (
        pods_loader(settings.targets, resource_name=settings.resource_name, timeout=min(10.0, remaining))
        if settings.targets else None
    )
    return devices.select_devices(visible, settings.gpu_ids, allocated)


def _emit(emit, record):
    emit(json.dumps(record, separators=(",", ":"), sort_keys=True))


def _per_gpu(values, count, name):
    if len(values) == 1:
        return values * count
    if len(values) != count:
        raise common.WorkerError(f"{name} has {len(values)} values for {count} selected GPUs")
    return values


def _wait_for_start(start_file, deadline, sleep, clock, stop_file=None):
    while (remaining := deadline - clock()) > 0:
        if stop_file and stop_file.exists():
            raise common.WorkerCancelled("GPU worker cancelled before release")
        if os.path.exists(start_file):
            if clock() < deadline:
                return
            break
        sleep(min(0.1, remaining))
    raise common.WorkerError("common GPU start barrier timed out")

