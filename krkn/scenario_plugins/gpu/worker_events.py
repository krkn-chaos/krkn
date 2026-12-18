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

"""GPU worker log parsing and telemetry evidence extraction."""

import json
import logging
import math

from kubernetes.client.exceptions import ApiException
from krkn_lib.gpu import GpuObservation, GpuRestoration


OBSERVATION_PHASES = ("baseline", "holding", "after_release")
INJECTOR_METRICS = (
    "requested_bytes",
    "actual_bytes",
    "freed_bytes",
    "small_allocation_bytes",
    "free_delta_within_tolerance",
    "post_release_cuda_free_bytes",
    "post_release_cuda_total_bytes",
    "compute_duty_cycle",
    "batches_completed",
    "loop_iterations_completed",
    "batches_per_second",
    "launch_wait_seconds",
    "requested_sm_clock_mhz",
    "applied_sm_clock_mhz",
    "max_sm_clock_mhz",
    "clock_target_observed",
    "requested_power_limit_w",
    "original_power_limit_w",
    "min_power_limit_w",
    "max_power_limit_w",
    "applied_power_limit_w",
    "enforced_power_limit_w",
    "power_throttle_observed",
)


def read_worker_logs(cli, name, namespace, tail_lines, *, request_timeout=10):
    """Read raw worker log bytes so JSON is not decoded by the Kubernetes SDK."""
    with cli.read_namespaced_pod_log(
        name, namespace, tail_lines=tail_lines, _request_timeout=request_timeout,
        _preload_content=False,
    ) as response:
        return response.read().decode("utf-8", errors="replace")


def last_event(cli, name, namespace, *, request_timeout=10):
    """Parse the final JSON event from worker logs, if any."""
    try:
        output = read_worker_logs(cli, name, namespace, tail_lines=1, request_timeout=request_timeout)
    except ApiException as exc:
        if exc.status == 404:
            return None
        raise
    if not output:
        return None
    try:
        event = json.loads(output.strip().splitlines()[-1])
    except (ValueError, IndexError) as exc:
        raise RuntimeError(f"GPU worker emitted invalid JSON: {output!r}") from exc
    if not isinstance(event, dict) or "phase" not in event:
        raise RuntimeError(f"GPU worker emitted malformed event: {output!r}")
    return event


def record_event(worker, observations, event):
    """Accumulate a worker event into scenario telemetry and observations."""
    phase = event["phase"]
    if phase not in ("ready", "started", "holding", "complete", "error"):
        return
    worker.phase = phase
    if type(event.get("restoration_safe")) is bool:
        worker.restoration_safe = event["restoration_safe"]
    for device_uuid, outcome in (event.get("device_restorations") or {}).items():
        worker.device_restorations[device_uuid] = GpuRestoration.from_dict(outcome)
    errors = event.get("observation_errors")
    if isinstance(errors, dict):
        for label, messages in errors.items():
            if label not in OBSERVATION_PHASES or not isinstance(messages, list):
                continue
            existing = worker.observation_errors.setdefault(label, [])
            for message in messages:
                if isinstance(message, str) and message not in existing:
                    existing.append(message)
    snapshots = event.get("observations")
    if isinstance(snapshots, dict):
        for label in OBSERVATION_PHASES:
            snapshot = snapshots.get(label)
            if isinstance(snapshot, dict):
                try:
                    observations[worker.node_name, label] = GpuObservation.from_dict({
                        "node_name": worker.node_name,
                        "phase": label,
                        "snapshot": snapshot,
                    })
                except (AttributeError, KeyError, TypeError, ValueError):
                    logging.warning("Ignoring invalid GPU %s snapshot on %s", label, worker.node_name)
    records = event.get("gpus", [])
    if not isinstance(records, list):
        return
    for record in records:
        device_uuid = record.get("uuid") if isinstance(record, dict) else None
        if not isinstance(device_uuid, str) or not device_uuid:
            continue
        stats = worker.device_execution_stats.setdefault(device_uuid, {})
        for key in INJECTOR_METRICS:
            value = record.get(key)
            if type(value) in (int, bool) or (type(value) is float and math.isfinite(value)):
                stats[key] = value


def collect_worker_evidence(cli, name, namespace, worker, observations):
    """Best-effort capture of the worker's final event for failure telemetry."""
    try:
        event = last_event(cli, name, namespace)
        if event:
            record_event(worker, observations, event)
    except Exception as exc:
        logging.warning("Unable to collect GPU worker evidence for %s/%s: %s", namespace, name, exc)
