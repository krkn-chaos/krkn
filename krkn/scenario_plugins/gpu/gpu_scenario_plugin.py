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

import concurrent.futures
import json
import logging
import threading
import time
import uuid

import yaml
from kubernetes.client.exceptions import ApiException
from krkn_lib.gpu import GpuScenarioTelemetry, GpuWorkerTelemetry
from krkn_lib.models.telemetry import ScenarioTelemetry
from krkn_lib.telemetry.ocp import KrknTelemetryOpenshift

from krkn.rollback.config import RollbackContent
from krkn.rollback.handler import set_rollback_context_decorator
from krkn.scenario_plugins.abstract_scenario_plugin import AbstractScenarioPlugin
from krkn.scenario_plugins.gpu import targeting, worker_events, worker_pods, worker_spec
from krkn.scenario_plugins.gpu.runtime.common import STOP_FILE
from krkn.scenario_plugins.gpu.runtime.parameters import LIMIT_FAULTS, validate_fault

_FAULT_LABEL = {
    "vram-pressure": "VRAM", "compute-pressure": "compute",
    "clock-limit": "SM clock", "power-limit": "power",
}


class GpuScenarioPlugin(AbstractScenarioPlugin):
    """Run a coordinated NVIDIA GPU fault on each selected node."""

    def __init__(self, scenario_type: str = "gpu_scenarios"):
        super().__init__(scenario_type=scenario_type)

    def get_scenario_types(self) -> list[str]:
        """Return the GPU scenario configuration key."""
        return ["gpu_scenarios"]

    @set_rollback_context_decorator
    def run(
        self,
        run_uuid: str,
        scenario: str,
        lib_telemetry: KrknTelemetryOpenshift,
        scenario_telemetry: ScenarioTelemetry,
    ) -> int:
        """Deploy, coordinate, and clean up GPU pressure workers."""
        gpu_run = None
        workers = {}
        observations = {}
        pods: list[tuple[str, str]] = []
        lib_k8s = None
        fault = None
        result = 1
        exit_reason = "completed and cleaned up"
        workers_deployed = False
        try:
            with open(scenario, encoding="utf-8") as scenario_file:
                config = worker_spec.load_config(yaml.safe_load(scenario_file))
            lib_k8s = lib_telemetry.get_lib_kubernetes()
            namespace = str(config.get("namespace") or "default")
            image = config.get("image")
            if not image:
                raise ValueError("GPU worker image must be configured with image or GPU_IMAGE")
            fault = validate_fault(str(config.get("fault-type") or ""))
            gpu_run = scenario_telemetry.gpu = GpuScenarioTelemetry(fault_type=fault)
            options = worker_spec.validate_worker_options(config, fault)
            setup_timeout = options["setup_timeout"]
            recovery_timeout = options["recovery_timeout"]
            node_selector = options["node_selector"]
            pod_selector = options["pod_selector"]

            if node_selector:
                nodes = targeting.select_nodes(lib_k8s, node_selector, config)
                targets = {}
            else:
                target_namespace = str(config.get("target-namespace") or "").strip()
                if not target_namespace:
                    raise ValueError("target-namespace is required with pod-label-selector")
                targets = targeting.select_pods(lib_k8s, target_namespace, pod_selector, config)
                nodes = list(targets)
                if not nodes:
                    raise ValueError("no matching GPU pods found")
            nodes = targeting.sample_nodes(nodes, options["node_count"])
            targets = {node: targets.get(node, []) for node in nodes}

            runtime_class = worker_pods.resolve_runtime_class(lib_k8s, config)

            manifests = []
            for node in nodes:
                if fault in LIMIT_FAULTS:
                    targeting.require_dedicated_gpus(lib_k8s.cli, node, fault)
                pod_name = "krkn-gpu-" + uuid.uuid4().hex[:10]
                manifests.append(worker_spec.build_worker_pod(
                    pod_name, node, image, fault, options, config,
                    targets[node], runtime_class=runtime_class,
                ))
                if not self._register_rollback(pod_name, namespace, fault):
                    raise RuntimeError(f"failed to register rollback for {pod_name}")
                pods.append((pod_name, namespace))
                workers[node] = GpuWorkerTelemetry(node_name=node)
            worker_pods.deploy_workers(lib_k8s, namespace, manifests, setup_timeout)
            workers_deployed = True
            self._coordinate(
                lib_k8s, pods, nodes, targets, setup_timeout, options["duration"], recovery_timeout,
                workers, observations,
            )
            result = 0
        except Exception as exc:
            exit_reason = str(exc) or type(exc).__name__
            logging.exception("GPU scenario failed: %s", exit_reason)
        finally:
            if pods and fault in LIMIT_FAULTS:
                def finish(worker, pod):
                    name, namespace = pod
                    cli = lib_k8s.cli
                    if not workers_deployed:
                        # The start barrier could not have been released.
                        worker.restoration_safe = True
                        worker.pod_deleted = self._delete_bounded(cli, name, namespace)
                        return
                    try:
                        event = self._finish_limit_worker(cli, name, namespace, recovery_timeout, result != 0)
                        worker_events.record_event(worker, observations, event)
                        worker.pod_deleted = self._delete_bounded(cli, name, namespace)
                    except Exception as exc:
                        worker_events.collect_worker_evidence(cli, name, namespace, worker, observations)
                        worker.restoration_safe = False
                        worker.pod_deleted = False
                        logging.error("GPU %s restoration unverified for %s/%s: %s", fault, namespace, name, exc)

                with concurrent.futures.ThreadPoolExecutor(max_workers=len(pods)) as pool:
                    futures = [pool.submit(finish, worker, pod) for worker, pod in zip(workers.values(), pods, strict=True)]
                    for future in futures:
                        future.result()
                if not all(worker.pod_deleted for worker in workers.values()):
                    if result == 0:
                        exit_reason = "worker restoration or deletion was not confirmed"
                    result = 1
            elif lib_k8s is not None:
                cli = lib_k8s.cli
                if result != 0:
                    for worker, (name, namespace) in zip(workers.values(), pods, strict=True):
                        worker_events.collect_worker_evidence(cli, name, namespace, worker, observations)
                for worker, (name, namespace) in zip(workers.values(), pods, strict=True):
                    worker.pod_deleted = self._delete_bounded(cli, name, namespace)
                    if not worker.pod_deleted:
                        if result == 0:
                            exit_reason = "worker deletion was not confirmed"
                        result = 1
            if gpu_run is not None:
                gpu_run.workers = list(workers.values())
                gpu_run.observations.extend(
                    observations[node, phase]
                    for node in workers
                    for phase in worker_events.OBSERVATION_PHASES
                    if (node, phase) in observations
                )
        logging.log(logging.ERROR if result else logging.INFO, "GPU scenario exit code %d: %s", result, exit_reason)
        return result

    def _register_rollback(self, name: str, namespace: str, fault=None) -> bool:
        return self.rollback_handler.set_rollback_callable(
            self.rollback_gpu_limit if fault in LIMIT_FAULTS else self.rollback_gpu_pod,
            RollbackContent(namespace=namespace, resource_identifier=name),
        )

    @staticmethod
    def rollback_gpu_pod(rollback_content: RollbackContent, lib_telemetry: KrknTelemetryOpenshift):
        """Gracefully delete a worker with bounded, verified rollback."""
        # The rollback serializer copies this function body without module imports.
        from krkn.scenario_plugins.gpu.worker_pods import delete_worker

        delete_worker(
            lib_telemetry.get_lib_kubernetes().cli,
            rollback_content.resource_identifier, rollback_content.namespace,
        )

    @staticmethod
    def rollback_gpu_limit(rollback_content: RollbackContent, lib_telemetry: KrknTelemetryOpenshift):
        """Request GPU policy restoration before deleting the watchdog pod."""
        # Keep imports here for the standalone rollback file.
        import logging

        from kubernetes.client.exceptions import ApiException

        from krkn.scenario_plugins.gpu.gpu_scenario_plugin import GpuScenarioPlugin
        from krkn.scenario_plugins.gpu.worker_pods import delete_worker, has_never_started

        cli = lib_telemetry.get_lib_kubernetes().cli
        name, namespace = rollback_content.resource_identifier, rollback_content.namespace
        try:
            pod = cli.read_namespaced_pod(name, namespace, _request_timeout=10)
        except ApiException as exc:
            if exc.status != 404:
                raise
            logging.warning("GPU watchdog %s/%s no longer exists; no rollback action available", namespace, name)
            return
        if not has_never_started(pod):
            GpuScenarioPlugin._finish_limit_worker(cli, name, namespace, 30, True)
        delete_worker(cli, name, namespace)

    @staticmethod
    def _finish_limit_worker(cli, name, namespace, recovery_timeout, request_stop):
        deadline = time.monotonic() + recovery_timeout
        message = "no safe restoration event; retaining watchdog pod"

        def terminal():
            try:
                event = worker_events.last_event(
                    cli, name, namespace, request_timeout=worker_pods.request_timeout(deadline, message),
                )
            except ApiException as exc:
                if exc.status == 400:
                    return None
                raise
            if event and event.get("fault_type") in LIMIT_FAULTS and event["phase"] in ("complete", "error"):
                if event.get("restoration_safe") is not True:
                    raise RuntimeError("worker did not confirm safe restoration")
                return event

        event = terminal()
        if event:
            return event
        if request_stop:
            try:
                worker_pods.release_worker(
                    cli, name, namespace, min(deadline, time.monotonic() + 5),
                    threading.Event(), marker=STOP_FILE,
                )
            except Exception as exc:
                logging.warning("Could not signal GPU worker %s/%s; waiting for watchdog: %s", namespace, name, exc)
        while time.monotonic() < deadline:
            event = terminal()
            if event:
                return event
            time.sleep(min(0.25, max(0, deadline - time.monotonic())))
        raise TimeoutError(message)

    def _coordinate(
        self, lib_k8s, pods, nodes, targets, setup_timeout, duration, recovery_timeout,
        workers, observations,
    ):
        cli = lib_k8s.cli
        pod_map = dict(zip(nodes, pods))
        ready = set()
        setup_deadline = time.monotonic() + setup_timeout
        setup_message = "GPU workers did not all reach the ready barrier"
        while len(ready) < len(pods):
            for node, (name, namespace) in pod_map.items():
                if node in ready:
                    continue
                event = worker_events.last_event(
                    cli, name, namespace, request_timeout=worker_pods.request_timeout(setup_deadline, setup_message),
                )
                if event:
                    worker_events.record_event(workers[node], observations, event)
                if event and event.get("phase") == "ready":
                    ready.add(node)
                    logging.info("GPU worker ready on %s: %s", node, json.dumps(event.get("gpus", [])))
                elif event and event.get("phase") == "error":
                    logging.error("GPU worker setup error on %s: %s", node, json.dumps(event))
                    raise RuntimeError(f"GPU worker on {node} setup failed: {event.get('message')}")
                worker_pods.check_pod(
                    cli, name, namespace, require_active=True,
                    request_timeout=worker_pods.request_timeout(setup_deadline, setup_message),
                )
            if len(ready) == len(pods):
                break
            time.sleep(min(1, max(0, setup_deadline - time.monotonic())))

        for node in pod_map:
            for target in targets[node]:
                current = cli.read_namespaced_pod(
                    target["name"], target["namespace"],
                    _request_timeout=worker_pods.request_timeout(setup_deadline, "GPU target revalidation timed out"),
                )
                if (
                    current.metadata.uid != target["uid"]
                    or getattr(current.metadata, "deletion_timestamp", None) is not None
                    or getattr(current.spec, "node_name", None) != node
                    or getattr(current.status, "phase", None) != "Running"
                ):
                    raise RuntimeError(
                        f"target pod {target['namespace']}/{target['name']} changed or is no longer Running"
                    )
        worker_pods.release_workers(cli, pods, min(setup_deadline, time.monotonic() + 10))

        deadline = setup_deadline + duration + recovery_timeout
        message = "GPU workers did not complete within the hold/recovery deadline"
        completed = set()
        observed = {}
        while len(completed) < len(pods):
            for node, (name, namespace) in pod_map.items():
                if node in completed:
                    continue
                event = worker_events.last_event(
                    cli, name, namespace, request_timeout=worker_pods.request_timeout(deadline, message),
                )
                if (
                    (not event or event["phase"] != "error")
                    and worker_pods.check_pod(
                        cli, name, namespace, request_timeout=worker_pods.request_timeout(deadline, message),
                    ) == "Succeeded"
                    and (not event or event["phase"] != "complete")
                ):
                    event = worker_events.last_event(
                        cli, name, namespace, request_timeout=worker_pods.request_timeout(deadline, message),
                    )
                    if not event or event["phase"] not in ("complete", "error"):
                        raise RuntimeError(f"GPU worker pod {namespace}/{name} exited before completion")
                if event and event != observed.get(node):
                    observed[node] = event
                    worker_events.record_event(workers[node], observations, event)
                    phase = event.get("phase")
                    fault = _FAULT_LABEL.get(event.get("fault_type"), "VRAM")
                    if phase == "holding":
                        logging.info("GPU %s pressure on %s: %s", fault, node, json.dumps(event.get("gpus", [])))
                    elif phase == "error":
                        logging.error("GPU worker error on %s: %s", node, json.dumps(event))
                        raise RuntimeError(f"GPU worker on {node} failed: {event.get('message')}")
                    elif phase == "complete":
                        logging.info("GPU %s pressure recovery on %s: %s", fault, node, json.dumps(event.get("gpus", [])))
                        completed.add(node)
            if len(completed) == len(pods):
                break
            time.sleep(min(1, max(0, deadline - time.monotonic())))
        success_deadline = time.monotonic() + recovery_timeout
        for name, namespace in pods:
            worker_pods.wait_success(cli, name, namespace, success_deadline)

    @staticmethod
    def _delete_bounded(cli, name, namespace):
        try:
            worker_pods.delete_worker(cli, name, namespace)
        except Exception as exc:
            logging.warning("Unable to delete GPU worker pod %s/%s: %s", namespace, name, exc)
            return False
        return True
