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

"""GPU worker configuration validation and Pod manifest construction."""

import json
import math
import os

import yaml

from krkn.scenario_plugins.gpu.runtime.common import DEFAULT_RECOVERY_TIMEOUT, DEFAULT_SETUP_TIMEOUT
from krkn.scenario_plugins.gpu.runtime.parameters import (
    DEFAULT_MEMORY_RESERVE,
    LIMIT_FAULTS,
    clock_mhz_values,
    compute_duty_cycle_values,
    csv_values,
    gpu_resource_name,
    memory_bytes,
    memory_reserve_bytes,
    parse_gpu_ids,
    positive_float,
    power_limit_w_values,
)


_ENV_KEYS = {
    "node-selector": "NODE_SELECTOR", "number-of-nodes": "NUMBER_OF_NODES",
    "pod-label-selector": "POD_LABEL_SELECTOR", "target-namespace": "TARGET_NAMESPACE",
    "namespace": "NAMESPACE", "gpu-ids": "GPU_IDS", "gpu-vram": "GPU_VRAM",
    "gpu-compute-duty-cycle": "GPU_COMPUTE_DUTY_CYCLE",
    "gpu-clock-mhz": "GPU_CLOCK_MHZ",
    "gpu-power-limit-w": "GPU_POWER_LIMIT_W",
    "duration": "GPU_DURATION", "fault-type": "GPU_FAULT_TYPE", "image": "GPU_IMAGE",
    "setup-timeout": "GPU_SETUP_TIMEOUT", "recovery-timeout": "GPU_RECOVERY_TIMEOUT",
    "memory-reserve": "GPU_MEMORY_RESERVE", "runtime-class-name": "GPU_RUNTIME_CLASS_NAME",
    "driver-root": "GPU_DRIVER_ROOT", "service-account": "GPU_SERVICE_ACCOUNT",
    "image-pull-secrets": "GPU_IMAGE_PULL_SECRETS", "tolerations": "GPU_TOLERATIONS",
    "gpu-resource-name": "GPU_RESOURCE_NAME",
}


def load_config(raw: dict) -> dict:
    """Return scenario settings with the supported environment overrides applied."""
    if not isinstance(raw, dict):
        raise ValueError("GPU scenario configuration must be a mapping")
    result = dict(raw)
    for key, env_name in _ENV_KEYS.items():
        if env_name in os.environ:
            result[key] = os.environ[env_name]
    return result


def positive_int(value, name: str) -> int:
    """Parse a strictly positive integer setting."""
    if type(value) is not int and not isinstance(value, str):
        raise ValueError(f"{name} must be a positive integer")
    try:
        parsed = int(value)
    except ValueError as exc:
        raise ValueError(f"{name} must be a positive integer") from exc
    if parsed <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return parsed


def validate_worker_options(config: dict, fault: str) -> dict:
    """Validate remaining worker options and return normalized fault settings."""
    duration = positive_float(config.get("duration"), "duration")
    setup_timeout = positive_float(config.get("setup-timeout", DEFAULT_SETUP_TIMEOUT), "setup-timeout")
    recovery_timeout = positive_float(config.get("recovery-timeout", DEFAULT_RECOVERY_TIMEOUT), "recovery-timeout")
    node_count = config.get("number-of-nodes")
    node_count = 1 if node_count is None else positive_int(node_count, "number-of-nodes")

    node_selector = config.get("node-selector")
    pod_selector = config.get("pod-label-selector")
    if bool(node_selector) == bool(pod_selector):
        raise ValueError("specify exactly one of node-selector or pod-label-selector")

    ids = parse_gpu_ids(str(config.get("gpu-ids", "all")))
    gpu_ids = "all" if ids is None else ",".join(ids)
    fault_env = {}
    if fault == "vram-pressure":
        key, env_name = "gpu-vram", "GPU_VRAM"
        values = csv_values(str(config.get("gpu-vram") or ""))
        for value in values:
            memory_bytes(value, 1 << 63)
        reserve = str(config.get("memory-reserve", DEFAULT_MEMORY_RESERVE))
        memory_reserve_bytes(reserve, "memory-reserve")
        fault_env["GPU_MEMORY_RESERVE"] = reserve
    elif fault == "compute-pressure":
        key, env_name = "gpu-compute-duty-cycle", "GPU_COMPUTE_DUTY_CYCLE"
        values = compute_duty_cycle_values(config.get(key))
    else:
        key, env_name, parse = (
            ("gpu-power-limit-w", "GPU_POWER_LIMIT_W", power_limit_w_values)
            if fault == "power-limit" else ("gpu-clock-mhz", "GPU_CLOCK_MHZ", clock_mhz_values)
        )
        values = parse(config.get(key))
    if ids is not None and len(values) not in (1, len(ids)):
        raise ValueError(f"{key} must be a scalar or contain one value per GPU ID")
    fault_env[env_name] = ",".join(map(str, values))

    return {
        "duration": duration,
        "setup_timeout": setup_timeout,
        "recovery_timeout": recovery_timeout,
        "node_count": node_count,
        "node_selector": node_selector,
        "pod_selector": pod_selector,
        "gpu_ids": gpu_ids,
        "fault_env": fault_env,
    }


def build_worker_pod(
    name, node, image, fault, options, config, target_pods, *, runtime_class,
) -> dict:
    """Build the Kubernetes Pod manifest for one GPU worker."""
    duration = options["duration"]
    setup_timeout = options["setup_timeout"]
    recovery_timeout = options["recovery_timeout"]
    env = [
        {"name": "GPU_FAULT_TYPE", "value": fault},
        {"name": "GPU_IDS", "value": options["gpu_ids"]},
        {"name": "GPU_DURATION", "value": str(duration)},
        {"name": "GPU_SETUP_TIMEOUT", "value": str(setup_timeout)},
        {"name": "GPU_RECOVERY_TIMEOUT", "value": str(recovery_timeout)},
        {"name": "GPU_TARGET_PODS", "value": json.dumps(target_pods)},
        {"name": "GPU_RESOURCE_NAME", "value": gpu_resource_name(config.get("gpu-resource-name"))},
        {"name": "NVIDIA_VISIBLE_DEVICES", "value": "all"},
        {"name": "NVIDIA_DRIVER_CAPABILITIES", "value": "compute,utility"},
    ]
    env.extend({"name": key, "value": value} for key, value in options["fault_env"].items())
    volumes = [
        {"name": "dev", "hostPath": {"path": "/dev", "type": "Directory"}},
        {"name": "worker-tmp", "emptyDir": {}},
    ]
    mounts = [
        {"name": "dev", "mountPath": "/dev"},
        {"name": "worker-tmp", "mountPath": "/tmp"},
    ]
    if target_pods or fault in LIMIT_FAULTS:
        volumes.append({"name": "pod-resources", "hostPath": {
            "path": "/var/lib/kubelet/pod-resources", "type": "Directory",
        }})
        mounts.append({"name": "pod-resources", "mountPath": "/var/lib/kubelet/pod-resources", "readOnly": True})
    driver_root = config.get("driver-root")
    if driver_root:
        volumes.append({"name": "host-driver", "hostPath": {"path": str(driver_root), "type": "Directory"}})
        mounts.append({"name": "host-driver", "mountPath": "/host-driver", "readOnly": True})
        env.extend([
            {"name": "PATH", "value": "/opt/venv/bin:/usr/local/bin:/usr/local/nvidia/bin:/usr/local/cuda/bin:/usr/bin:/bin:/host-driver/usr/bin"},
            {"name": "LD_LIBRARY_PATH", "value": "/host-driver/usr/lib64:/host-driver/usr/lib/x86_64-linux-gnu:/host-driver/usr/lib/aarch64-linux-gnu:/host-driver/lib64:/host-driver/lib/x86_64-linux-gnu:/host-driver/lib/aarch64-linux-gnu:/usr/local/nvidia/lib:/usr/local/nvidia/lib64"},
        ])
    spec = {
        "restartPolicy": "Never",
        "terminationGracePeriodSeconds": 10,
        "activeDeadlineSeconds": math.ceil(setup_timeout + duration + recovery_timeout + 60),
        "automountServiceAccountToken": False,
        "nodeName": node,
        "containers": [{
            "name": "gpu-worker", "image": image, "imagePullPolicy": "Always",
            "env": env, "securityContext": {"privileged": True},
            "resources": {"requests": {"cpu": "100m", "memory": "128Mi"}},
            "volumeMounts": mounts,
        }],
        "volumes": volumes,
    }
    if fault in LIMIT_FAULTS:
        spec["containers"][0]["securityContext"]["runAsUser"] = 0
        spec["terminationGracePeriodSeconds"] = math.ceil(recovery_timeout + 5)
    if runtime_class:
        spec["runtimeClassName"] = runtime_class
    if config.get("service-account"):
        spec["serviceAccountName"] = str(config["service-account"])
    if config.get("image-pull-secrets"):
        secrets = config["image-pull-secrets"]
        secrets = csv_values(secrets) if isinstance(secrets, str) else secrets
        if not isinstance(secrets, list) or any(not isinstance(item, str) or not item for item in secrets):
            raise ValueError("image-pull-secrets must be a list of names or comma-separated names")
        spec["imagePullSecrets"] = [{"name": item} for item in secrets]
    if config.get("tolerations"):
        tolerations = config["tolerations"]
        if isinstance(tolerations, str):
            tolerations = yaml.safe_load(tolerations)
        if not isinstance(tolerations, list):
            raise ValueError("tolerations must be a YAML list")
        spec["tolerations"] = tolerations
    return {"apiVersion": "v1", "kind": "Pod", "metadata": {"name": name}, "spec": spec}
