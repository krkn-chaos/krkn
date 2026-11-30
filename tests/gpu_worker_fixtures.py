# Copyright 2026 The Krkn Authors
# SPDX-License-Identifier: Apache-2.0

"""Fixtures shared by the GPU worker lifecycle tests."""

from krkn_lib.gpu.models import Availability, GpuSnapshot, Measurement

from krkn.scenario_plugins.gpu.runtime.common import Device, MIB

UUID0 = "GPU-00000000-0000-0000-0000-000000000001"
UUID1 = "GPU-00000000-0000-0000-0000-000000000002"
TOTAL = 1024 * MIB
FREE = 512 * MIB


class FakeSmi:
    def __init__(self, device_uuids=(UUID0, UUID1)):
        self.metadata = {
            uuid: (index, TOTAL, "Default")
            for index, uuid in enumerate(device_uuids)
        }
        self.free = {uuid: FREE for uuid in device_uuids}
        self.snapshot_calls = []

    def devices(self, *, deadline, clock):
        return {
            uuid: Device(index, index, uuid, total, mode)
            for uuid, (index, total, mode) in self.metadata.items()
        }

    def snapshot(self, fields, device_uuids=None, timeout_seconds=10.0):
        self.snapshot_calls.append((tuple(fields), tuple(device_uuids or ()), timeout_seconds))
        measurements = []
        selected = None if device_uuids is None else set(device_uuids)
        for uuid, values in self.metadata.items():
            if selected is not None and uuid not in selected:
                continue
            field_values = {
                "memory_total_bytes": values[1],
                "memory_free_bytes": self.free[uuid],
                "memory_used_bytes": values[1] - self.free[uuid],
                "gpu_utilization_percent": 37.5,
            }
            for field in fields:
                measurements.append(Measurement(
                    device_uuid=uuid,
                    scope="physical_gpu",
                    field=field,
                    value=field_values[field],
                    unit="percent" if field == "gpu_utilization_percent" else "bytes",
                    value_type="float" if field == "gpu_utilization_percent" else "integer",
                    source="local:nvidia-smi",
                    observed_at="2026-01-01T00:00:00Z",
                    status=Availability.AVAILABLE,
                ))
        return GpuSnapshot(None, "2026-01-01T00:00:00Z", measurements)


def base_env(**changes):
    environ = {
        "GPU_FAULT_TYPE": "vram-pressure",
        "GPU_IDS": "all",
        "GPU_VRAM": "1Mi",
        "GPU_DURATION": "0.02",
        "GPU_SETUP_TIMEOUT": "1",
        "GPU_RECOVERY_TIMEOUT": "1",
        "GPU_MEMORY_RESERVE": "1Mi",
        "GPU_TARGET_PODS": "[]",
    }
    environ.update(changes)
    return environ
