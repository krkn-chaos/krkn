import json
import os
import tempfile
import threading
import time
import unittest
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import yaml
from kubernetes.client import (
    ApiClient, CoreV1Api, V1ContainerState, V1ContainerStateWaiting, V1ContainerStatus,
    V1Pod, V1PodSpec, V1PodStatus,
)
from kubernetes.client.exceptions import ApiException
from krkn_lib.gpu import Availability, GpuSnapshot, GpuWorkerTelemetry, Measurement
from krkn_lib.models.telemetry import ScenarioTelemetry
from urllib3.response import HTTPResponse

from krkn.rollback.config import RollbackConfig, RollbackContent
from krkn.rollback.handler import execute_rollback_version_files
from krkn.scenario_plugins.gpu import targeting, worker_events, worker_pods, worker_spec
from krkn.scenario_plugins.gpu.gpu_scenario_plugin import GpuScenarioPlugin


class GpuScenarioPluginTests(unittest.TestCase):
    def setUp(self):
        self.plugin = GpuScenarioPlugin()
        runtime_patch = patch.object(worker_pods, "NodeV1Api")
        self.runtime_api = runtime_patch.start().return_value
        self.addCleanup(runtime_patch.stop)

    def test_environment_overrides_and_selector_validation(self):
        config = {"node-selector": "role=gpu", "gpu-vram": "20%", "image": "image"}
        with patch.dict(os.environ, {"NODE_SELECTOR": "pool=gpu", "GPU_VRAM": "2Gi"}):
            result = worker_spec.load_config(config)
        self.assertEqual(result["node-selector"], "pool=gpu")
        self.assertEqual(result["gpu-vram"], "2Gi")
        with patch.dict(os.environ, {}, clear=True):
            with self.assertLogs(level="ERROR") as captured:
                result = self._run_with_config(
                    {"node-selector": "a=b", "pod-label-selector": "app=gpu"}
                )
        self.assertEqual(result, 1)
        self.assertIn("specify exactly one", captured.output[0])

    def test_compute_fault_generates_worker_without_vram_allocation(self):
        config = {
            "fault-type": "compute-pressure", "node-selector": "role=gpu",
            "gpu-ids": "1,0", "gpu-compute-duty-cycle": "20%,30%", "duration": 10, "image": "image",
        }
        with patch.dict(os.environ, {"GPU_COMPUTE_DUTY_CYCLE": "35%, 40"}, clear=True), \
                patch.object(targeting, "select_nodes", return_value=["n1", "n2"]), \
                patch.object(self.plugin, "_register_rollback", return_value=True), \
                patch.object(worker_pods, "deploy_workers") as deploy, \
                patch.object(self.plugin, "_coordinate"), \
                patch.object(self.plugin, "_delete_bounded", return_value=True):
            self.assertEqual(self._run_with_config(config), 0)
        manifests = deploy.call_args.args[2]
        self.assertEqual(len(manifests), 1)
        self.assertIn(manifests[0]["spec"]["nodeName"], ("n1", "n2"))
        worker = manifests[0]["spec"]["containers"][0]
        env = {entry["name"]: entry["value"] for entry in worker["env"]}
        self.assertEqual(env["GPU_FAULT_TYPE"], "compute-pressure")
        self.assertEqual(env["GPU_IDS"], "1,0")
        self.assertEqual(env["GPU_COMPUTE_DUTY_CYCLE"], "35,40")
        self.assertNotIn("GPU_VRAM", env)
        self.assertNotIn("GPU_MEMORY_RESERVE", env)

    def test_compute_duty_cycle_count_must_match_explicit_gpu_ids(self):
        with patch.dict(os.environ, {}, clear=True), \
                patch.object(targeting, "select_nodes", return_value=["n1"]), \
                patch.object(worker_pods, "deploy_workers") as deploy, \
                self.assertLogs(level="ERROR") as captured:
            self.assertEqual(self._run_with_config({
                "fault-type": "compute-pressure", "node-selector": "role=gpu",
                "gpu-ids": "0", "gpu-compute-duty-cycle": "20,30",
            }), 1)
        self.assertIn("one value per GPU ID", captured.output[0])
        deploy.assert_not_called()

    def test_node_selection_requires_ready_gpu_nodes_and_hard_fails_shortage(self):
        def node(name, allocatable, capacity, ready="True"):
            return SimpleNamespace(
                metadata=SimpleNamespace(name=name),
                status=SimpleNamespace(
                    allocatable=allocatable, capacity=capacity,
                    conditions=[SimpleNamespace(type="Ready", status=ready)],
                ),
            )
        page = SimpleNamespace(
            items=[
                node("gpu", {}, {"nvidia.com/gpu": "0", "nvidia.com/mig-1g.5gb": "2"}),
                node("unreachable", {"nvidia.com/gpu": "1"}, {"nvidia.com/gpu": "1"}, ready="Unknown"),
                node("cpu", {"cpu": "4"}, {"cpu": "4"}),
                node("nic", {"nvidia.com/hostdev": "2"}, {"nvidia.com/hostdev": "2"}),
            ],
            metadata=SimpleNamespace(_continue=None),
        )
        lib = SimpleNamespace(cli=SimpleNamespace(list_node=MagicMock(return_value=page)))
        self.assertEqual(targeting.select_nodes(lib, "role=gpu", {}), ["gpu"])
        for count, message in (
            (2, "only 1 are available"), (0, "positive integer"),
            (1.9, "positive integer"), ("1.9", "positive integer"),
        ):
            with self.subTest(count=count), patch.dict(os.environ, {}, clear=True), \
                    patch.object(targeting, "select_nodes", return_value=["gpu"]), \
                    self.assertLogs(level="ERROR") as captured:
                self.assertEqual(self._run_with_config({
                    "node-selector": "role=gpu", "number-of-nodes": count,
                }), 1)
                self.assertIn(message, captured.output[0])

    def test_run_registers_before_deploy_and_cleans_after_worker_failure(self):
        lib = SimpleNamespace(cli=MagicMock())
        telemetry = MagicMock()
        telemetry.get_lib_kubernetes.return_value = lib
        config = {"node-selector": "role=gpu", "number-of-nodes": 2,
                  "fault-type": "vram-pressure", "image": "image", "gpu-vram": "20%", "gpu-ids": "ALL",
                  "duration": 10}
        with tempfile.TemporaryDirectory() as rollback_dir, \
                patch.object(RollbackConfig, "versions_directory", rollback_dir), \
                patch.dict(os.environ, {}, clear=True), \
                tempfile.NamedTemporaryFile(mode="w", encoding="utf-8") as scenario:
            yaml.safe_dump(config, scenario)
            scenario.flush()
            with patch.object(targeting, "select_nodes", return_value=["n1", "n2"]), \
                    patch.object(self.plugin, "_register_rollback", wraps=self.plugin._register_rollback) as register, \
                    patch.object(worker_pods, "deploy_workers", side_effect=RuntimeError("worker failed")) as deploy, \
                    patch.object(self.plugin, "_delete_bounded") as delete:
                result = self.plugin.run("run-id", scenario.name, telemetry, MagicMock())
            lib.cli.delete_namespaced_pod.side_effect = ApiException(status=404)
            execute_rollback_version_files(telemetry, "run-id", "gpu_scenarios", ignore_auto_rollback_config=True)
        self.assertEqual(result, 1)
        self.assertEqual(register.call_count, 2)
        self.assertEqual(deploy.call_count, 1)
        self.assertEqual(delete.call_count, 2)
        manifests = deploy.call_args.args[2]
        self.assertEqual([body["spec"]["nodeName"] for body in manifests], ["n1", "n2"])
        self.assertCountEqual(
            [call.args[0] for call in lib.cli.delete_namespaced_pod.call_args_list],
            [body["metadata"]["name"] for body in manifests],
        )
        for body in manifests:
            env = {entry["name"]: entry["value"] for entry in body["spec"]["containers"][0]["env"]}
            self.assertEqual(env["GPU_IDS"], "all")
            self.assertEqual(env["GPU_VRAM"], "20%")
        self.assertTrue(all(body["spec"]["runtimeClassName"] == "nvidia" for body in manifests))

    def test_run_cleans_all_workers_after_partial_release_failure(self):
        telemetry = MagicMock()
        telemetry.get_lib_kubernetes.return_value = SimpleNamespace(cli=MagicMock())
        config = {
            "node-selector": "role=gpu", "fault-type": "vram-pressure",
            "image": "image", "gpu-vram": "20%", "duration": 10, "number-of-nodes": 2,
        }
        with patch.dict(os.environ, {}, clear=True), tempfile.NamedTemporaryFile(mode="w", encoding="utf-8") as scenario:
            yaml.safe_dump(config, scenario)
            scenario.flush()
            released = []

            def release(_cli, pods, _deadline):
                released.append(pods[0][0])
                raise RuntimeError("second worker release failed")

            def event(_cli, name, _namespace, **_kwargs):
                if name in released:
                    return {"phase": "error", "gpus": [{"uuid": "gpu-1", "freed_bytes": 1024}]}
                return {"phase": "ready"}

            with patch.object(targeting, "select_nodes", return_value=["n1", "n2"]), \
                    patch.object(self.plugin, "_register_rollback", return_value=True), \
                    patch.object(worker_pods, "deploy_workers"), \
                    patch.object(worker_pods, "check_pod"), \
                    patch.object(worker_events, "last_event", side_effect=event), \
                    patch.object(worker_pods, "release_workers", side_effect=release), \
                    patch.object(self.plugin, "_delete_bounded", return_value=True) as delete:
                scenario_telemetry = ScenarioTelemetry()
                self.assertEqual(self.plugin.run("run-id", scenario.name, telemetry, scenario_telemetry), 1)
        self.assertEqual(delete.call_count, 2)
        self.assertEqual(
            scenario_telemetry.gpu.workers[0].device_execution_stats,
            {"gpu-1": {"freed_bytes": 1024}},
        )

    def test_pod_mode_requires_target_namespace(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertLogs(level="ERROR") as captured:
                result = self._run_with_config({"pod-label-selector": "app=gpu"})
        self.assertEqual(result, 1)
        self.assertIn("target-namespace is required", captured.output[0])

    def test_pod_mode_samples_nodes_and_cleanup_failure_returns_error(self):
        telemetry = MagicMock()
        telemetry.get_lib_kubernetes.return_value = SimpleNamespace(cli=MagicMock())
        config = {
            "pod-label-selector": "app=gpu", "target-namespace": "target",
            "fault-type": "vram-pressure", "image": "image",
            "gpu-vram": "0.5%", "duration": 10,
        }
        groups = {
            "n1": [{"namespace": "target", "name": "app-1", "uid": "uid-1"}],
            "n2": [{"namespace": "target", "name": "app-2", "uid": "uid-2"}],
        }
        with patch.dict(os.environ, {}, clear=True), tempfile.NamedTemporaryFile(mode="w", encoding="utf-8") as scenario:
            yaml.safe_dump(config, scenario)
            scenario.flush()
            with patch.object(targeting, "select_pods", return_value=groups) as select, \
                    patch("krkn.scenario_plugins.gpu.targeting.random.sample",
                          side_effect=lambda nodes, count: nodes[-count:]), \
                    patch.object(self.plugin, "_register_rollback", return_value=True), \
                    patch.object(worker_pods, "deploy_workers") as deploy, \
                    patch.object(self.plugin, "_coordinate") as coordinate, \
                    patch.object(self.plugin, "_delete_bounded", return_value=False):
                scenario_telemetry = ScenarioTelemetry()
                result = self.plugin.run("run-id", scenario.name, telemetry, scenario_telemetry)
        self.assertEqual(result, 1)
        self.assertFalse(scenario_telemetry.gpu.workers[0].pod_deleted)
        select.assert_called_once_with(telemetry.get_lib_kubernetes.return_value, "target", "app=gpu", config)
        self.assertEqual(coordinate.call_args.args[2], ["n2"])
        env = {item["name"]: item["value"] for item in deploy.call_args.args[2][0]["spec"]["containers"][0]["env"]}
        self.assertEqual(json.loads(env["GPU_TARGET_PODS"])[0]["name"], "app-2")

    def test_ready_barrier_revalidates_targets_before_release_and_completes(self):
        targets_by_name = {
            "app-1": SimpleNamespace(metadata=SimpleNamespace(uid="original-1"), spec=SimpleNamespace(node_name="n1"),
                                     status=SimpleNamespace(phase="Running")),
            "app-2": SimpleNamespace(metadata=SimpleNamespace(uid="original-2"), spec=SimpleNamespace(node_name="n2"),
                                     status=SimpleNamespace(phase="Running")),
        }
        cli = MagicMock()
        cli.api_client = ApiClient()
        self.addCleanup(cli.api_client.close)
        cli.read_namespaced_pod.side_effect = lambda name, namespace, **_kwargs: targets_by_name[name]
        phases = iter([
            ("n1", "ready"), ("n2", "ready"),
            ("n1", "holding"), ("n2", "holding"),
            ("n1", "complete"), ("n2", "complete"),
        ])
        ready_count = 0
        workers = {node: GpuWorkerTelemetry(node_name=node) for node in ("n1", "n2")}
        observations = {}

        def event(_cli, name, _namespace, **_kwargs):
            nonlocal ready_count
            node, phase = next(phases)
            self.assertEqual(name, f"worker-{node}")
            if phase == "ready":
                ready_count += 1
            result = {
                "phase": phase,
                "fault_type": "vram-pressure",
                "gpus": [{"uuid": f"gpu-{node}", "free_bytes": 0, "requested_bytes": 1024}],
            }
            if phase == "complete":
                snapshot = GpuSnapshot(
                    None, "2026-01-01T00:00:01Z",
                    [Measurement(
                        device_uuid=f"gpu-{node}", scope="physical_gpu",
                        field="gpu_utilization_percent", value=0, unit="percent",
                        value_type="float", source="local:nvidia-smi -q -x",
                        observed_at="2026-01-01T00:00:01Z", status=Availability.AVAILABLE,
                    )],
                )
                result["observations"] = {
                    "baseline": GpuSnapshot(None, "2026-01-01T00:00:00Z", [], ["timed out"]).to_dict(),
                    "holding": snapshot.to_dict(),
                    "after_release": snapshot.to_dict(),
                }
                result["observation_errors"] = {"holding": ["driver timed out"]}
            return result

        def release(api_method, name, namespace, **kwargs):
            self.assertIn(name, ("worker-n1", "worker-n2"))
            self.assertEqual(namespace, "default")
            self.assertIsNot(api_method.__self__.api_client, cli.api_client)
            self.assertTrue(kwargs["stdin"])
            self.assertFalse(kwargs["_preload_content"])
            self.assertEqual(ready_count, 2)
            self.assertEqual(cli.read_namespaced_pod.call_count, 2)
            return MagicMock(returncode=0, is_open=lambda: False)

        lib = SimpleNamespace(cli=cli)
        with patch.object(worker_events, "last_event", side_effect=event), \
                patch.object(worker_pods, "check_pod"), \
                patch.object(worker_pods, "wait_success"), \
                patch.object(worker_pods, "k8s_stream", side_effect=release) as stream, \
                patch("krkn.scenario_plugins.gpu.gpu_scenario_plugin.time.sleep"):
            self.plugin._coordinate(
                lib, [("worker-n1", "default"), ("worker-n2", "default")],
                ["n1", "n2"], {
                    "n1": [{"namespace": "target", "name": "app-1", "uid": "original-1"}],
                    "n2": [{"namespace": "target", "name": "app-2", "uid": "original-2"}],
                }, 5, 10, 5, workers, observations,
            )
        self.assertEqual(cli.read_namespaced_pod.call_count, 2)
        for call in cli.read_namespaced_pod.call_args_list:
            connect, read = call.kwargs["_request_timeout"]
            self.assertGreater(connect, 0)
            self.assertGreater(read, 0)
            self.assertLessEqual(connect + read, 5)
        self.assertEqual(stream.call_count, 2)
        clients = [call.args[0].__self__.api_client for call in stream.call_args_list]
        self.assertIsNot(*clients)
        self.assertEqual(workers["n1"].phase, "complete")
        self.assertEqual(workers["n1"].device_execution_stats["gpu-n1"], {"requested_bytes": 1024})
        self.assertEqual(workers["n1"].observation_errors, {"holding": ["driver timed out"]})
        self.assertEqual(observations["n1", "baseline"].snapshot.errors, ["timed out"])
        holding, = observations["n1", "holding"].snapshot.measurements
        self.assertEqual(holding.field, "gpu_utilization_percent")
        self.assertEqual(holding.value, 0)
        self.assertIs(holding.status, Availability.AVAILABLE)
        self.assertEqual(observations["n2", "after_release"].node_name, "n2")

    def test_succeeded_worker_can_publish_complete_after_log_poll(self):
        lib = SimpleNamespace(cli=MagicMock())
        worker = GpuWorkerTelemetry("n1")
        with patch.object(worker_events, "last_event", side_effect=[
            {"phase": "ready"}, {"phase": "holding"},
            {"phase": "complete", "gpus": [{"uuid": "gpu-1", "freed_bytes": 1024}]},
        ]), patch.object(worker_pods, "check_pod", side_effect=["Running", "Succeeded"]), \
                patch.object(worker_pods, "release_workers"), patch.object(worker_pods, "wait_success"):
            self.plugin._coordinate(
                lib, [("worker", "default")], ["n1"], {"n1": []},
                5, 10, 5, {"n1": worker}, {},
            )
        self.assertEqual(worker.phase, "complete")
        self.assertEqual(worker.device_execution_stats, {"gpu-1": {"freed_bytes": 1024}})

    def test_release_requires_remote_success_and_rejects_late_handshake(self):
        with ApiClient() as api:
            cli = CoreV1Api(api)
            for late, still_open, exit_code, error, message in (
                (False, False, 1, RuntimeError, "release exited 1: Read-only file system"),
                (False, True, None, TimeoutError, "release timed out"),
                (True, False, 0, TimeoutError, "release expired"),
            ):
                with self.subTest(late=late, still_open=still_open, exit_code=exit_code):
                    connection = MagicMock(returncode=exit_code, is_open=lambda: still_open)
                    connection.read_stderr.return_value = "Read-only file system\n"
                    cancelled = threading.Event()

                    def open_connection(*args, **kwargs):
                        if late:
                            cancelled.set()
                        return connection

                    with patch.object(worker_pods, "k8s_stream", side_effect=open_connection), \
                            self.assertRaisesRegex(error, message):
                        worker_pods.release_worker(cli, "worker", "default", float("inf"), cancelled)
                    connection.close.assert_called_once()
                    if late:
                        connection.write_stdin.assert_not_called()
                    else:
                        connection.write_stdin.assert_called_once_with("start\n")

    def test_stalled_exec_handshake_cannot_release_late(self):
        unblock = threading.Event()
        closed = threading.Event()
        connection = MagicMock()
        connection.close.side_effect = lambda **_kwargs: closed.set()

        def open_connection(*_args, **_kwargs):
            unblock.wait(2)
            return connection

        with ApiClient() as api, patch.object(worker_pods, "k8s_stream", side_effect=open_connection):
            try:
                with self.assertRaisesRegex(TimeoutError, "release timed out"):
                    worker_pods.release_worker(
                        CoreV1Api(api), "worker", "default", time.monotonic() + 0.2, threading.Event(),
                    )
            finally:
                unblock.set()
            self.assertTrue(closed.wait(1))
        connection.write_stdin.assert_not_called()

    def test_setup_timeout_prevents_barrier_release(self):
        lib = SimpleNamespace(cli=MagicMock())
        with patch.object(worker_events, "last_event", return_value=None), \
                patch.object(worker_pods, "check_pod"), \
                patch("krkn.scenario_plugins.gpu.gpu_scenario_plugin.time.monotonic", side_effect=[0, 0, 6]), \
                patch("krkn.scenario_plugins.gpu.gpu_scenario_plugin.time.sleep"), \
                patch.object(worker_pods, "k8s_stream") as stream:
            with self.assertRaisesRegex(TimeoutError, "ready barrier"):
                self.plugin._coordinate(
                    lib, [("worker", "default")], ["n1"], {"n1": []}, 5, 10, 5,
                    {"n1": GpuWorkerTelemetry("n1")}, {},
                )
        stream.assert_not_called()

    def test_replacement_or_worker_error_fails_before_release(self):
        lib = SimpleNamespace(cli=MagicMock())
        target = SimpleNamespace(metadata=SimpleNamespace(uid="replacement"), spec=SimpleNamespace(node_name="n1"))
        lib.cli.read_namespaced_pod.return_value = target
        with patch.object(worker_events, "last_event", return_value={"phase": "ready"}), \
                patch.object(worker_pods, "check_pod"), patch.object(worker_pods, "release_workers") as release:
            with self.assertRaisesRegex(RuntimeError, "changed or is no longer Running"):
                self.plugin._coordinate(
                    lib, [("worker", "default")], ["n1"],
                    {"n1": [{"namespace": "target", "name": "app", "uid": "old"}]}, 5, 10, 5,
                    {"n1": GpuWorkerTelemetry("n1")}, {},
                )
        release.assert_not_called()
        with patch.object(worker_events, "last_event", return_value={"phase": "error", "message": "allocation failed"}), \
                patch.object(worker_pods, "check_pod"):
            with self.assertRaisesRegex(RuntimeError, "allocation failed"):
                self.plugin._coordinate(
                    lib, [("worker", "default")], ["n1"], {"n1": []}, 5, 10, 5,
                    {"n1": GpuWorkerTelemetry("n1")}, {},
                )

    def test_worker_pod_exit_checks(self):
        cli = MagicMock()
        failed = SimpleNamespace(
            status=SimpleNamespace(
                phase="Running",
                container_statuses=[SimpleNamespace(state=SimpleNamespace(
                    terminated=SimpleNamespace(exit_code=7)
                ))],
            )
        )
        cli.read_namespaced_pod.return_value = failed
        with self.assertRaisesRegex(RuntimeError, "exited 7"):
            worker_pods.check_pod(cli, "worker", "default", request_timeout=10)
        cli.read_namespaced_pod.return_value = SimpleNamespace(
            status=SimpleNamespace(phase="Succeeded", container_statuses=[])
        )
        with self.assertRaisesRegex(RuntimeError, "exited before completion"):
            worker_pods.check_pod(cli, "worker", "default", require_active=True, request_timeout=10)

    def test_success_wait_and_idempotent_cleanup(self):
        cli = MagicMock()
        cli.read_namespaced_pod.return_value = SimpleNamespace(status=SimpleNamespace(
            phase="Succeeded",
            container_statuses=[SimpleNamespace(state=SimpleNamespace(
                terminated=SimpleNamespace(exit_code=0)
            ))],
        ))
        worker_pods.wait_success(cli, "worker", "default", time.monotonic() + 1)
        cli.read_namespaced_pod.return_value = SimpleNamespace(status=SimpleNamespace(
            phase="Succeeded",
            container_statuses=[SimpleNamespace(state=SimpleNamespace(
                terminated=SimpleNamespace(exit_code=2)
            ))],
        ))
        with self.assertRaisesRegex(RuntimeError, "did not exit successfully"):
            worker_pods.wait_success(cli, "worker", "default", time.monotonic() + 1)

        cli.delete_namespaced_pod.side_effect = ApiException(status=404)
        self.assertTrue(self.plugin._delete_bounded(cli, "missing", "default"))
        cli.delete_namespaced_pod.assert_called_once_with(
            "missing", "default", grace_period_seconds=10, _request_timeout=10
        )
        cli.delete_namespaced_pod.side_effect = None
        cli.read_namespaced_pod.side_effect = ApiException(status=404)
        self.assertTrue(self.plugin._delete_bounded(cli, "worker", "default"))

    def test_rollback_delete_errors_propagate_and_deploy_reports_errors(self):
        cli = MagicMock()
        cli.delete_namespaced_pod.side_effect = ApiException(status=404)
        telemetry = MagicMock()
        telemetry.get_lib_kubernetes.return_value = SimpleNamespace(cli=cli)
        self.plugin.rollback_gpu_pod(
            RollbackContent(namespace="default", resource_identifier="worker"), telemetry
        )
        cli.delete_namespaced_pod.assert_called_once_with(
            "worker", "default", grace_period_seconds=10, _request_timeout=10
        )

        cli.delete_namespaced_pod.side_effect = None
        cli.read_namespaced_pod.side_effect = ApiException(status=404)
        self.plugin.rollback_gpu_pod(
            RollbackContent(namespace="default", resource_identifier="worker"), telemetry
        )
        cli.delete_namespaced_pod.side_effect = ApiException(status=500)
        with self.assertRaises(ApiException):
            self.plugin.rollback_gpu_pod(
                RollbackContent(namespace="default", resource_identifier="worker"), telemetry
            )
        lib = SimpleNamespace(
            cli=MagicMock(), create_obj=MagicMock(side_effect=RuntimeError("create failed"))
        )
        with self.assertRaisesRegex(RuntimeError, "create failed"):
            worker_pods.deploy_workers(
                lib, "default",
                [{"metadata": {"name": "one"}}, {"metadata": {"name": "two"}}], 5,
            )

    def test_runtime_class_override_does_not_require_discovery(self):
        lib = SimpleNamespace(cli=MagicMock())
        result = worker_pods.resolve_runtime_class(lib, {"runtime-class-name": "custom-gpu"})
        self.assertEqual(result, "custom-gpu")
        self.runtime_api.read_runtime_class.assert_not_called()

    def test_absent_nvidia_runtime_uses_default(self):
        self.runtime_api.read_runtime_class.side_effect = ApiException(status=404)
        lib = SimpleNamespace(cli=MagicMock())
        runtime_class = worker_pods.resolve_runtime_class(lib, {})
        options = {
            "gpu_ids": "all", "duration": 1, "setup_timeout": 5, "recovery_timeout": 5,
            "fault_env": {"GPU_VRAM": "1Mi", "GPU_MEMORY_RESERVE": "64Mi"},
        }
        manifest = worker_spec.build_worker_pod(
            "worker", "node", "image", "vram-pressure",
            options, {}, [], runtime_class=runtime_class,
        )
        self.assertNotIn("runtimeClassName", manifest["spec"])

    def test_runtime_discovery_errors_are_not_silently_ignored(self):
        for status in (403, 500):
            with self.subTest(status=status):
                self.runtime_api.read_runtime_class.side_effect = ApiException(status=status)
                with self.assertRaisesRegex(RuntimeError, "node.k8s.io/runtimeclasses"):
                    worker_pods.resolve_runtime_class(SimpleNamespace(cli=MagicMock()), {})

    def test_fast_exit_logs_are_captured_before_cleanup(self):
        for phase in ("Failed", "Running"):
            with self.subTest(phase=phase), tempfile.NamedTemporaryFile(mode="w") as scenario:
                yaml.safe_dump({
                    "node-selector": "role=gpu", "image": "image", "fault-type": "vram-pressure",
                    "duration": 20, "gpu-vram": "256Mi",
                }, scenario)
                scenario.flush()
                order = []
                worker_error = json.dumps({
                    "phase": "error", "message": "cannot load CUDA driver library",
                    "cleanup": {"gpu-1": {"post_release_free_bytes": 1024, "freed_bytes": 512}},
                    "gpus": [{
                        "uuid": "gpu-1", "post_release_cuda_free_bytes": 1024,
                        "requested_bytes": 4096, "freed_bytes": 512,
                    }],
                })
                cli = MagicMock()
                cli.read_namespaced_pod.return_value = SimpleNamespace(status=SimpleNamespace(
                    phase=phase, container_statuses=[SimpleNamespace(
                        state=SimpleNamespace(terminated=SimpleNamespace(exit_code=1))
                    )],
                ))
                cli.read_namespaced_pod_log.side_effect = lambda *_args, **_kwargs: (
                    order.append("logs") or HTTPResponse(body=BytesIO(worker_error.encode()), preload_content=False)
                )
                lib = SimpleNamespace(cli=cli, create_obj=MagicMock())
                lib.create_obj.side_effect = lambda body, namespace, create: create(body=body, namespace=namespace)
                telemetry = MagicMock()
                telemetry.get_lib_kubernetes.return_value = lib
                with patch.dict(os.environ, {}, clear=True), \
                        patch.object(targeting, "select_nodes", return_value=["node"]), \
                        patch.object(self.plugin, "_register_rollback", return_value=True), \
                        patch.object(self.plugin, "_delete_bounded", side_effect=lambda *_args: order.append("cleanup") or True), \
                        patch("krkn.scenario_plugins.gpu.gpu_scenario_plugin.time.sleep") as sleep, \
                        self.assertLogs(level="ERROR") as captured:
                    scenario_telemetry = ScenarioTelemetry()
                    result = self.plugin.run("run-id", scenario.name, telemetry, scenario_telemetry)
                self.assertEqual(result, 1)
                self.assertEqual(order, ["logs", "logs", "cleanup"])
                worker, = scenario_telemetry.gpu.workers
                self.assertEqual(worker.phase, "error")
                self.assertEqual(worker.device_execution_stats, {
                    "gpu-1": {
                        "post_release_cuda_free_bytes": 1024, "requested_bytes": 4096, "freed_bytes": 512,
                    },
                })
                self.assertIn(worker_error, "\n".join(captured.output))
                sleep.assert_not_called()

    def test_startup_can_wait_for_running_without_reading_logs(self):
        cli = MagicMock()
        cli.read_namespaced_pod.side_effect = [
            SimpleNamespace(status=SimpleNamespace(phase=phase, container_statuses=[]))
            for phase in ("Pending", "Running")
        ]
        lib = SimpleNamespace(cli=cli, create_obj=MagicMock())
        lib.create_obj.side_effect = lambda body, namespace, create: create(body=body, namespace=namespace)
        with patch.object(worker_pods.time, "monotonic", return_value=0), \
                patch.object(worker_pods.time, "sleep"):
            worker_pods._start_worker(lib, {"metadata": {"name": "worker"}}, "default", 5, threading.Event())
        self.assertEqual(cli.read_namespaced_pod.call_count, 2)
        cli.read_namespaced_pod_log.assert_not_called()

    def test_startup_timeout_preserves_waiting_reason_when_logs_unavailable(self):
        cli = MagicMock()
        cli.read_namespaced_pod.return_value = SimpleNamespace(status=SimpleNamespace(
            phase="Pending", container_statuses=[SimpleNamespace(state=SimpleNamespace(
                terminated=None, waiting=SimpleNamespace(reason="ImagePullBackOff")
            ))],
        ))
        cli.read_namespaced_pod_log.side_effect = ApiException(status=400)
        lib = SimpleNamespace(cli=cli, create_obj=MagicMock())
        with patch.object(worker_pods.time, "monotonic", side_effect=[0, 0, 0, 6, 6]):
            with self.assertRaises(RuntimeError) as caught:
                worker_pods._start_worker(lib, {"metadata": {"name": "worker"}}, "default", 5, threading.Event())
        self.assertIn("ImagePullBackOff", str(caught.exception))
        self.assertIn("400", str(caught.exception))

    def test_limit_rollback_waits_for_acknowledgement(self):
        cli = MagicMock()
        for fault in ("clock-limit", "power-limit"):
            with self.subTest(fault=fault):
                ready = {"phase": "ready", "fault_type": fault}
                restored = {"phase": "error", "fault_type": fault, "restoration_safe": True}
                with patch.object(worker_events, "last_event", side_effect=[ready, restored]), \
                        patch.object(worker_pods, "release_worker") as stop:
                    actual = self.plugin._finish_limit_worker(cli, "worker", "test", 1, True)
                self.assertIs(actual, restored)
                self.assertEqual(stop.call_args.kwargs["marker"], "/tmp/krkn-gpu-start-stop")

                with patch.object(worker_events, "last_event", return_value={**restored, "restoration_safe": False}):
                    with self.assertRaisesRegex(RuntimeError, "did not confirm safe restoration"):
                        self.plugin._finish_limit_worker(cli, "worker", "test", 1, True)

    def test_never_started_limit_worker_is_deleted_by_rollback(self):
        cli = MagicMock()
        cli.read_namespaced_pod.return_value = V1Pod(
            spec=V1PodSpec(containers=[], restart_policy="Never"),
            status=V1PodStatus(phase="Pending", container_statuses=[V1ContainerStatus(
                name="gpu-worker", image="worker", image_id="", ready=False, restart_count=0,
                state=V1ContainerState(waiting=V1ContainerStateWaiting(reason="ImagePullBackOff")),
            )]),
        )
        telemetry = MagicMock()
        telemetry.get_lib_kubernetes.return_value.cli = cli
        with tempfile.TemporaryDirectory() as rollback_dir, \
                patch.object(RollbackConfig, "versions_directory", rollback_dir), \
                patch.object(worker_pods, "delete_worker") as delete, \
                patch.object(self.plugin.__class__, "_finish_limit_worker") as finish:
            self.plugin.rollback_handler.set_context("run-id")
            try:
                self.assertTrue(self.plugin._register_rollback("worker", "test", "power-limit"))
            finally:
                self.plugin.rollback_handler.clear_context()
            execute_rollback_version_files(telemetry, "run-id", "gpu_scenarios", ignore_auto_rollback_config=True)
        delete.assert_called_once_with(cli, "worker", "test")
        finish.assert_not_called()

    def test_limit_deployment_failure_deletes_workers_before_barrier(self):
        with patch.dict(os.environ, {}, clear=True), \
                patch.object(targeting, "select_nodes", return_value=["node"]), \
                patch.object(targeting, "require_dedicated_gpus"), \
                patch.object(self.plugin, "_register_rollback", return_value=True), \
                patch.object(worker_pods, "deploy_workers", side_effect=RuntimeError("ImagePullBackOff")), \
                patch.object(self.plugin, "_finish_limit_worker") as finish, \
                patch.object(self.plugin, "_delete_bounded", return_value=True) as delete:
            result = self._run_with_config({
                "fault-type": "power-limit", "gpu-power-limit-w": 60, "node-selector": "pool=gpu",
            })
        self.assertEqual(result, 1)
        finish.assert_not_called()
        delete.assert_called_once()

    def test_no_gpu_nodes_fails_before_workload_deployment(self):
        self.runtime_api.reset_mock()
        cpu = SimpleNamespace(
            metadata=SimpleNamespace(name="cpu"),
            status=SimpleNamespace(
                allocatable={"cpu": "4"}, capacity={"cpu": "4"},
                conditions=[SimpleNamespace(type="Ready", status="True")],
            ),
        )
        cli = MagicMock()
        cli.list_node.return_value = SimpleNamespace(items=[cpu], metadata=SimpleNamespace(_continue=None))
        with patch.dict(os.environ, {}, clear=True), \
                patch.object(worker_pods, "deploy_workers") as deploy, \
                self.assertLogs(level="ERROR") as logs:
            result = self._run_with_config({"node-selector": "pool=cpu"}, cli=cli)
        self.assertEqual(result, 1)
        self.assertIn("no available GPU nodes", "\n".join(logs.output))
        self.runtime_api.read_runtime_class.assert_not_called()
        deploy.assert_not_called()

    def test_non_positive_clock_ceiling_fails_before_node_lookup(self):
        for value in (0, -1):
            with self.subTest(value=value), patch.dict(os.environ, {}, clear=True), \
                    patch.object(targeting, "select_nodes") as select, self.assertLogs(level="ERROR") as logs:
                result = self._run_with_config({
                    "fault-type": "clock-limit", "gpu-clock-mhz": value, "node-selector": "pool=gpu",
                })
                self.assertEqual(result, 1)
                self.assertIn("GPU_CLOCK_MHZ requires positive whole MHz", "\n".join(logs.output))
                select.assert_not_called()

    def test_invalid_power_limits_fail_before_node_lookup(self):
        for value, message in (
            ("65.1", "positive whole watts"),
            ("0", "positive whole watts"),
            ("65,60,55", "one value per GPU ID"),
        ):
            with self.subTest(value=value), patch.dict(os.environ, {}, clear=True), \
                    patch.object(targeting, "select_nodes") as select, self.assertLogs(level="ERROR") as logs:
                result = self._run_with_config({
                    "fault-type": "power-limit", "gpu-power-limit-w": value,
                    "gpu-ids": "1,0", "node-selector": "pool=gpu",
                })
            self.assertEqual(result, 1)
            self.assertIn(message, "\n".join(logs.output))
            select.assert_not_called()

    def _run_with_config(self, config, cli=None):
        telemetry = MagicMock()
        telemetry.get_lib_kubernetes.return_value = SimpleNamespace(cli=cli if cli is not None else MagicMock())
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8") as scenario:
            yaml.safe_dump({"image": "image", "fault-type": "vram-pressure",
                            "gpu-vram": "20%", "duration": 10, **config}, scenario)
            scenario.flush()
            return self.plugin.run("run-id", scenario.name, telemetry, ScenarioTelemetry())


if __name__ == "__main__":
    unittest.main()
