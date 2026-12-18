# Copyright 2026 The Krkn Authors
# SPDX-License-Identifier: Apache-2.0

"""Tests for GPU targeting, worker Pod specs, and worker log transport."""

import json
import unittest
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from kubernetes.client import ApiClient, CoreV1Api
from urllib3.exceptions import ReadTimeoutError
from urllib3.response import HTTPResponse

from krkn.scenario_plugins.gpu import targeting, worker_events, worker_spec
from tests.gpu_worker_fixtures import UUID0, UUID1


class GpuControllerComponentTests(unittest.TestCase):
    def test_gpu_selector_and_per_device_value_contract_for_all_faults(self):
        for fault, key, values in (
            ("vram-pressure", "gpu-vram", "20%,2Gi"),
            ("compute-pressure", "gpu-compute-duty-cycle", "20,30"),
            ("clock-limit", "gpu-clock-mhz", "1100,1200"),
            ("power-limit", "gpu-power-limit-w", "60,70"),
        ):
            config = {"duration": 10, "node-selector": "gpu=yes", key: values}
            for selector, expected in ((" ALL ", "all"), (f"{UUID1}, {UUID0}", f"{UUID1},{UUID0}")):
                with self.subTest(fault=fault, selector=selector):
                    options = worker_spec.validate_worker_options({**config, "gpu-ids": selector}, fault)
                    self.assertEqual(options["gpu_ids"], expected)
            with self.subTest(fault=fault, selector=UUID1):
                with self.assertRaisesRegex(ValueError, "one value per GPU ID"):
                    worker_spec.validate_worker_options({**config, "gpu-ids": UUID1}, fault)
                options = worker_spec.validate_worker_options(
                    {**config, "gpu-ids": UUID1, key: values.split(",")[0]}, fault,
                )
                self.assertEqual(options["gpu_ids"], UUID1)
            with self.subTest(fault=fault, selector=f"all,{UUID1}"):
                with self.assertRaisesRegex(ValueError, "cannot combine 'all'"):
                    worker_spec.validate_worker_options({**config, "gpu-ids": f"all,{UUID1}"}, fault)

    def test_pod_targeting_groups_and_rejects_bad_matching_pods(self):
        def pod(name, node, gpu=True, phase="Running", resource="nvidia.com/mig-1g.5gb"):
            resources = {resource: "1"} if gpu else {}
            container = SimpleNamespace(resources=SimpleNamespace(limits=resources, requests={}))
            return SimpleNamespace(
                metadata=SimpleNamespace(namespace="target", name=name, uid=name + "-uid"),
                status=SimpleNamespace(phase=phase), spec=SimpleNamespace(node_name=node, containers=[container]),
            )

        lib = SimpleNamespace(cli=SimpleNamespace(list_namespaced_pod=MagicMock(return_value=SimpleNamespace(
            items=[pod("a", "node-1"), pod("a", "node-1"), pod("b", "node-1"),
                   pod("c", "node-2", resource="nvidia.com/gpu.other")],
            metadata=SimpleNamespace(_continue=None),
        ))))
        selected = targeting.select_pods(lib, "target", "app=gpu", {})
        self.assertEqual([target["name"] for target in selected["node-1"]], ["a", "b"])
        self.assertEqual(selected["node-2"][0]["uid"], "c-uid")
        lib.cli.list_namespaced_pod.return_value.items = [pod("bad", "node-1", gpu=False)]
        with self.assertRaisesRegex(ValueError, "no NVIDIA GPU"):
            targeting.select_pods(lib, "target", "app=gpu", {})
        lib.cli.list_namespaced_pod.return_value.items = [pod("bad", None)]
        with self.assertRaisesRegex(ValueError, "not Running"):
            targeting.select_pods(lib, "target", "app=gpu", {})

    def test_gpu_metadata_pagination_uses_transport_timeouts(self):
        with ApiClient() as api:
            lib = SimpleNamespace(cli=CoreV1Api(api))
            selections = {
                "node": lambda: targeting.select_nodes(lib, "role=gpu", {}),
                "pod": lambda: targeting.select_pods(lib, "target", "app=gpu", {}),
            }
            for kind, select in selections.items():
                first_page = HTTPResponse(
                    status=200, body=b'{"metadata":{"continue":"next"},"items":[]}'
                )
                with self.subTest(kind=kind), patch.object(
                    api.rest_client.pool_manager, "request",
                    side_effect=[first_page, ReadTimeoutError(None, "", "metadata read timed out")],
                ) as request:
                    with self.assertRaises(ReadTimeoutError):
                        select()
                    for call in request.call_args_list:
                        timeout = call.kwargs["timeout"]
                        self.assertIsNotNone(timeout)
                        self.assertGreater(timeout.connect_timeout, 0)
                        self.assertGreater(timeout.read_timeout, 0)

    def test_worker_manifest_target_mounts_and_runtime_options(self):
        config = {
            "driver-root": "/run/nvidia/driver", "service-account": "gpu-runner",
            "image-pull-secrets": "secret-a,secret-b",
        }
        options = {
            "gpu_ids": "all", "duration": 30, "setup_timeout": 120, "recovery_timeout": 30,
            "fault_env": {"GPU_VRAM": "20%", "GPU_MEMORY_RESERVE": "64Mi"},
        }
        targets = [{"namespace": "target", "name": "application", "uid": "uid-1"}]
        manifest = worker_spec.build_worker_pod(
            "worker", "node-1", "image", "vram-pressure",
            options, config, targets, runtime_class="nvidia",
        )
        spec = manifest["spec"]
        container = spec["containers"][0]
        env = {item["name"]: item["value"] for item in container["env"]}
        self.assertNotIn("command", container)
        self.assertTrue(container["securityContext"]["privileged"])
        self.assertEqual(spec["restartPolicy"], "Never")
        self.assertEqual(spec["terminationGracePeriodSeconds"], 10)
        self.assertFalse(spec["automountServiceAccountToken"])
        self.assertEqual(spec["runtimeClassName"], "nvidia")
        self.assertEqual(spec["serviceAccountName"], "gpu-runner")
        self.assertEqual(spec["imagePullSecrets"], [{"name": "secret-a"}, {"name": "secret-b"}])
        self.assertNotIn("gpu", container["resources"])
        self.assertEqual(json.loads(env["GPU_TARGET_PODS"])[0]["uid"], "uid-1")
        mounts = {mount["mountPath"]: mount for mount in container["volumeMounts"]}
        self.assertEqual(mounts["/tmp"]["name"], "worker-tmp")
        self.assertIn({"name": "worker-tmp", "emptyDir": {}}, spec["volumes"])
        self.assertTrue(mounts["/var/lib/kubelet/pod-resources"]["readOnly"])
        self.assertTrue(mounts["/host-driver"]["readOnly"])
        self.assertIn("/host-driver/usr/lib64", env["LD_LIBRARY_PATH"])
        self.assertIn("/host-driver/usr/bin", env["PATH"])
        self.assertEqual(env["PATH"].split(":")[0], "/opt/venv/bin")
        self.assertEqual(spec["activeDeadlineSeconds"], 240)

    def test_log_polling_reads_raw_json_and_rejects_bad_events(self):
        cli = MagicMock()
        cli.read_namespaced_pod_log.return_value = HTTPResponse(
            body=BytesIO(json.dumps({"phase": "ready", "gpus": []}).encode()), preload_content=False,
        )
        self.assertEqual(worker_events.last_event(cli, "worker", "default")["phase"], "ready")
        cli.read_namespaced_pod_log.assert_called_once_with(
            "worker", "default", tail_lines=1, _request_timeout=10, _preload_content=False,
        )
        cli.read_namespaced_pod_log.return_value = HTTPResponse(body=BytesIO(b"not-json"), preload_content=False)
        with self.assertRaisesRegex(RuntimeError, "invalid JSON"):
            worker_events.last_event(cli, "worker", "default")

    def test_single_json_event_survives_kubernetes_sdk_log_handling(self):
        with ApiClient() as api:
            cli = CoreV1Api(api)
            for phase in ("ready", "holding", "complete", "error"):
                event = {
                    "phase": phase, "message": "GPU's memory",
                    "gpus": [{"actual_bytes": 268435456}],
                    "free_delta_within_tolerance": True, "error": None,
                }
                response = HTTPResponse(
                    body=BytesIO(json.dumps(event).encode()), status=200,
                    headers={"Content-Type": "text/plain"}, preload_content=False,
                )
                with self.subTest(phase=phase), patch.object(api.rest_client, "GET", return_value=response):
                    self.assertEqual(worker_events.last_event(cli, "worker", "default"), event)
                self.assertTrue(response.closed)

    def test_raw_log_reader_preserves_last_line_and_empty_logs(self):
        event = {"phase": "holding", "gpus": []}
        for payload, expected in (
            (json.dumps({"phase": "ready"}) + "\n" + json.dumps(event) + "\n", event),
            ("", None),
        ):
            with self.subTest(payload=payload), ApiClient() as api:
                response = HTTPResponse(
                    body=BytesIO(payload.encode()), status=200, preload_content=False,
                )
                with patch.object(api.rest_client, "GET", return_value=response):
                    self.assertEqual(worker_events.last_event(CoreV1Api(api), "worker", "default"), expected)
