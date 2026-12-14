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

import queue
import threading
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, mock_open, patch

from krkn_lib.gpu.reader import AccessPod, QueryResult
from krkn_lib.models.telemetry import ScenarioTelemetry
from kubernetes.client import Configuration
from kubernetes.client.exceptions import ApiException
from urllib3.exceptions import ConnectTimeoutError, MaxRetryError

from krkn.health_checks import HealthCheckFactory
from krkn.telemetry_helpers import collect_health_check_telemetry
from run_kraken import main


MODULE = "krkn.health_checks.gpu_health_check_plugin"
GPU_A = "GPU-333930fc-a233-59c2-a891-5f2d954b7adf"
GPU_B = "GPU-b98b4010-67d6-41b9-93fe-5d5c0e571c4a"


def gpu_node(name, ready=True, allocatable="1"):
    return SimpleNamespace(
        metadata=SimpleNamespace(name=name, labels={"nvidia.com/gpu.present": "true"}),
        status=SimpleNamespace(
            conditions=[SimpleNamespace(type="Ready", status="True" if ready else "False")],
            allocatable={"nvidia.com/gpu": allocatable},
            capacity={"nvidia.com/gpu": "1"},
        ),
    )


def found(*uuids):
    return QueryResult("\n".join(f"GPU {i}: NVIDIA L4 (UUID: {uuid})" for i, uuid in enumerate(uuids)), "", 0, "pod-exec")


class PostClock:
    """Advance post-check time without sleeping or changing the probe's clock."""

    elapsed = 0.0

    def monotonic(self):
        return self.elapsed

    def sleep(self, seconds):
        self.elapsed += seconds


class TestGpuHealthCheckPlugin(unittest.TestCase):
    def setUp(self):
        self.factory = HealthCheckFactory()
        self.lib = MagicMock()
        self.lib.client_config = Configuration()
        self.core = self.enterContext(patch(f"{MODULE}.CoreV1Api")).return_value
        self.core.list_node.return_value = SimpleNamespace(items=[gpu_node("gpu-a")])
        driver = SimpleNamespace(
            metadata=SimpleNamespace(name="driver-a", namespace="operator"),
            spec=SimpleNamespace(node_name="gpu-a", containers=[SimpleNamespace(name="nvidia-driver-ctr")]),
            status=SimpleNamespace(phase="Running"),
        )
        self.core.list_namespaced_pod.return_value = SimpleNamespace(items=[driver])
        self.exec = self.enterContext(patch(f"{MODULE}.KubernetesPodReader._exec", return_value=found(GPU_A)))
        self.config = {
            "run_during": ["pre", "during", "post"],
            "operator_namespace": "operator",
            "exit_on_failure": True,
            "interval": 0.01,
            "config": [{"name": "inference", "node_selector": "gpu=true", "gpu_ids": "ALL"}],
        }

    def check_once(self, phase):
        telemetry = queue.Queue()
        result = self.factory.run_all_once(
            {"gpu_health_checks": self.config}, check_type=phase,
            telemetry_queue=telemetry, krkn_lib=self.lib,
        )
        _, records = collect_health_check_telemetry(telemetry)
        return result, records

    def test_explicit_uuid_rejects_replacement_gpu_in_post(self):
        self.config["config"][0]["gpu_ids"] = GPU_A
        result, records = self.check_once("pre")
        self.assertTrue(result["passed"])
        self.assertEqual([(r.object_name, r.phase) for r in records], [(GPU_A, "pre")])
        self.exec.return_value = found(GPU_B)
        self.exec.reset_mock()
        result, records = self.check_once("post")
        self.assertFalse(result["passed"])
        self.assertEqual([(r.object_name, r.passed) for r in records], [(GPU_A, False)])
        self.assertIn("requested GPU UUID not found", records[0].message)
        self.exec.assert_called_once()

    def test_all_discovers_devices_independently_in_pre_and_post(self):
        result, records = self.check_once("pre")
        self.assertTrue(result["passed"])
        self.assertEqual([r.object_name for r in records], [GPU_A])
        self.exec.return_value = found(GPU_B)
        result, records = self.check_once("post")
        self.assertTrue(result["passed"])
        self.assertEqual([r.object_name for r in records], [GPU_B])

    def test_unready_node_is_not_probed(self):
        self.core.list_node.return_value = SimpleNamespace(items=[gpu_node("gpu-a", ready=False)])
        result, records = self.check_once("post")
        self.assertFalse(result["passed"])
        self.assertIn("node is not Ready (Ready=False)", records[0].message)
        self.exec.assert_not_called()

    def test_zero_allocatable_is_reported_even_with_positive_capacity(self):
        self.config["config"][0]["gpu_ids"] = GPU_A
        self.core.list_node.return_value = SimpleNamespace(items=[gpu_node("gpu-a", allocatable="0")])
        result, records = self.check_once("post")
        self.assertFalse(result["passed"])
        self.assertEqual(records[0].object_name, GPU_A)
        self.assertIn("Kubernetes does not advertise an allocatable NVIDIA GPU", records[0].message)
        self.assertNotIn("node is not Ready", records[0].message)
        self.exec.assert_not_called()

    def test_post_retries_missing_gpu_advertisement_and_reports_recovery_time(self):
        self.config.update(post_recovery_timeout=10, interval=2)
        self.config["config"][0]["gpu_ids"] = GPU_A
        missing = gpu_node("gpu-a")
        missing.status.allocatable = missing.status.capacity = {}
        self.core.list_node.side_effect = [
            SimpleNamespace(items=[missing]),
            SimpleNamespace(items=[gpu_node("gpu-a")]),
        ]
        with patch(f"{MODULE}.time", PostClock()):
            result, records = self.check_once("post")
        self.assertTrue(result["passed"])
        self.assertEqual([(r.phase, r.passed, r.duration) for r in records], [("post", True, 2.0)])
        self.assertIn("recovery confirmed 2.00s after the post-check started", records[0].message)
        self.exec.assert_called_once()

    def test_post_timeout_preserves_last_failure_and_caps_each_request(self):
        self.config.update(post_recovery_timeout=5, interval=2, request_timeout=10)
        self.exec.return_value = QueryResult("", "", 1, "pod-exec")
        with patch(f"{MODULE}.time", PostClock()):
            result, records = self.check_once("post")
        self.assertFalse(result["passed"])
        self.assertEqual(records[0].duration, 5)
        self.assertIn("NVIDIA driver query failed: nvidia-smi -L exit status 1", records[0].message)
        self.assertIn("post-check recovery timeout expired", records[0].message)
        self.assertEqual(len(self.exec.call_args_list), 3)
        for call, budget in zip(self.exec.call_args_list, (5, 3, 1), strict=True):
            self.assertGreater(call.args[2], 0)
            self.assertLessEqual(call.args[2], budget)

    def test_post_does_not_accept_recovery_observed_after_deadline(self):
        self.config.update(post_recovery_timeout=5, interval=2)
        clock = PostClock()

        def respond(*_):
            clock.sleep(6)
            return found(GPU_A)

        self.exec.side_effect = respond
        with patch(f"{MODULE}.time", clock):
            result, records = self.check_once("post")
        self.assertFalse(result["passed"])
        self.assertIn("post-check recovery timeout expired", records[0].message)
        self.exec.assert_called_once()

    def test_late_mixed_post_sample_reports_both_gpus_with_only_failures(self):
        self.config.update(post_recovery_timeout=5, interval=2, only_failures=True)
        self.config["config"][0]["gpu_ids"] = f"{GPU_A},{GPU_B}"
        clock = PostClock()

        def respond(*_):
            clock.sleep(6)
            return found(GPU_A)

        self.exec.side_effect = respond
        with patch(f"{MODULE}.time", clock):
            result, records = self.check_once("post")
        self.assertFalse(result["passed"])
        self.assertEqual({record.object_name for record in records}, {GPU_A, GPU_B})
        for record in records:
            self.assertFalse(record.passed)
            self.assertIn("post-check recovery timeout expired", record.message)

    def test_pre_check_does_not_retry_with_post_recovery_enabled(self):
        self.config.update(post_recovery_timeout=10, interval=2)
        self.exec.side_effect = [QueryResult("", "", 1, "pod-exec"), found(GPU_A)]
        with patch(f"{MODULE}.time", PostClock()):
            result, records = self.check_once("pre")
        self.assertFalse(result["passed"])
        self.assertNotIn("recovery timeout", records[0].message)
        self.exec.assert_called_once()

    def test_nonpositive_post_recovery_timeout_is_rejected(self):
        self.config["post_recovery_timeout"] = 0
        result, _ = self.check_once("post")
        self.assertFalse(result["passed"])
        self.assertIn("post_recovery_timeout must be a positive number", result["failures"][0]["message"])
        self.exec.assert_not_called()

    def test_explicit_uuids_are_selected_across_nodes(self):
        self.config["config"][0]["gpu_ids"] = f"{GPU_A},{GPU_B}"
        self.config["access_pods"] = {
            node: {"namespace": "monitoring", "pod_name": node, "container_name": "nvidia"}
            for node in ("gpu-a", "gpu-b")
        }
        self.core.list_node.side_effect = [
            SimpleNamespace(items=[gpu_node("gpu-a")], metadata=SimpleNamespace(_continue="next")),
            SimpleNamespace(items=[gpu_node("gpu-b")]),
        ]
        self.core.read_namespaced_pod.side_effect = lambda name, _, **kwargs: SimpleNamespace(
            spec=SimpleNamespace(node_name=name, containers=[SimpleNamespace(name="nvidia")]),
            status=SimpleNamespace(phase="Running"),
        )
        self.exec.side_effect = lambda access, *_: found(GPU_A if access.pod_name == "gpu-a" else GPU_B)
        result, records = self.check_once("pre")
        self.assertTrue(result["passed"])
        self.assertEqual({r.object_name for r in records}, {GPU_A, GPU_B})
        self.assertEqual({call.args[0] for call in self.exec.call_args_list}, {
            AccessPod("monitoring", "gpu-a", "nvidia"), AccessPod("monitoring", "gpu-b", "nvidia"),
        })

    def test_empty_selection_and_missing_explicit_uuid_fail_closed(self):
        self.core.list_node.return_value = SimpleNamespace(items=[])
        result, records = self.check_once("pre")
        self.assertFalse(result["passed"])
        self.assertIn("no GPU nodes", records[0].message)

        self.core.list_node.return_value = SimpleNamespace(items=[gpu_node("gpu-a")])
        self.config["config"][0]["gpu_ids"] = GPU_B
        result, records = self.check_once("pre")
        self.assertFalse(result["passed"])
        self.assertEqual(records[0].object_name, GPU_B)
        self.assertIn("UUID not found", records[0].message)

    def test_kubernetes_transport_failure_marks_explicit_target_unavailable(self):
        self.config["config"][0]["gpu_ids"] = GPU_A
        self.core.list_node.side_effect = MaxRetryError(None, "/nodes", ConnectTimeoutError())
        result, records = self.check_once("post")
        self.assertFalse(result["passed"])
        self.assertEqual([(r.object_name, r.passed) for r in records], [(GPU_A, False)])
        self.assertIn("Kubernetes GPU readiness query failed", records[0].message)

        self.core.list_node.side_effect = None
        self.assertTrue(self.check_once("post")[0]["passed"])

    def test_during_only_measures_recovery_and_open_outage_without_failing_run(self):
        self.config.update(only_failures=True, exit_on_failure=False)
        plugin = self.factory.create_plugin("gpu_health_check", krkn_lib=self.lib)
        self.exec.side_effect = [
            found(GPU_A), found(GPU_B), ApiException(status=503), found(GPU_A),
            QueryResult("", "", None, "exec", True),
        ]
        wall = datetime(2026, 1, 1, tzinfo=timezone.utc)
        telemetry = queue.Queue()
        with (
            patch(f"{MODULE}._timestamp", side_effect=[(wall + timedelta(seconds=t), t) for t in (0, 2, 4, 9, 11, 16)]),
            patch.object(plugin._stop_event, "wait", side_effect=[False, False, False, False, True]) as wait,
            patch.object(plugin._stop_event, "is_set", side_effect=lambda: wait.call_count == 5),
        ):
            plugin.run_health_check(self.config, telemetry)
        self.assertEqual(plugin.get_return_value(), 0)
        _, records = collect_health_check_telemetry(telemetry)
        self.assertEqual([(r.object_name, r.phase, r.passed, r.duration) for r in records], [
            (GPU_A, "during", False, 7), (GPU_A, "during", False, 5),
        ])
        self.assertIn("GPU UUID missing from the NVIDIA driver response", records[0].message)
        self.assertNotIn("without confirmed recovery", records[0].message)
        self.assertIn("timed out; monitoring ended without confirmed recovery", records[1].message)

    def test_non_gpu_scenario_reports_recovered_outage_and_fails_if_blocking(self):
        config = {
            "kraken": {
                "kubeconfig_path": "/fake/kubeconfig", "rollback_versions_directory": "/fake/rollback",
                "chaos_scenarios": [{"pod_scenarios": ["pod.yaml"]}], "report_formats": [],
            },
            "tunings": {"iterations": 1}, "performance_monitoring": {}, "elastic": {},
            "cerberus": {}, "telemetry": {"archive_path": "/fake/archive"},
            "gpu_health_checks": self.config,
        }
        for blocking in (False, True):
            with self.subTest(blocking=blocking):
                self.config.update(exit_on_failure=blocking, post_recovery_timeout=2)
                post_failed = threading.Event()
                runner = threading.current_thread()
                saw_healthy = threading.Event()
                fault_started, saw_failure, fault_ended, saw_recovery = (threading.Event() for _ in range(4))

                def query(*_):
                    if fault_ended.is_set():
                        if threading.current_thread() is runner and not post_failed.is_set():
                            post_failed.set()
                            return QueryResult("", "", 1, "pod-exec")
                        saw_recovery.set()
                    elif fault_started.is_set():
                        saw_failure.set()
                        return QueryResult("", "", 1, "pod-exec")
                    elif threading.current_thread() is not runner:
                        saw_healthy.set()
                    return found(GPU_A)

                def run_scenarios(*_):
                    self.assertTrue(saw_healthy.wait(2), "GPU baseline not sampled during non-GPU scenario")
                    fault_started.set()
                    self.assertTrue(saw_failure.wait(2), "GPU failure not sampled during non-GPU scenario")
                    fault_ended.set()
                    self.assertTrue(saw_recovery.wait(2), "GPU recovery not sampled during non-GPU scenario")
                    return [], [ScenarioTelemetry()]

                self.exec.side_effect = query
                output = {}
                with (
                    patch("run_kraken.os.path.isfile", return_value=True),
                    patch("builtins.open", mock_open()),
                    patch("run_kraken.yaml.safe_load", return_value=config),
                    patch("run_kraken.RollbackConfig.register"),
                    patch("run_kraken.SafeLogger"),
                    patch("run_kraken.KrknKubernetes", return_value=self.lib),
                    patch("run_kraken.KrknOpenshift") as ocp,
                    patch("run_kraken.KrknTelemetryKubernetes"),
                    patch("run_kraken.KrknTelemetryOpenshift"),
                    patch("run_kraken.ScenarioPluginFactory") as scenarios,
                    patch("run_kraken.error_collection_handler", create=True) as errors,
                ):
                    ocp.return_value.is_openshift.return_value = False
                    errors.get_error_logs.return_value = []
                    scenarios.return_value.create_plugin.return_value.run_scenarios.side_effect = run_scenarios
                    rc = main(SimpleNamespace(cfg="/fake/config.yaml"), None, out=output)
                self.assertEqual(rc, 3 if blocking else 0)
                summary = output["text_summary"]
                self.assertIn("OBJECT STATE CHECKS (DURING)", summary)
                self.assertIn(f"FAIL   inference: {GPU_A} on gpu-a", summary)
                self.assertIn(f"PASS   inference: {GPU_A} on gpu-a", summary)
                self.assertIn("OBJECT STATE CHECKS (POST)", summary)
                self.assertIn(f"PASS   inference: {GPU_A} on gpu-a", summary.split("OBJECT STATE CHECKS (POST)")[1])
                self.assertTrue(post_failed.is_set())
                self.assertNotIn("without confirmed recovery", summary)


if __name__ == "__main__":
    unittest.main()
