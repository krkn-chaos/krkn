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

"""Read-only physical GPU availability sampling and run-scoped identity tracking."""

import time
from dataclasses import dataclass, field

from kubernetes.client.exceptions import ApiException
from krkn_lib.gpu import is_gpu_resource
from krkn_lib.gpu.metadata import normalize_count
from krkn_lib.gpu.parsers import parse_device_list
from krkn_lib.gpu.reader import GpuAccessError
from urllib3.exceptions import HTTPError


@dataclass(frozen=True)
class GpuObservation:
    """A sampled driver availability verdict for a GPU or unresolved node."""

    node: str | None = None
    uuid: str | None = None
    reason: str | None = None

    @property
    def identity(self) -> str:
        """Keep the key stable when an explicitly requested GPU is located."""
        return self.uuid or self.node or ""


@dataclass
class GpuProbe:
    """Pin discovered nodes and physical GPUs instead of accepting replacements."""

    name: str
    node_selector: str
    gpu_ids: set[str] | None
    _nodes: set[str] = field(default_factory=set, init=False)
    _devices: dict[str, str] = field(default_factory=dict, init=False)

    def _unresolved(self, reason: str) -> list[GpuObservation]:
        if self.gpu_ids is None:
            return [GpuObservation(reason=reason)]
        return [GpuObservation(uuid=uuid, reason=reason) for uuid in sorted(self.gpu_ids)]

    def sample(self, api, reader, timeout: float) -> list[GpuObservation]:
        """Sample each target within one shared request budget."""
        deadline = time.monotonic() + timeout
        visible = {}
        try:
            states = _gpu_node_states(api, self.node_selector, self._nodes, deadline)
            if not self._nodes:
                if not states:
                    return self._unresolved("no GPU nodes match the selector")
                self._nodes.update(states)
        except (ApiException, HTTPError, OSError) as exc:
            reason = _query_error("Kubernetes GPU readiness query", exc)
            if not self._nodes:
                return self._unresolved(reason)
            unavailable = dict.fromkeys(self._nodes, reason)
        else:
            query_nodes = sorted(node for node in self._nodes if node in states and states[node] is None)
            unavailable = {
                node: states.get(node, "node no longer matches the selector or was removed")
                for node in sorted(self._nodes - set(query_nodes))
            }
            for index, node in enumerate(query_nodes):
                # Reserve time for the remaining nodes when a probe is slow.
                budget = (deadline - time.monotonic()) / (len(query_nodes) - index)
                if budget <= 0:
                    unavailable[node] = "GPU probe deadline exceeded"
                    continue
                try:
                    result = reader.query_node(node, ("nvidia-smi", "-L"), budget)
                except (ApiException, GpuAccessError, HTTPError, OSError) as exc:
                    unavailable[node] = _query_error("NVIDIA driver query", exc)
                    continue
                if result.timed_out:
                    unavailable[node] = "NVIDIA driver query timed out"
                elif not result.succeeded:
                    unavailable[node] = f"NVIDIA driver query failed: nvidia-smi -L exit status {result.exit_code}"
                else:
                    physical, _ = parse_device_list(result.stdout)
                    visible[node] = {gpu.uuid for gpu in physical if gpu.uuid}
                    if not visible[node]:
                        unavailable[node] = "nvidia-smi -L reported no identifiable physical GPUs"

        known_nodes = set(self._devices.values())
        for node, uuids in visible.items():
            if self.gpu_ids is not None:
                uuids = uuids & self.gpu_ids
            elif node in known_nodes:
                continue
            for uuid in uuids:
                self._devices.setdefault(uuid, node)

        if self.gpu_ids is None:
            observations = [
                GpuObservation(
                    node=node, reason=unavailable.get(node, "GPU UUIDs are not unique across nodes"),
                )
                for node in sorted(self._nodes - set(self._devices.values()))
            ]
            ids = self._devices.keys()
        else:
            observations = []
            ids = self.gpu_ids
        for uuid in sorted(ids):
            node = self._devices.get(uuid)
            if node is None:
                reason = "requested GPU UUID not found on the selected nodes"
                if unavailable:
                    reason += "; " + "; ".join(f"{name}: {failure}" for name, failure in unavailable.items())
            elif uuid in visible.get(node, ()):
                reason = None
            else:
                reason = unavailable.get(node, "GPU UUID missing from the NVIDIA driver response")
            observations.append(GpuObservation(node, uuid, reason))
        return observations


def _gpu_node_states(api, selector, known_nodes, deadline):
    """Read readiness and resource advertisement from the same node snapshot."""
    states = {}
    options = {}
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        page = api.list_node(label_selector=selector, limit=500, _request_timeout=remaining, **options)
        for node in page.items or ():
            name = node.metadata.name
            if known_nodes and name not in known_nodes:
                continue
            labels = node.metadata.labels or {}
            allocatable = node.status.allocatable or {}
            capacity = node.status.capacity or {}
            resources = [resource for resource in allocatable.keys() | capacity.keys() if is_gpu_resource(resource)]
            if not known_nodes and not resources and labels.get("nvidia.com/gpu.present") != "true":
                continue
            ready = next((c.status for c in node.status.conditions or () if c.type == "Ready"), "missing")
            if ready != "True":
                states[name] = f"node is not Ready (Ready={ready})"
            elif not any(
                (count := normalize_count(allocatable.get(resource, capacity.get(resource)))) is not None and count > 0
                for resource in resources
            ):
                states[name] = "Kubernetes does not advertise an allocatable NVIDIA GPU"
            else:
                states[name] = None
        token = getattr(getattr(page, "metadata", None), "_continue", None)
        if not token:
            return states
        options["_continue"] = token


def _query_error(operation: str, error: Exception) -> str:
    if isinstance(error, ApiException):
        return f"{operation} failed (API status {error.status})"
    if isinstance(error, GpuAccessError):
        return f"{operation} failed: {error}"
    return f"{operation} failed ({type(error).__name__})"
