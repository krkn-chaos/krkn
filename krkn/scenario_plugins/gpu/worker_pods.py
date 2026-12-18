# Copyright 2026 The Krkn Authors
# SPDX-License-Identifier: Apache-2.0

"""Kubernetes transport and Pod lifecycle operations for GPU workers."""

import concurrent.futures
import logging
import threading
import time
from functools import partial

from kubernetes.client import ApiClient, CoreV1Api, NodeV1Api
from kubernetes.client.exceptions import ApiException
from kubernetes.stream import stream as k8s_stream

from krkn.scenario_plugins.gpu import worker_events
from krkn.scenario_plugins.gpu.runtime.common import START_FILE


def request_timeout(deadline, timeout_message):
    """Convert the remaining deadline to Kubernetes REST connect and read timeouts."""
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError(timeout_message)
    timeout = min(10.0, remaining / 2)
    # Kubernetes REST accepts an integer or a (connect, read) tuple, not a float.
    return timeout, timeout


def delete_worker(cli, name, namespace):
    """Request graceful deletion and wait for the worker Pod to disappear."""
    try:
        cli.delete_namespaced_pod(name, namespace, grace_period_seconds=10, _request_timeout=10)
    except ApiException as exc:
        if exc.status == 404:
            return
        raise
    deadline = time.monotonic() + 10
    message = f"timed out deleting GPU worker {namespace}/{name}"
    while True:
        try:
            cli.read_namespaced_pod(name, namespace, _request_timeout=request_timeout(deadline, message))
        except ApiException as exc:
            if exc.status == 404:
                return
            raise
        time.sleep(min(0.25, max(0, deadline - time.monotonic())))


def has_never_started(pod):
    """Identify a run-owned, non-restarting worker still awaiting its first start."""
    return (
        pod.spec.restart_policy == "Never"
        and pod.status.phase == "Pending"
        and all(
            status.restart_count == 0
            and status.started is not True
            and status.state is not None
            and status.state.waiting is not None
            and (status.last_state is None or status.last_state.terminated is None)
            for status in pod.status.container_statuses or []
        )
    )


def resolve_runtime_class(lib_k8s, config):
    """Use the explicit RuntimeClass, NVIDIA when present, or the cluster default."""
    if config.get("runtime-class-name"):
        return str(config["runtime-class-name"])
    try:
        NodeV1Api(api_client=lib_k8s.cli.api_client).read_runtime_class(
            "nvidia", _request_timeout=10
        )
    except ApiException as exc:
        if exc.status == 404:
            logging.info("No NVIDIA RuntimeClass found; using the default runtime")
            return None
        raise RuntimeError(
            "Cannot discover NVIDIA RuntimeClass: "
            "allow get on node.k8s.io/runtimeclasses or set runtime-class-name explicitly; "
            f"{exc}"
        ) from exc
    logging.info("Using detected NVIDIA RuntimeClass: nvidia")
    return "nvidia"


def deploy_workers(lib_k8s, namespace, manifests, setup_timeout):
    """Start all worker Pods in one namespace, cancelling pending startup waits on failure."""
    errors = []
    cancelled = threading.Event()
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(manifests))) as pool:
        futures = [
            pool.submit(_start_worker, lib_k8s, body, namespace, setup_timeout, cancelled)
            for body in manifests
        ]
        for future in concurrent.futures.as_completed(futures):
            try:
                future.result()
            except Exception as exc:
                cancelled.set()
                errors.append(exc)
    if errors:
        raise RuntimeError("GPU worker deployment failed: " + "; ".join(map(str, errors)))


def _start_worker(lib_k8s, body, namespace, setup_timeout, cancelled):
    cli = lib_k8s.cli
    name = body["metadata"]["name"]
    deadline = time.monotonic() + setup_timeout
    message = f"GPU worker {namespace}/{name} startup timed out"
    # Keep krkn-lib's signature verification, without its Running-only wait.
    lib_k8s.create_obj(
        body, namespace, partial(
            cli.create_namespaced_pod, _request_timeout=request_timeout(deadline, message),
        ),
    )
    pod = None
    try:
        while True:
            if cancelled.is_set():
                raise RuntimeError("startup cancelled after another worker failed")
            pod = cli.read_namespaced_pod(
                name, namespace, _request_timeout=request_timeout(deadline, message),
            )
            phase = pod.status.phase
            terminated = any(
                getattr(getattr(status, "state", None), "terminated", None) is not None
                for status in pod.status.container_statuses or []
            )
            if phase in ("Failed", "Succeeded") or terminated:
                raise RuntimeError(f"worker exited during startup ({phase})")
            if phase == "Running":
                return
            time.sleep(min(1, max(0, deadline - time.monotonic())))
    except Exception as exc:
        try:
            logs = worker_events.read_worker_logs(cli, name, namespace, tail_lines=100)
        except Exception as log_error:
            logs = f"unavailable: {log_error}"
        status = pod.status if pod is not None else "unavailable"
        raise RuntimeError(
            f"GPU worker {namespace}/{name}: {exc}\n"
            f"Pod status: {status}\nWorker logs:\n{logs or '(empty)'}"
        ) from exc


def release_workers(cli, pods, deadline):
    """Release the start barrier in parallel against one deadline."""
    cancelled = threading.Event()
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=len(pods))
    try:
        releases = [
            pool.submit(release_worker, cli, name, namespace, deadline, cancelled)
            for name, namespace in pods
        ]
        for release in concurrent.futures.as_completed(
            releases, timeout=max(0, deadline - time.monotonic())
        ):
            release.result()
    finally:
        cancelled.set()
        pool.shutdown(wait=False, cancel_futures=True)


def release_worker(cli, name, namespace, deadline, cancelled, marker=START_FILE):
    """Deliver a start or stop marker to one worker through Kubernetes exec."""
    remaining = deadline - time.monotonic()
    if remaining <= 0 or cancelled.is_set():
        raise TimeoutError(f"GPU worker {namespace}/{name} release expired")
    # The Kubernetes SDK does not apply _request_timeout during the websocket
    # handshake. Bound the caller and disallow sending the marker after expiry.
    result = concurrent.futures.Future()

    def exchange():
        try:
            _exchange_marker(cli, name, namespace, deadline, cancelled, marker)
        except Exception as exc:
            result.set_exception(exc)
        else:
            result.set_result(None)

    threading.Thread(target=exchange, daemon=True).start()
    done, _ = concurrent.futures.wait(
        (result,), timeout=min(threading.TIMEOUT_MAX, max(0, deadline - time.monotonic())),
    )
    if not done:
        raise TimeoutError(f"GPU worker {namespace}/{name} release timed out")
    result.result()


def _exchange_marker(cli, name, namespace, deadline, cancelled, marker):
    with ApiClient(configuration=cli.api_client.configuration) as api:
        connection = k8s_stream(
            CoreV1Api(api).connect_get_namespaced_pod_exec,
            name, namespace,
            command=["sh", "-c", 'read -r start && [ "$start" = start ] && touch "$1"', "sh", marker],
            stdin=True, stdout=True, stderr=True, tty=False, _preload_content=False,
        )
        try:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or cancelled.is_set():
                raise TimeoutError(f"GPU worker {namespace}/{name} release expired")
            connection.sock.settimeout(remaining)
            connection.write_stdin("start\n")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"GPU worker {namespace}/{name} release timed out")
            connection.run_forever(timeout=remaining)
            if connection.is_open():
                raise TimeoutError(f"GPU worker {namespace}/{name} release timed out")
            exit_code = connection.returncode
            if exit_code != 0:
                stderr = connection.read_stderr().strip()
                detail = f": {stderr}" if stderr else ""
                raise RuntimeError(f"GPU worker {namespace}/{name} release exited {exit_code}{detail}")
        finally:
            connection.close(timeout=0)


def check_pod(cli, name, namespace, *, request_timeout, require_active=False):
    """Read the worker phase, rejecting failures and optionally requiring Pending or Running."""
    pod = cli.read_namespaced_pod(name, namespace, _request_timeout=request_timeout)
    phase = getattr(pod.status, "phase", None)
    if phase == "Failed":
        raise RuntimeError(f"GPU worker pod {namespace}/{name} failed")
    for status in getattr(pod.status, "container_statuses", None) or []:
        terminated = getattr(getattr(status, "state", None), "terminated", None)
        if terminated and terminated.exit_code != 0:
            raise RuntimeError(f"GPU worker pod {namespace}/{name} exited {terminated.exit_code}")
    if require_active and phase not in ("Running", "Pending"):
        raise RuntimeError(f"GPU worker pod {namespace}/{name} exited before completion ({phase})")
    return phase


def wait_success(cli, name, namespace, success_deadline):
    """Wait for a worker Pod to succeed and verify every container exit code."""
    message = f"GPU worker pod {namespace}/{name} did not terminate successfully"
    while True:
        pod = cli.read_namespaced_pod(name, namespace, _request_timeout=request_timeout(success_deadline, message))
        if pod.status.phase == "Succeeded":
            statuses = getattr(pod.status, "container_statuses", None) or []
            if not statuses or any(
                getattr(getattr(status.state, "terminated", None), "exit_code", None) != 0
                for status in statuses
            ):
                raise RuntimeError(f"GPU worker pod {namespace}/{name} did not exit successfully")
            return
        if pod.status.phase == "Failed":
            raise RuntimeError(f"GPU worker pod {namespace}/{name} failed")
        time.sleep(min(1, max(0, success_deadline - time.monotonic())))
