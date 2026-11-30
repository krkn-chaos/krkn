# Copyright 2026 The Krkn Authors
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Isolated lifecycle tests for CUDA VRAM and compute workloads."""

import json
import os
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from unittest import mock

from krkn.scenario_plugins.gpu.runtime import compute, load_worker, worker
from krkn.scenario_plugins.gpu.runtime.common import (
    CHUNK_BYTES, MIB, SMALL_ALLOCATION_BYTES, Device, WorkerError,
)
from tests.gpu_worker_fixtures import FREE, TOTAL, UUID0, UUID1, FakeSmi, base_env


class FakeDriver:
    def __init__(self, device_uuids=(UUID0, UUID1), fail_at=None):
        self.device_uuids = device_uuids
        self.free_by_uuid = {uuid: FREE for uuid in device_uuids}
        self.local = threading.local()
        self.fail_at = fail_at
        self.alloc_calls = 0
        self.allocations = {}
        self.freed_bytes = 0
        self.destroyed = 0
        self.lock = threading.Lock()

    def devices(self):
        return [(index, index, uuid) for index, uuid in enumerate(self.device_uuids)]

    def create_context(self, device):
        self.local.uuid = device.uuid
        return (threading.get_ident(), device.uuid)

    def destroy_context(self, _context):
        self.destroyed += 1

    def memory_info(self):
        return self.free_by_uuid[self.local.uuid], TOTAL

    def alloc(self, size):
        with self.lock:
            self.alloc_calls += 1
            if self.alloc_calls == self.fail_at:
                raise WorkerError("mock CUDA allocation failure")
            uuid = self.local.uuid
            if size > self.free_by_uuid[uuid]:
                raise WorkerError("mock out of memory")
            self.free_by_uuid[uuid] -= size
            pointer = (uuid, self.alloc_calls)
            self.allocations[pointer] = size
            return pointer

    def free(self, pointer):
        uuid, _ = pointer
        size = self.allocations.pop(pointer)
        self.free_by_uuid[uuid] += size
        self.freed_bytes += size


class ComputeLifecycleTests(unittest.TestCase):
    class Driver(FakeDriver):
        def __init__(self, fail_jit=False):
            super().__init__()
            self.fail_jit = fail_jit
            self.launched = []
            self.unloaded = []

        def bind_compute(self):
            pass

        def sm_count(self, _device):
            return 2

        def load_module(self, _ptx):
            if self.fail_jit:
                raise WorkerError("PTX JIT unavailable")
            return self.local.uuid

        def get_kernel(self, module, _name):
            return module

        def alloc(self, size):
            self.scratch = size
            return 1234

        def free(self, pointer):
            if pointer != 1234:
                raise AssertionError(pointer)
            self.freed_bytes += self.scratch

        def unload_module(self, module):
            self.unloaded.append(module)

        def run_compute(self, kernel, _grid, _block, _output, _iterations):
            self.launched.append(kernel)

    def test_targeted_compute_starts_after_barrier_and_observes_gpu_utilization(self):
        driver = self.Driver()
        smi = FakeSmi()
        lines = []
        env = base_env(
            GPU_FAULT_TYPE="compute-pressure", GPU_COMPUTE_DUTY_CYCLE="25%",
            GPU_VRAM="", GPU_DURATION="0.2",
            GPU_TARGET_PODS='[{"namespace":"ns","name":"pod"}]',
        )
        with tempfile.TemporaryDirectory() as directory:
            start_file = os.path.join(directory, "start")

            def emit(line):
                record = json.loads(line)
                lines.append(record)
                if record["phase"] == "ready":
                    self.assertEqual(driver.launched, [])
                    self.assertEqual(driver.alloc_calls, 0)
                    with open(start_file, "w", encoding="utf-8"):
                        pass
            result = worker.run_worker(
                env, driver=driver, smi=smi, pods_loader=lambda *_args, **_kwargs: [UUID1],
                emit=emit, start_file=start_file,
            )

        record, = result["gpus"]
        self.assertEqual(record["uuid"], UUID1)
        self.assertEqual(record["compute_duty_cycle"], 25)
        self.assertGreater(record["batches_completed"], 0)
        holding, = [event for event in lines if event["phase"] == "holding"]
        utilization, = [
            measurement for measurement in holding["observations"]["holding"]["measurements"]
            if measurement["field"] == "gpu_utilization_percent"
        ]
        self.assertEqual(utilization["value"], 37.5)
        self.assertEqual(set(driver.launched), {UUID1})
        self.assertEqual(driver.unloaded, [UUID1])
        self.assertEqual(driver.freed_bytes, driver.scratch)
        self.assertEqual(driver.destroyed, 1)
        self.assertLessEqual(len(smi.snapshot_calls), 3)

    def test_compute_monitor_failure_is_recorded_without_failing_fault(self):
        class FailingHoldingSmi(FakeSmi):
            calls = 0

            def snapshot(self, fields, device_uuids=None, timeout_seconds=10.0):
                self.calls += 1
                if self.calls == 2:
                    raise WorkerError("optional monitor failure")
                return super().snapshot(fields, device_uuids, timeout_seconds)

        driver = self.Driver()
        smi = FailingHoldingSmi()
        lines = []
        env = base_env(
            GPU_FAULT_TYPE="compute-pressure", GPU_COMPUTE_DUTY_CYCLE="25%",
            GPU_VRAM="", GPU_DURATION="0.2",
        )
        with tempfile.TemporaryDirectory() as directory:
            start_file = os.path.join(directory, "start")

            def emit(line):
                record = json.loads(line)
                lines.append(record)
                if record["phase"] == "ready":
                    with open(start_file, "w", encoding="utf-8"):
                        pass

            result = worker.run_worker(env, driver=driver, smi=smi, emit=emit, start_file=start_file)
        self.assertEqual(result["phase"], "complete")
        holding, = [event for event in lines if event["phase"] == "holding"]
        self.assertIn("optional monitor failure", holding["observation_errors"]["holding"])

    def test_compute_duty_cycles_follow_gpu_selection_order(self):
        for gpu_ids, duty_cycles, expected in (
            (f"{UUID0},{UUID1}", "20,30", [(UUID0, 20), (UUID1, 30)]),
            ("ALL", "20%,30%", [(UUID1, 20), (UUID0, 30)]),
            ("1,0", "20,30", [(UUID0, 20), (UUID1, 30)]),
            ("all", "25%", [(UUID1, 25), (UUID0, 25)]),
        ):
            with self.subTest(gpu_ids=gpu_ids, duty_cycles=duty_cycles), \
                    tempfile.TemporaryDirectory() as directory:
                start_file = os.path.join(directory, "start")
                smi = FakeSmi()
                smi.metadata = {UUID0: (1, TOTAL, "Default"), UUID1: (0, TOTAL, "Default")}

                def emit(line):
                    if json.loads(line)["phase"] == "ready":
                        with open(start_file, "w", encoding="utf-8"):
                            pass

                result = worker.run_worker(
                    base_env(GPU_FAULT_TYPE="compute-pressure", GPU_IDS=gpu_ids,
                             GPU_COMPUTE_DUTY_CYCLE=duty_cycles, GPU_DURATION="0.2"),
                    driver=self.Driver(), smi=smi, emit=emit, start_file=start_file,
                )
            self.assertEqual([(gpu["uuid"], gpu["compute_duty_cycle"]) for gpu in result["gpus"]], expected)

    def test_compute_duty_cycle_count_is_checked_after_pod_targeting(self):
        driver = self.Driver()
        with self.assertRaisesRegex(WorkerError, "GPU_COMPUTE_DUTY_CYCLE has 2 values for 1 selected GPUs"):
            worker.run_worker(
                base_env(GPU_FAULT_TYPE="compute-pressure", GPU_COMPUTE_DUTY_CYCLE="20%,30%",
                         GPU_TARGET_PODS='[{"namespace":"ns","name":"pod"}]'),
                driver=driver, smi=FakeSmi(), pods_loader=lambda *_args, **_kwargs: [UUID1],
            )
        self.assertEqual(driver.launched, [])

    def test_jit_failure_destroys_context_without_advertising_readiness(self):
        driver = self.Driver(fail_jit=True)
        records = []
        with tempfile.TemporaryDirectory() as directory:
            start_file = os.path.join(directory, "start")

            def emit(line):
                record = json.loads(line)
                records.append(record)
                if record["phase"] == "ready":
                    with open(start_file, "w", encoding="utf-8"):
                        pass

            with self.assertRaisesRegex(WorkerError, "PTX JIT unavailable"):
                worker.run_worker(
                    base_env(GPU_FAULT_TYPE="compute-pressure", GPU_COMPUTE_DUTY_CYCLE="20", GPU_IDS="0"),
                    driver=driver, smi=FakeSmi(), emit=emit, start_file=start_file,
                )
        self.assertEqual([record["phase"] for record in records], ["ready", "error"])
        self.assertEqual(driver.launched, [])
        self.assertEqual(driver.destroyed, 1)

    def test_batch_pacing_stops_at_deadline_without_catch_up(self):
        driver = self.Driver()
        clock = iter([0.0, 0.012, 0.048, 0.06, 0.07])
        load = compute.ComputeLoad(driver, Device(0, 0, UUID0, TOTAL, "Default"), 25, lambda: next(clock))
        load._deadline = 0.07
        with mock.patch.object(load._stop_event, "wait") as wait:
            load._run_batches(UUID0, 8, 1234)
        self.assertEqual(driver.launched, [UUID0, UUID0])
        rest_times = [call.args[0] for call in wait.call_args_list]
        self.assertEqual(len(rest_times), 2)
        self.assertAlmostEqual(rest_times[0], 0.036)
        self.assertAlmostEqual(rest_times[1], 0.01)


class WorkerLifecycleTests(unittest.TestCase):
    def _run(self, *, env=None, target_ids=None, fail_at=None, start=True):
        driver = FakeDriver(device_uuids=(UUID0,), fail_at=fail_at)
        smi = FakeSmi()
        lines = []
        with tempfile.TemporaryDirectory() as directory:
            start_file = os.path.join(directory, "start")

            def emit(line):
                lines.append(json.loads(line))
                if start and lines[-1]["phase"] == "ready":
                    self.assertEqual(driver.alloc_calls, 0)
                    with open(start_file, "w", encoding="utf-8"):
                        pass

            arguments = {
                "environ": base_env(**(env or {})),
                "driver": driver,
                "smi": smi,
                "pods_loader": lambda _targets, **_kwargs: target_ids,
                "emit": emit,
                "start_file": start_file,
            }
            if fail_at:
                with self.assertRaises(WorkerError):
                    worker.run_worker(**arguments)
                return None, lines, driver
            result = worker.run_worker(**arguments)
            return result, lines, driver

    def test_vram_values_bind_to_each_nodes_selected_devices(self):
        for inventory, selector, sizes, expected in (
            ((UUID0, UUID1), UUID1, "1Mi", [(UUID1, MIB)]),
            ((UUID0, UUID1), f"{UUID1},{UUID0}", "1Mi,2Mi", [(UUID1, MIB), (UUID0, 2 * MIB)]),
            ((UUID0, UUID1), "ALL", "2Mi,1Mi", [(UUID0, 2 * MIB), (UUID1, MIB)]),
            ((UUID0, UUID1), "all", "1Mi", [(UUID0, MIB), (UUID1, MIB)]),
            ((UUID1,), "all", "1Mi", [(UUID1, MIB)]),
        ):
            with self.subTest(inventory=inventory, selector=selector, sizes=sizes), \
                    tempfile.TemporaryDirectory() as directory:
                start_file = os.path.join(directory, "start")

                def emit(line):
                    if json.loads(line)["phase"] == "ready":
                        with open(start_file, "w", encoding="utf-8"):
                            pass

                result = worker.run_worker(
                    base_env(GPU_IDS=selector, GPU_VRAM=sizes),
                    driver=FakeDriver(device_uuids=inventory), smi=FakeSmi(device_uuids=inventory),
                    emit=emit, start_file=start_file,
                )
                self.assertEqual([(gpu["uuid"], gpu["requested_bytes"]) for gpu in result["gpus"]], expected)

    def test_ready_hold_complete_and_partial_target_release(self):
        result, lines, driver = self._run(
            env={"GPU_TARGET_PODS": '[{"namespace":"ns","name":"pod"}]'},
            target_ids=[UUID0 + "::0", UUID0 + "::1"],
        )
        self.assertEqual(result["phase"], "complete")
        self.assertEqual(lines[0]["phase"], "ready")
        self.assertNotIn("observations", lines[0])
        self.assertEqual(set(lines[1]["observations"]), {"baseline"})
        holding = next(event for event in lines if event["phase"] == "holding")
        self.assertEqual(set(holding["observations"]), {"holding"})
        self.assertEqual(set(lines[-1]["observations"]), {"baseline", "holding", "after_release"})
        for event in (lines[1], holding, lines[-1]):
            for snapshot in event["observations"].values():
                self.assertNotIn(UUID1, {
                    measurement["device_uuid"] for measurement in snapshot["measurements"]
                })
        self.assertEqual(len(lines[0]["gpus"]), 1)
        self.assertEqual(lines[1]["gpus"][0]["actual_bytes"], MIB)
        self.assertEqual(lines[-1]["gpus"][0]["small_allocation_bytes"], MIB)
        self.assertEqual(driver.freed_bytes, MIB + SMALL_ALLOCATION_BYTES)

    def test_multiple_gpus_receive_full_hold_after_allocation_setup(self):
        driver = FakeDriver()
        lines = []
        started_at = []
        completed_at = []
        with tempfile.TemporaryDirectory() as directory:
            start_file = os.path.join(directory, "start")

            def emit(line):
                record = json.loads(line)
                lines.append(record)
                if record["phase"] == "ready":
                    self.assertEqual(driver.alloc_calls, 0)
                    with open(start_file, "w", encoding="utf-8"):
                        pass
                elif record["phase"] == "started":
                    started_at.append(time.monotonic())
                elif record["phase"] == "complete":
                    completed_at.append(time.monotonic())

            result = worker.run_worker(
                base_env(GPU_DURATION="0.12"),
                driver=driver,
                smi=FakeSmi(),
                emit=emit,
                start_file=start_file,
            )
        self.assertEqual(result["phase"], "complete")
        started = next(record for record in lines if record["phase"] == "started")
        self.assertEqual({gpu["uuid"] for gpu in started["gpus"]}, {UUID0, UUID1})
        self.assertEqual({gpu["uuid"] for gpu in result["gpus"]}, {UUID0, UUID1})
        self.assertGreaterEqual(completed_at[0] - started_at[0], 0.12)

    def test_late_start_marker_is_rejected_before_allocating(self):
        driver = FakeDriver(device_uuids=(UUID0,))
        lines = []
        clock_offset = [0.0]

        def clock():
            return time.monotonic() + clock_offset[0]

        with tempfile.TemporaryDirectory() as directory:
            start_file = os.path.join(directory, "start")

            def emit(line):
                record = json.loads(line)
                lines.append(record)
                if record["phase"] == "ready":
                    self.assertEqual(driver.alloc_calls, 0)
                    clock_offset[0] += 60.0
                    with open(start_file, "w", encoding="utf-8"):
                        pass

            with self.assertRaisesRegex(WorkerError, "common GPU start barrier timed out"):
                worker.run_worker(
                    base_env(GPU_SETUP_TIMEOUT="30"),
                    driver=driver,
                    smi=FakeSmi(device_uuids=(UUID0,)),
                    emit=emit,
                    start_file=start_file,
                    clock=clock,
                )
        self.assertEqual(driver.alloc_calls, 0)
        self.assertEqual(lines[-1]["cleanup"], {})

    def test_failed_holding_sample_keeps_last_usable_sample(self):
        now = [0.0]
        observations = {}
        observation_errors = {"holding": []}
        records = [{"uuid": UUID0, "free_bytes": FREE}]
        events = []
        calls = []

        def observe(_elapsed, _timeout):
            calls.append(None)
            if len(calls) == 1:
                observations["holding"] = {"measurements": [{"value": FREE}]}
                return records
            observation_errors["holding"].append("later sample unavailable")
            return None

        load_worker._hold(
            [], "vram-pressure", 10.0, 16.0, observe, observations,
            observation_errors, lambda line: events.append(json.loads(line)),
            lambda duration: now.__setitem__(0, now[0] + duration),
            lambda: 10.0 + now[0],
        )
        self.assertGreaterEqual(len(calls), 2)
        self.assertEqual(events[-1]["gpus"], records)
        self.assertEqual(
            events[-1]["observations"]["holding"]["measurements"][0]["value"],
            FREE,
        )
        self.assertEqual(
            events[-1]["observation_errors"]["holding"],
            ["later sample unavailable"],
        )

    def test_partial_allocation_failure_cancels_and_frees_prior_chunks(self):
        _result, lines, driver = self._run(env={"GPU_VRAM": "65Mi"}, fail_at=2)
        self.assertEqual(lines[-1]["phase"], "error")
        self.assertEqual(lines[-1]["gpus"][0]["requested_bytes"], 65 * MIB)
        self.assertEqual(lines[-1]["gpus"][0]["freed_bytes"], CHUNK_BYTES)
        self.assertEqual(lines[-1]["cleanup"][UUID0]["freed_bytes"], CHUNK_BYTES)
        self.assertEqual(driver.destroyed, 1)

    def test_setup_timeout_before_release_does_not_allocate(self):
        driver = FakeDriver(device_uuids=(UUID0,))
        lines = []
        clock_offset = [0.0]

        def clock():
            return time.monotonic() + clock_offset[0]

        def emit(line):
            record = json.loads(line)
            lines.append(record)
            if record["phase"] == "ready":
                self.assertEqual(driver.alloc_calls, 0)
                clock_offset[0] += 60.0

        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(WorkerError, "start barrier timed out"):
                worker.run_worker(
                    base_env(), driver=driver, smi=FakeSmi(device_uuids=(UUID0,)),
                    emit=emit, clock=clock, start_file=os.path.join(directory, "start"),
                )
        self.assertEqual(lines[-1]["phase"], "error")
        self.assertEqual(driver.free_by_uuid[UUID0], FREE)
        self.assertEqual(driver.alloc_calls, 0)
        self.assertEqual(lines[-1]["cleanup"], {})

    def test_vram_baseline_requires_all_memory_measurements(self):
        class MissingFreeSmi(FakeSmi):
            calls = 0

            def snapshot(self, fields, device_uuids=None, timeout_seconds=10.0):
                snapshot = super().snapshot(fields, device_uuids, timeout_seconds)
                self.calls += 1
                if self.calls == 1:
                    return replace(snapshot, measurements=[
                        measurement for measurement in snapshot.measurements
                        if measurement.field != "memory_free_bytes"
                    ])
                return snapshot

        lines = []
        with tempfile.TemporaryDirectory() as directory:
            start_file = os.path.join(directory, "start")

            def emit(line):
                record = json.loads(line)
                lines.append(record)
                if record["phase"] == "ready":
                    with open(start_file, "w", encoding="utf-8"):
                        pass

            with self.assertRaisesRegex(WorkerError, "cannot observe selected GPU"):
                worker.run_worker(
                    base_env(), driver=FakeDriver(device_uuids=(UUID0,)),
                    smi=MissingFreeSmi(), emit=emit, start_file=start_file,
                )
        self.assertEqual(lines[-1]["phase"], "error")
        self.assertEqual(set(lines[-1]["observations"]), {"baseline"})

    def test_post_release_memory_delta_is_observed_with_tolerance(self):
        class DriftingSmi(FakeSmi):
            pressure_seen = False

            def snapshot(self, fields, device_uuids=None, timeout_seconds=10.0):
                result = super().snapshot(fields, device_uuids, timeout_seconds)
                if self.pressure_seen:
                    result = replace(result, measurements=[
                        replace(
                            measurement,
                            value=measurement.value - 100 * MIB
                            if measurement.field == "memory_free_bytes"
                            else measurement.value,
                        )
                        for measurement in result.measurements
                    ])
                return result

        driver = FakeDriver(device_uuids=(UUID0,))
        lines = []
        smi = DriftingSmi(device_uuids=(UUID0,))
        with tempfile.TemporaryDirectory() as directory:
            start_file = os.path.join(directory, "start")

            def emit(line):
                record = json.loads(line)
                lines.append(record)
                if record["phase"] == "ready":
                    with open(start_file, "w", encoding="utf-8"):
                        pass
                if record["phase"] == "holding":
                    smi.pressure_seen = True

            result = worker.run_worker(
                base_env(), driver=driver, smi=smi,
                emit=emit, start_file=start_file,
            )
        self.assertEqual(driver.free_by_uuid[UUID0], FREE)
        self.assertEqual(result["phase"], "complete")
        self.assertFalse(result["gpus"][0]["free_delta_within_tolerance"])
        self.assertEqual(lines[-1]["phase"], "complete")

    def test_invalid_fault_fails_explicitly_before_cuda(self):
        lines = []
        with self.assertRaisesRegex(WorkerError, "unsupported GPU_FAULT_TYPE"):
            worker.run_worker(base_env(GPU_FAULT_TYPE="memory-clock-limit"), emit=lines.append)
        self.assertEqual(json.loads(lines[-1])["phase"], "error")

    def test_memory_csv_must_match_selected_gpu_count(self):
        driver = FakeDriver()
        smi = FakeSmi()
        lines = []
        with self.assertRaisesRegex(WorkerError, "GPU_VRAM has 2 values for 1 selected GPUs"):
            worker.run_worker(
                base_env(GPU_VRAM="1Mi,2Mi", GPU_IDS="0"), driver=driver,
                smi=smi, emit=lines.append,
            )
        self.assertEqual(json.loads(lines[-1])["phase"], "error")

    def test_unsupported_compute_mode_and_percent_reserve_fail_before_allocation(self):
        driver = FakeDriver(device_uuids=(UUID0,))
        smi = FakeSmi(device_uuids=(UUID0,))
        smi.metadata[UUID0] = (*smi.metadata[UUID0][:2], "Exclusive_Process")
        lines = []
        with self.assertRaisesRegex(WorkerError, "unsupported compute mode"):
            worker.run_worker(base_env(), driver=driver, smi=smi, emit=lines.append)
        self.assertEqual(driver.alloc_calls, 0)
        self.assertEqual(json.loads(lines[-1])["phase"], "error")

        lines.clear()
        with self.assertRaisesRegex(WorkerError, "explicit binary unit"):
            worker.run_worker(base_env(GPU_MEMORY_RESERVE="10%"), emit=lines.append)
        self.assertEqual(json.loads(lines[-1])["phase"], "error")

    def _run_failing_driver(self, driver):
        records = []
        with tempfile.TemporaryDirectory() as directory:
            start_file = os.path.join(directory, "start")

            def emit(line):
                record = json.loads(line)
                records.append(record)
                if record["phase"] == "ready":
                    with open(start_file, "w"):
                        pass

            with self.assertRaises(WorkerError):
                worker.run_worker(
                    base_env(GPU_RECOVERY_TIMEOUT="5"), driver=driver,
                    smi=FakeSmi(device_uuids=driver.device_uuids),
                    emit=emit, start_file=start_file,
                )
        self.assertEqual(records[-1]["phase"], "error")
        return records[-1]

    def test_one_gpu_allocation_failure_releases_other_gpu(self):
        driver = FakeDriver(fail_at=2)
        result = self._run_failing_driver(driver)
        self.assertEqual(driver.allocations, {})
        self.assertEqual(driver.free_by_uuid, {UUID0: FREE, UUID1: FREE})
        self.assertTrue(result["cleanup"])

    def test_cleanup_failure_is_not_reported_as_success(self):
        class FailingFreeDriver(FakeDriver):
            def free(self, pointer):
                super().free(pointer)
                raise WorkerError("CUDA free failed")

        result = self._run_failing_driver(FailingFreeDriver(device_uuids=(UUID0,)))
        self.assertTrue(any(
            "CUDA free failed" in error
            for cleanup in result["cleanup"].values()
            for error in cleanup["cleanup_errors"]
        ))
        self.assertEqual(result["gpus"][0]["actual_bytes"], MIB)
        self.assertEqual(result["gpus"][0]["requested_bytes"], MIB)




if __name__ == "__main__":
    unittest.main()


