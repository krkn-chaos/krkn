# Copyright 2026 The Krkn Authors
# SPDX-License-Identifier: Apache-2.0

"""Unit tests for GPU parameter parsing, device discovery, and CUDA bindings."""

import os
import sys
import types
import unittest
from unittest import mock

from krkn_lib.gpu.models import GpuSnapshot

from krkn.scenario_plugins.gpu.runtime import cuda, devices, load_worker
from krkn.scenario_plugins.gpu.runtime.common import MIB, Device, WorkerError
from krkn.scenario_plugins.gpu.runtime.parameters import (
    compute_duty_cycle, csv_values, memory_bytes, memory_reserve_bytes, parse_gpu_ids, positive_float, validate_fault,
)
from tests.gpu_worker_fixtures import FakeSmi, TOTAL, UUID0, UUID1, base_env


class ParameterTests(unittest.TestCase):
    def test_positive_float_rejects_invalid_timings(self):
        self.assertEqual(positive_float("0.25", "duration"), 0.25)
        self.assertEqual(positive_float(None, "setup-timeout", default=120), 120.0)
        for value in (None, True, "invalid", "NaN", "inf", -1, 0):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "duration"):
                positive_float(value, "duration")
        with self.assertRaisesRegex(ValueError, "duration"):
            positive_float(1 << 10000, "duration")

    def test_memory_reserve_requires_absolute_binary_size(self):
        self.assertEqual(memory_reserve_bytes("64Mi", "reserve"), 64 * MIB)
        for value in ("10%", "10% ", 64):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "reserve"):
                memory_reserve_bytes(value, "reserve")

    def test_csv_and_memory_units(self):
        self.assertEqual(csv_values(" GPU-0, 1 "), ["GPU-0", "1"])
        with self.assertRaises(ValueError):
            csv_values("GPU-0,,1")
        self.assertEqual(memory_bytes("12.5%", 8 * MIB), MIB)
        self.assertEqual(memory_bytes("2Gi", 8 * (1 << 30)), 2 * (1 << 30))
        for value in ("0%", "101%", "10", "-1Mi", "NaN%"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                memory_bytes(value, TOTAL)
        self.assertEqual(validate_fault("vram-pressure"), "vram-pressure")
        with self.assertRaises(ValueError):
            validate_fault("memory-clock-limit")

    def test_compute_duty_cycle(self):
        self.assertEqual(compute_duty_cycle("20%"), 20)
        self.assertEqual(compute_duty_cycle(100), 100)
        for value in (None, True, 0, "101%", "20.5%", "1%%"):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "GPU_COMPUTE_DUTY_CYCLE"):
                compute_duty_cycle(value)

    def test_selection_order_deduplication_and_target_restriction(self):
        candidates = [
            Device(0, 0, UUID0, TOTAL, "Default"),
            Device(1, 1, UUID1, TOTAL, "Default"),
            Device(2, 2, UUID0, TOTAL, "Default"),
        ]
        all_selected = devices.select_devices(candidates, parse_gpu_ids(" ALL "), None)
        self.assertEqual([device.uuid for device in all_selected], [UUID0, UUID1])
        explicit = devices.select_devices(candidates, parse_gpu_ids(f"{UUID1},{UUID0}"), None)
        self.assertEqual([device.uuid for device in explicit], [UUID1, UUID0])
        with self.assertRaisesRegex(WorkerError, "duplicate physical GPU"):
            devices.select_devices(candidates, ["0", UUID0], None)
        targets = devices.select_devices(candidates, None, [UUID0 + "::0", UUID0 + "::1"])
        self.assertEqual([device.uuid for device in targets], [UUID0])
        with self.assertRaises(WorkerError):
            devices.select_devices(candidates, ["1"], [UUID0])
        with self.assertRaises(WorkerError):
            devices.select_devices(candidates, None, ["MIG-GPU-00000000/1/2"])

    def test_targets_json_validation_and_podresources_filtering(self):
        targets = devices.parse_targets('[{"namespace":"ns","name":"pod"}]')
        self.assertEqual(targets, [("ns", "pod")])
        with self.assertRaises(WorkerError):
            devices.parse_targets("{}")
        pod = types.SimpleNamespace(
            namespace="ns", name="pod",
            containers=[types.SimpleNamespace(devices=[
                types.SimpleNamespace(resource_name="nvidia.com/gpu", device_ids=[UUID0]),
                types.SimpleNamespace(resource_name="nvidia.com/hostdev", device_ids=["nic-0"]),
            ])],
        )
        ignored = types.SimpleNamespace(namespace="other", name="pod", containers=pod.containers)
        response = types.SimpleNamespace(pod_resources=[ignored, pod])
        channel = types.SimpleNamespace(close=mock.Mock())
        grpc = types.SimpleNamespace(insecure_channel=mock.Mock(return_value=channel))
        pb2 = types.SimpleNamespace(ListPodResourcesRequest=lambda: object())

        class Stub:
            def __init__(self, _channel):
                pass

            def List(self, _request, timeout):
                self.timeout = timeout
                return response

        pb2_grpc = types.SimpleNamespace(PodResourcesListerStub=Stub)
        with mock.patch.dict(sys.modules, {"grpc": grpc, "podresources_pb2": pb2, "podresources_pb2_grpc": pb2_grpc}):
            self.assertEqual(devices.pod_resource_devices(targets, "/socket"), [UUID0])
            pod.containers[0].devices[0].resource_name = "nvidia.com/gpu.other"
            self.assertEqual(devices.pod_resource_devices(targets, "/socket"), [UUID0])
        pod.containers[0].devices[0].resource_name = "example.com/accelerator"
        with mock.patch.dict(sys.modules, {"grpc": grpc, "podresources_pb2": pb2, "podresources_pb2_grpc": pb2_grpc}):
            self.assertEqual(
                devices.pod_resource_devices(targets, "/socket", resource_name="example.com/accelerator"),
                [UUID0],
            )
        pod.containers[0].devices[0].resource_name = "nvidia.com/gpu"
        self.assertTrue(channel.close.called)
        response.pod_resources = []
        with mock.patch.dict(sys.modules, {"grpc": grpc, "podresources_pb2": pb2, "podresources_pb2_grpc": pb2_grpc}):
            with self.assertRaisesRegex(WorkerError, "missing"):
                devices.pod_resource_devices(targets, "/socket")
        targets_two = targets + [("ns", "other-pod")]
        no_gpu_pod = types.SimpleNamespace(namespace="ns", name="other-pod", containers=[])
        response.pod_resources = [pod, no_gpu_pod]
        with mock.patch.dict(sys.modules, {"grpc": grpc, "podresources_pb2": pb2, "podresources_pb2_grpc": pb2_grpc}):
            with self.assertRaisesRegex(WorkerError, "no GPU device allocations"):
                devices.pod_resource_devices(targets_two, "/socket")
        dra_container = types.SimpleNamespace(
            devices=pod.containers[0].devices,
            dynamic_resources=[object()],
        )
        response.pod_resources = [
            types.SimpleNamespace(namespace="ns", name="pod", containers=[dra_container])
        ]
        with mock.patch.dict(sys.modules, {"grpc": grpc, "podresources_pb2": pb2, "podresources_pb2_grpc": pb2_grpc}):
            with self.assertRaisesRegex(WorkerError, "unresolved DRA resources"):
                devices.pod_resource_devices(targets, "/socket")


class CudaBindingTests(unittest.TestCase):
    class Function:
        def __init__(self, fn):
            self.fn = fn

        def __call__(self, *args):
            return self.fn(*args)

    def test_driver_api_binding_and_allocation(self):
        class Library:
            pass

        library = Library()
        library.cuInit = self.Function(lambda _flags: 0)
        library.cuDeviceGetCount = self.Function(lambda out: setattr(out._obj, "value", 1) or 0)
        library.cuDeviceGet = self.Function(lambda out, ordinal: setattr(out._obj, "value", ordinal) or 0)

        def set_uuid(out, _device):
            out._obj.bytes[:] = bytes.fromhex("00000000000000000000000000000001")
            return 0

        library.cuDeviceGetUuid_v2 = self.Function(set_uuid)
        library.cuCtxCreate_v2 = self.Function(lambda out, _flags, _device: setattr(out._obj, "value", 99) or 0)
        library.cuCtxDestroy_v2 = self.Function(lambda _context: 0)

        def memory_info(free, total):
            free._obj.value, total._obj.value = 1024, 2048
            return 0

        library.cuMemGetInfo_v2 = self.Function(memory_info)
        library.cuMemAlloc_v2 = self.Function(lambda out, _size: setattr(out._obj, "value", 1234) or 0)
        library.cuMemFree_v2 = self.Function(lambda _pointer: 0)
        driver = cuda.CudaDriver(library=library)
        devices = driver.devices()
        self.assertEqual(devices[0][2], UUID0)
        device = Device(0, 0, UUID0, TOTAL, "Default")
        context = driver.create_context(device)
        self.assertEqual(context.value, 99)
        self.assertEqual(driver.memory_info(), (1024, 2048))
        self.assertEqual(driver.alloc(64), 1234)
        driver.free(1234)
        driver.destroy_context(context)

        library.cuMemAlloc_v2 = self.Function(lambda _out, _size: 2)
        driver = cuda.CudaDriver(library=library)
        with self.assertRaisesRegex(WorkerError, "CUDA error 2"):
            driver.alloc(1)
    def test_missing_cuda_library_reports_failure(self):
        with mock.patch.object(cuda.ctypes.util, "find_library", return_value=None), \
                mock.patch.object(cuda.glob, "glob", return_value=[]), \
                mock.patch.object(cuda.ctypes, "CDLL", side_effect=OSError("missing")):
            with self.assertRaisesRegex(WorkerError, "cannot load CUDA driver library"):
                cuda.CudaDriver()



class NvidiaSmiTests(unittest.TestCase):
    def test_discovery_does_not_start_another_query_after_setup_budget(self):
        run = mock.Mock(return_value=types.SimpleNamespace(
            returncode=0, stdout=f"{UUID0}, 0, 1024, Default\n", stderr="",
        ))
        smi = devices.NvidiaSmi(executable="nvidia-smi", run=run)
        clock = mock.Mock(side_effect=[0.5, 1.0])
        with self.assertRaisesRegex(WorkerError, "GPU_SETUP_TIMEOUT"):
            smi.devices(deadline=1.0, clock=clock)
        self.assertEqual(run.call_count, 1)
        self.assertEqual(run.call_args.kwargs["timeout"], 0.5)

    def test_discovery_and_snapshot_delegate_with_driver_setup(self):
        xml = (
            "<nvidia_smi_log><gpu><uuid>{}</uuid><mig_mode>"
            "<current_mig>Disabled</current_mig></mig_mode>"
            "<gpu_virtualization_mode><virtualization_mode>None</virtualization_mode>"
            "</gpu_virtualization_mode></gpu></nvidia_smi_log>"
        ).format(UUID0)

        def run(args, **kwargs):
            self.assertEqual(kwargs["timeout"], 10.0)
            if args[1].startswith("--query-gpu=uuid,index"):
                result = f"{UUID0}, 0, 1024, Default\n"
            elif args[1:3] == ["-q", "-x"]:
                result = xml
            elif args[1].startswith("--query-compute-apps"):
                result = "123, python\n"
            else:
                raise AssertionError(args)
            return types.SimpleNamespace(returncode=0, stdout=result, stderr="")

        smi = devices.NvidiaSmi(executable="nvidia-smi", run=run)
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(smi.devices()[UUID0].index, 0)
            snapshot = GpuSnapshot(None, "2026-01-01T00:00:00Z", [])
            with mock.patch(
                "krkn.scenario_plugins.gpu.runtime.devices.snapshot_local_gpus",
                return_value=snapshot,
            ) as local_snapshot:
                fields = ("gpu_utilization_percent",)
                self.assertIs(smi.snapshot(fields, [UUID0], timeout_seconds=4.0), snapshot)
            local_snapshot.assert_called_once_with(
                fields=fields, device_uuids=[UUID0], executable="nvidia-smi",
                run=run, timeout_seconds=4.0,
            )
            with mock.patch.object(
                smi, "_command", side_effect=[f"{UUID0}, 0, 1024, Default\n", xml.replace("Disabled", "Enabled"), ""],
            ):
                with self.assertRaisesRegex(WorkerError, "MIG is enabled"):
                    devices.select_devices(list(smi.devices().values()), [UUID0], None)
            with mock.patch.object(
                smi, "_command", side_effect=[f"{UUID0}, 0, 1024, Default\n", xml.replace("None", "Host VGPU"), ""],
            ):
                with self.assertRaisesRegex(WorkerError, "virtualized GPU mode"):
                    devices.select_devices(list(smi.devices().values()), [UUID0], None)
            with mock.patch.dict(os.environ, {"CUDA_MPS_PIPE_DIRECTORY": "/tmp/mps"}):
                with mock.patch.object(smi, "_command", side_effect=[f"{UUID0}, 0, 1024, Default\n", xml]):
                    with self.assertRaisesRegex(WorkerError, "CUDA MPS environment"):
                        smi.devices()

    def test_selecting_a_full_gpu_ignores_an_unselected_mig_gpu(self):
        xml = (
            "<nvidia_smi_log>"
            f"<gpu><uuid>{UUID0}</uuid><mig_mode><current_mig>Disabled</current_mig></mig_mode></gpu>"
            f"<gpu><uuid>{UUID1}</uuid><mig_mode><current_mig>Enabled</current_mig></mig_mode></gpu>"
            "</nvidia_smi_log>"
        )
        smi = devices.NvidiaSmi(executable="nvidia-smi")
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(
            smi, "_command", side_effect=[f"{UUID0}, 0, 1024, Default\n{UUID1}, 1, 1024, Default\n", xml, ""],
        ):
            inventory = list(smi.devices().values())
        self.assertEqual([device.uuid for device in devices.select_devices(inventory, [UUID0], None)], [UUID0])
        with self.assertRaisesRegex(WorkerError, "MIG is enabled"):
            devices.select_devices(inventory, None, None)

    def test_explicit_physical_target_ignores_unrelated_cuda_only_device(self):
        driver = mock.Mock()
        driver.devices.return_value = [(0, 0, UUID1), (1, 1, UUID0)]
        smi = FakeSmi(device_uuids=(UUID0,))
        settings = load_worker._settings(base_env(GPU_IDS="0"))
        selected = load_worker._discover_cuda_devices(driver, smi, settings, None, 5, lambda: 0)
        self.assertEqual([(device.uuid, device.index, device.ordinal) for device in selected], [(UUID0, 0, 1)])

        settings = load_worker._settings(base_env())
        with self.assertRaisesRegex(WorkerError, "missing from nvidia-smi"):
            load_worker._discover_cuda_devices(driver, smi, settings, None, 5, lambda: 0)
