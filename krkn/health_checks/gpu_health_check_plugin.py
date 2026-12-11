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

"""Monitor NVIDIA device availability independently of the fault being run."""

import logging
import time
from collections.abc import Mapping
from contextlib import contextmanager
from copy import copy
from dataclasses import replace
from datetime import datetime, timezone
from functools import partial
from types import SimpleNamespace

from kubernetes.client import ApiClient, CoreV1Api
from krkn_lib.gpu.reader import AccessPod, KubernetesPodReader
from krkn_lib.models.telemetry.models import ObjectStateCheck

from krkn.health_checks.abstract_health_check_plugin import AbstractHealthCheckPlugin
from krkn.health_checks.gpu_probe import GpuProbe
from krkn.scenario_plugins.gpu.runtime.parameters import parse_gpu_ids, positive_float
from krkn.telemetry_helpers import build_telemetry_record
from krkn.utils.functions import list_with_metadata_timeout


def _record(name, observation, start, end, phase, *, monitoring_ended=False, recovered=False):
    available = observation.reason is None
    identity = observation.uuid or observation.node or "selection"
    scope = f"{identity} on {observation.node}" if observation.uuid and observation.node else identity
    message = f"{scope}: {observation.reason or 'GPU queryable'}"
    if monitoring_ended and not available:
        message += "; monitoring ended without confirmed recovery"
    if recovered:
        message += f"; recovery confirmed {end[1] - start[1]:.2f}s after the post-check started"
    record = build_telemetry_record(
        {
            "check_name": f"{name}: {scope}",
            "kind": "NVIDIA GPU",
            "object_name": identity,
            "condition_type": "Available",
            "condition_status": "True",
            "passed": available,
            "objects_checked": 1,
            "objects_failed": int(not available),
            "message": message,
        },
        available, start[0], end[0], phase, duration=end[1] - start[1],
    )
    return ObjectStateCheck(record)


def _timestamp():
    return datetime.now(timezone.utc), time.monotonic()


def _required_string(config, key):
    value = config.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{key} must be a non-empty string")
    return value.strip()


def _build_probes(config):
    entries = config.get("config")
    if not isinstance(entries, list) or not entries:
        raise ValueError("config must list at least one named GPU check")
    probes = {}
    for entry in entries:
        if not isinstance(entry, Mapping):
            raise ValueError("each GPU check must be a mapping")
        name = _required_string(entry, "name")
        if name in probes:
            raise ValueError(f"duplicate GPU check name {name!r}")
        selector = _required_string(entry, "node_selector")
        ids = parse_gpu_ids(entry.get("gpu_ids", "all"))
        if ids is not None and not all(uuid.startswith("GPU-") and len(uuid) > 4 for uuid in ids):
            raise ValueError("gpu_ids must be 'all' or physical NVIDIA GPU UUIDs")
        probes[name] = GpuProbe(name, selector, set(ids) if ids is not None else None)
    return probes.values()


def _sample_check(probe, api, reader, request_timeout, recovery_timeout, interval):
    start = _timestamp()
    if recovery_timeout is None:
        observations = probe.sample(api, reader, request_timeout)
        return observations, start, _timestamp(), False

    deadline = start[1] + recovery_timeout
    remaining = recovery_timeout
    retried = False
    while True:
        observations = probe.sample(api, reader, min(request_timeout, remaining))
        end = _timestamp()
        remaining = deadline - end[1]
        sample_late = remaining < 0
        failed = any(observation.reason is not None for observation in observations)
        if not failed and remaining >= 0:
            return observations, start, end, retried
        if remaining <= 0:
            break
        time.sleep(min(interval, remaining))
        end = _timestamp()
        remaining = deadline - end[1]
        if remaining <= 0:
            break
        retried = True

    # A sample completed after the deadline cannot confirm recovery for any device.
    reason = "post-check recovery timeout expired"
    observations = [
        replace(observation, reason=f"{observation.reason}; {reason}" if observation.reason else reason)
        if observation.reason or sample_late else observation
        for observation in observations
    ]
    return observations, start, end, False


class GpuHealthCheckPlugin(AbstractHealthCheckPlugin):
    """Track driver visibility and sampled downtime for physical NVIDIA GPUs."""

    def __init__(self, health_check_type="gpu_health_check", iterations=1, krkn_lib=None, **kwargs):
        super().__init__(health_check_type)
        self._iterations = iterations
        self._completed_iterations = 0
        self._krkn_lib = krkn_lib

    def get_health_check_types(self):
        """Return the GPU health check's plugin type."""
        return ["gpu_health_check"]

    def get_config_key(self):
        """Return the main configuration section for this plugin."""
        return "gpu_health_checks"

    def increment_iterations(self):
        """Advance the monitoring loop when a chaos iteration ends."""
        self._completed_iterations += 1

    @contextmanager
    def _open_reader(self, config):
        if self._krkn_lib is None:
            raise ValueError("Kubernetes client is not configured")
        namespace = config.get("operator_namespace")
        if namespace is not None:
            namespace = _required_string(config, "operator_namespace")
        access = config.get("access_pods", {})
        if not isinstance(access, Mapping):
            raise ValueError("access_pods must map node names to existing pods")
        pods = {}
        for node, entry in access.items():
            if not isinstance(entry, Mapping):
                raise ValueError(f"access_pods entry for {node!r} must be a mapping")
            pods[node] = AccessPod(*(_required_string(entry, key) for key in (
                "namespace", "pod_name", "container_name",
            )))
        # Kubernetes exec temporarily replaces the client's request method. Use
        # a private client so it cannot interfere with the scenario's requests.
        configuration = copy(self._krkn_lib.client_config)
        configuration.retries = 0  # The next sample, not the transport, retries.
        with ApiClient(configuration) as api_client:
            core = CoreV1Api(api_client)
            api = SimpleNamespace(
                list_node=partial(list_with_metadata_timeout, core.list_node),
                list_namespaced_pod=partial(list_with_metadata_timeout, core.list_namespaced_pod),
                list_pod_for_all_namespaces=partial(list_with_metadata_timeout, core.list_pod_for_all_namespaces),
                read_namespaced_pod=partial(list_with_metadata_timeout, core.read_namespaced_pod),
                connect_get_namespaced_pod_exec=core.connect_get_namespaced_pod_exec,
            )
            yield api, KubernetesPodReader(api, operator_namespace=namespace, access_pods=pods)

    def run_once(self, config, telemetry_queue=None, phase=None):
        """Check GPUs before or after the run, optionally waiting for recovery."""
        failures = []
        try:
            probes = _build_probes(config)
            timeout = positive_float(config.get("request_timeout"), "request_timeout", default=10)
            recovery_timeout = interval = None
            if phase == "post" and config.get("post_recovery_timeout") is not None:
                recovery_timeout = positive_float(config["post_recovery_timeout"], "post_recovery_timeout")
                interval = positive_float(config.get("interval"), "interval", default=5)
            with self._open_reader(config) as (api, reader):
                for probe in probes:
                    observations, start, end, recovered = _sample_check(
                        probe, api, reader, timeout, recovery_timeout, interval,
                    )
                    if recovered:
                        logging.info(
                            "GPU health check %s: recovery confirmed %.2fs after the post-check started",
                            probe.name, end[1] - start[1],
                        )
                    for observation in observations:
                        record = _record(probe.name, observation, start, end, phase or "pre", recovered=recovered)
                        if not record.passed:
                            failures.append({"message": f"{probe.name}: {record.message}"})
                            logging.warning("GPU health check %s: %s", probe.name, record.message)
                        if telemetry_queue is not None and (not config.get("only_failures") or not record.passed):
                            telemetry_queue.put(record)
        except ValueError as exc:
            logging.error("GPU health check configuration: %s", exc)
            failures.append({"message": str(exc)})
        return {"passed": not failures, "failures": failures}

    def run_health_check(self, config, telemetry_queue):
        """Record per-GPU up/down periods; mark samples that never recovered."""
        periods = {}
        only_failures = config.get("only_failures", False)
        blocking = config.get("exit_on_failure", True)

        def emit(name, observation, start, end, *, monitoring_ended=False):
            if not only_failures or observation.reason is not None:
                telemetry_queue.put(_record(name, observation, start, end, "during", monitoring_ended=monitoring_ended))

        try:
            probes = _build_probes(config)
            timeout = positive_float(config.get("request_timeout"), "request_timeout", default=10)
            interval = positive_float(config.get("interval"), "interval", default=5)
            with self._open_reader(config) as (api, reader):
                while not self._stop_event.is_set() and self._completed_iterations < self._iterations:
                    for probe in probes:
                        if self._stop_event.is_set():
                            break
                        observations = probe.sample(api, reader, timeout)
                        now = _timestamp()
                        current = {observation.identity: observation for observation in observations}
                        previous = periods.setdefault(probe.name, {})
                        for key in previous.keys() - current.keys():
                            observation, started = previous.pop(key)
                            emit(probe.name, observation, started, now)
                        for key, observation in current.items():
                            last, started = previous.get(key, (None, now))
                            if last is not None and (last.reason is None) == (observation.reason is None):
                                continue
                            if last is not None:
                                emit(probe.name, last, started, now)
                            previous[key] = observation, now
                            if observation.reason is not None:
                                if blocking:
                                    self.set_return_value(3)
                                logging.warning("GPU health check %s [%s]: %s", probe.name, key or "selection", observation.reason)
                    self._stop_event.wait(interval)
        except ValueError as exc:
            logging.error("GPU health check configuration: %s", exc)
            if blocking:
                self.set_return_value(3)
        finally:
            end = _timestamp()
            for name, entries in periods.items():
                for observation, started in entries.values():
                    emit(name, observation, started, end, monitoring_ended=True)
