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

"""GPU node and target-pod selection helpers."""

import random
from functools import partial
from types import SimpleNamespace

from krkn_lib.gpu import list_gpu_nodes, list_gpu_pod_candidates

from krkn.scenario_plugins.gpu.runtime.parameters import gpu_resource_name
from krkn.utils.functions import list_with_metadata_timeout


def select_nodes(lib_k8s, selector: str, config: dict) -> list[str]:
    """Select ready nodes advertising an allocatable NVIDIA GPU resource."""
    api = SimpleNamespace(
        list_node=partial(list_with_metadata_timeout, lib_k8s.cli.list_node)
    )
    available = list_gpu_nodes(
        api, selector, resource_name=gpu_resource_name(config.get("gpu-resource-name")), ready_only=True,
    )
    if not available:
        raise ValueError("no available GPU nodes match node-selector")
    return available


def select_pods(lib_k8s, namespace: str, selector: str, config: dict) -> dict:
    """Select running GPU pod targets and group their identities by node."""
    api = SimpleNamespace(
        list_namespaced_pod=partial(list_with_metadata_timeout, lib_k8s.cli.list_namespaced_pod)
    )
    pods = list_gpu_pod_candidates(
        api, namespace, selector, resource_name=gpu_resource_name(config.get("gpu-resource-name")),
    )
    grouped: dict[str, list[dict]] = {}
    seen = set()
    for pod in pods:
        identity = (pod.namespace, pod.name)
        if identity in seen:
            continue
        seen.add(identity)
        if pod.phase != "Running" or not pod.node_name:
            raise ValueError(f"matching pod {pod.namespace}/{pod.name} is not Running on a node")
        if not pod.requests_gpu:
            raise ValueError(f"matching pod {pod.namespace}/{pod.name} has no NVIDIA GPU resource")
        grouped.setdefault(pod.node_name, []).append({
            "namespace": pod.namespace, "name": pod.name, "uid": pod.uid,
        })
    return grouped


def sample_nodes(nodes: list[str], count: int) -> list[str]:
    """Select the requested number of nodes or fail if too few are eligible."""
    if len(nodes) < count:
        raise ValueError(f"requested {count} GPU nodes but only {len(nodes)} are available")
    if len(nodes) > count:
        return random.sample(nodes, count)
    return nodes


def require_dedicated_gpus(cli, node: str, fault: str) -> None:
    """Reject shared or virtual GPU configurations for policy-limit faults."""
    metadata = cli.read_node(node, _request_timeout=10).metadata
    labels = metadata.labels or {}
    if (labels.get("nvidia.com/gpu.sharing-strategy", "none") != "none"
            or labels.get("nvidia.com/gpu.replicas", "1") != "1"
            or labels.get("nvidia.com/vgpu.present") == "true"):
        raise ValueError(f"{fault} requires dedicated physical GPUs on {node}")
