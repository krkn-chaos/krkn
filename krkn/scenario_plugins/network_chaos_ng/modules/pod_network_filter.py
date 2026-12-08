# Copyright 2025 The Krkn Authors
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
import time
from collections import Counter
from typing import Optional, Tuple

from krkn_lib.telemetry.ocp import KrknTelemetryOpenshift
from krkn_lib.utils import get_random_string

from krkn.scenario_plugins.network_chaos_ng.models import (
    NetworkChaosScenarioType,
    BaseNetworkChaosConfig,
    NetworkFilterConfig,
)
from krkn.scenario_plugins.network_chaos_ng.modules.abstract_network_chaos_module import (
    AbstractNetworkChaosModule,
)
from krkn.scenario_plugins.network_chaos_ng.modules.utils import (
    log_info,
    log_error,
    deploy_network_chaos_ng_pod,
    get_pod_default_interface,
    setup_network_chaos_ng_scenario,
)
from krkn.scenario_plugins.network_chaos_ng.modules.utils_network_filter import (
    apply_network_rules,
    delete_network_rules_namespaced,
    generate_namespaced_rules,
    netns_id_cmd,
    nsenter_net_spec,
    parse_netns_id,
)

RC_MARKER = "__KRKN_RC="


class PodNetworkFilterModule(AbstractNetworkChaosModule):
    config: NetworkFilterConfig

    def run(self, target: str, error_queue: queue.Queue = None):
        parallel = False
        if error_queue:
            parallel = True
        try:
            pod_name = f"pod-filter-{get_random_string(5)}"
            container_name = f"fedora-container-{get_random_string(5)}"
            pod_info = self.kubecli.get_lib_kubernetes().get_pod_info(
                target, self.config.namespace
            )

            log_info(
                f"creating workload to filter pod {self.config.target} network"
                f"ports {','.join([str(port) for port in self.config.ports])}, "
                f"ingress:{str(self.config.ingress)}, "
                f"egress:{str(self.config.egress)}",
                parallel,
                pod_name,
            )

            if not pod_info:
                raise Exception(
                    f"impossible to retrieve infos for pod {self.config.target} namespace {self.config.namespace}"
                )

            try:
                self._run_filter(
                    target, pod_info, pod_name, container_name, parallel
                )
            finally:
                # the privileged helper pod never outlives the run, whatever
                # the outcome (early failure, partial apply, failed cleanup,
                # no interface found, ...)
                self._delete_helper_quietly(pod_name, parallel)

        except Exception as e:
            if error_queue is None:
                raise e
            else:
                error_queue.put(str(e))

    def _run_filter(
        self,
        target: str,
        pod_info,
        pod_name: str,
        container_name: str,
        parallel: bool,
    ):
        container_ids, interfaces = setup_network_chaos_ng_scenario(
            self.config,
            pod_info.nodeName,
            pod_name,
            container_name,
            self.kubecli.get_lib_kubernetes(),
            target,
            parallel,
            False,
        )

        if len(self.config.interfaces) == 0:
            if len(interfaces) == 0:
                log_error(
                    "no network interface found in pod, impossible to execute the network filter scenario",
                    parallel,
                    pod_name,
                )
                return
            log_info(
                f"detected network interfaces: {','.join(interfaces)}",
                parallel,
                pod_name,
            )
        else:
            interfaces = self.config.interfaces

        container_ids = self.kubecli.get_lib_kubernetes().get_container_ids(
            target, self.config.namespace
        )

        if len(container_ids) == 0:
            raise Exception(
                f"impossible to resolve container id for pod {target} namespace {self.config.namespace}"
            )

        log_info(f"targeting container {container_ids[0]}", parallel, pod_name)

        pids = self._resolve_target_pids(
            target, container_ids[0], pod_name, container_name, parallel,
            pod_ip=pod_info.podIP,
        )
        if pids is None:
            raise Exception(
                f"target pod {target} namespace {self.config.namespace} "
                f"does not exist anymore"
            )

        # identity of what is being filtered: the network namespace(s) and
        # the pod instance. Cleanup acts only on these, never on a pod that
        # was recreated with the same name during the chaos window.
        apply_ids = self._netns_ids(pids, pod_name, container_name)
        if not all(apply_ids):
            raise Exception(
                f"impossible to read the network namespace identity of pod "
                f"{target} namespace {self.config.namespace}, refusing to "
                f"apply rules that could not be safely removed"
            )
        apply_netns_ids = set(apply_ids)
        pod_identity = (pod_info.creation_timestamp, pod_info.nodeName)

        # DROP rules already present in the namespace: not ours to flag
        baseline_rules = self._list_drop_rules(pids[0], pod_name, container_name)

        # from the first rule insertion on, cleanup ALWAYS runs: a rule
        # that failed halfway through the list must not leave the earlier
        # ones behind
        run_error: Optional[BaseException] = None
        try:
            input_rules, output_rules = generate_namespaced_rules(
                interfaces, self.config, pids
            )

            apply_network_rules(
                self.kubecli.get_lib_kubernetes(),
                input_rules,
                output_rules,
                pod_name,
                self.config.namespace,
                parallel,
                target,
            )

            log_info(
                f"waiting {self.config.test_duration} seconds before removing the iptables rules",
                parallel,
                pod_name,
            )

            time.sleep(self.config.test_duration)
        except BaseException as e:
            run_error = e

        log_info("removing iptables rules", parallel, pod_name)
        try:
            self._cleanup_and_verify(
                target,
                container_ids[0],
                pids,
                apply_netns_ids,
                pod_identity,
                baseline_rules,
                interfaces,
                pod_name,
                container_name,
                pod_info.podIP,
                parallel,
            )
        except Exception as cleanup_error:
            if run_error is not None:
                raise Exception(
                    f"{run_error}; additionally the cleanup failed: {cleanup_error}"
                ) from run_error
            raise
        if run_error is not None:
            raise run_error

    def _cleanup_and_verify(
        self,
        target: str,
        apply_container_id: str,
        pids: list[str],
        apply_netns_ids: set[str],
        pod_identity: tuple,
        baseline_rules: list[str],
        interfaces: list[str],
        pod_name: str,
        container_name: str,
        pod_ip: str,
        parallel: bool,
    ):
        kubecli = self.kubecli.get_lib_kubernetes()

        # a pod recreated with the same name (e.g. StatefulSet) is another
        # network namespace that krkn never touched: the original is gone
        current_info = kubecli.get_pod_info(target, self.config.namespace)
        if current_info is None or (
            current_info.creation_timestamp,
            current_info.nodeName,
        ) != pod_identity:
            self._log_target_gone(target, pod_name, parallel)
            return

        # the target container may have restarted during the chaos window
        # with a new container id; re-resolve it (and the PIDs) so cleanup
        # reaches the surviving network namespace instead of dead PIDs
        cleanup_container_id = apply_container_id
        try:
            current_ids = kubecli.get_container_ids(target, self.config.namespace)
            if current_ids:
                cleanup_container_id = current_ids[0]
        except Exception as e:
            log_error(
                f"failed to re-read container ids of {target}, "
                f"using apply-time id {apply_container_id}: {e}",
                parallel,
                pod_name,
            )

        cleanup_pids = self._resolve_target_pids(
            target, cleanup_container_id, pod_name, container_name, parallel,
            pod_ip=pod_ip,
        )
        if cleanup_pids is None:
            self._log_target_gone(target, pod_name, parallel)
            return

        # keep only handles that still point at the namespace we filtered
        cleanup_ids = self._netns_ids(cleanup_pids, pod_name, container_name)
        cleanup_pids = [
            h
            for h, ns_id in zip(cleanup_pids, cleanup_ids)
            if ns_id in apply_netns_ids
        ]
        if not cleanup_pids:
            self._log_target_gone(target, pod_name, parallel)
            return

        if cleanup_pids != pids:
            log_info(
                f"target container restarted during the chaos window, "
                f"resolved fresh pids {cleanup_pids} for cleanup "
                f"(apply-time pids {pids} are stale)",
                parallel,
                pod_name,
            )
        delete_network_rules_namespaced(
            kubecli,
            interfaces,
            self.config,
            pod_name,
            self.config.namespace,
            cleanup_pids,
        )
        # verify the rules are actually gone before reporting success
        self._verify_rules_removed(
            target, cleanup_pids, pod_name, container_name, parallel,
            baseline_rules,
        )

    def _log_target_gone(self, target: str, pod_name: str, parallel: bool):
        # the filtered network namespace was destroyed with its pod, so the
        # applied rules are gone too
        log_info(
            f"the filtered instance of pod {target} no longer exists, "
            f"its network namespace (and the applied rules) is gone",
            parallel,
            pod_name,
        )

    def _netns_ids(
        self, handles: list[str], pod_name: str, container_name: str
    ) -> list[str]:
        """
        Returns the network namespace identity (`net:[inode]`) behind every
        handle (PID or `netnspath:` marker), in order. An unreadable
        identity is an empty string.
        """
        kubecli = self.kubecli.get_lib_kubernetes()
        ids = []
        for handle in handles:
            out = kubecli.exec_cmd_in_pod(
                [netns_id_cmd(handle)],
                pod_name,
                self.config.namespace,
                container_name,
            )
            ids.append(parse_netns_id(out))
        return ids

    def _delete_helper_quietly(self, pod_name: str, parallel: bool):
        try:
            kubecli = self.kubecli.get_lib_kubernetes()
            # the deployment itself may be what failed: nothing to delete
            if not kubecli.check_if_pod_exists(pod_name, self.config.namespace):
                return
            kubecli.delete_pod(pod_name, self.config.namespace)
        except Exception as e:
            log_error(
                f"failed to delete helper pod {pod_name}: {e}", parallel, pod_name
            )

    def _resolve_target_pids(
        self,
        target: str,
        container_id: str,
        pod_name: str,
        container_name: str,
        parallel: bool,
        pod_ip: str = None,
    ) -> Optional[list[str]]:
        """
        Resolves one handle per distinct network namespace of the target
        pod, never the node host namespace (supervisor processes like
        conmon match the container-id cgroup grep but live in the host
        netns). A handle is a PID or, when the container has no live
        process (e.g. CrashLoopBackOff back-off) but the pod and its
        namespace still exist, a `netnspath:<file>` marker.

        :return: the handles, or None when the target pod does not exist
            anymore (its namespace and rules are gone with it).
        :raises Exception: the pod exists but no namespace outside the
            host one could be resolved.
        """
        kubecli = self.kubecli.get_lib_kubernetes()
        if not kubecli.check_if_pod_exists(target, self.config.namespace):
            return None

        try:
            pids = kubecli.get_pod_pids(
                base_pod_name=pod_name,
                base_pod_namespace=self.config.namespace,
                base_pod_container_name=container_name,
                pod_name=target,
                pod_namespace=self.config.namespace,
                pod_container_id=container_id,
            )
        except Exception:
            # the target may have been deleted after the check above
            # (krkn-lib re-checks and raises); only that case is benign
            if not kubecli.check_if_pod_exists(target, self.config.namespace):
                return None
            raise

        handles = (
            self._filter_host_netns_pids(pids, pod_name, container_name)
            if pids
            else []
        )
        if not handles:
            # no live process outside the host netns: the pod network
            # namespace may still exist (and so may the applied rules).
            # Enter it by file path, matching the pod IP.
            handles = self._resolve_netns_path(pod_name, container_name, pod_ip)
        if not handles:
            raise Exception(
                f"impossible to resolve the network namespace of pod {target} "
                f"namespace {self.config.namespace} outside the host namespace"
            )
        return handles

    def _filter_host_netns_pids(
        self, pids: list[str], pod_name: str, container_name: str
    ) -> list[str]:
        """
        Drops PIDs living in the host netns (or already dead) and keeps
        one PID per distinct network namespace, so rules are inserted and
        removed exactly once per namespace.
        """
        # defensive: krkn-lib < 7.0.5 does not filter host-netns PIDs
        filter_cmd = (
            'host=$(readlink /proc/1/ns/net 2>/dev/null); '
            '[ -n "$host" ] || exit 0; '
            'for p in {}; do '
            'n=$(readlink /proc/$p/ns/net 2>/dev/null); '
            '[ -n "$n" ] && [ "$n" != "$host" ] && echo "$n $p"; done'
        ).format(" ".join(pids))
        out = self.kubecli.get_lib_kubernetes().exec_cmd_in_pod(
            [filter_cmd], pod_name, self.config.namespace, container_name
        )
        seen: dict[str, str] = {}
        for line in (out or "").splitlines():
            parts = line.split()
            if len(parts) == 2:
                seen.setdefault(parts[0], parts[1])
        return list(seen.values())

    def _resolve_netns_path(
        self, pod_name: str, container_name: str, pod_ip: str
    ) -> list[str]:
        """
        Resolves the target pod's network namespace file path by
        matching the pod IP (IPv4 or IPv6) against the node's
        /var/run/netns entries.

        :return: a single-element list with the `netnspath:<file>`
            marker consumed by nsenter_net_spec, or an empty list.
        """
        if not pod_ip:
            return []
        # the host netns can itself be bind-mounted under /var/run/netns
        # (observed on OpenShift): a hostNetwork pod's IP is the node IP and
        # would match it, so it is excluded by inode, never matched by IP
        cmd = (
            'host=$(stat -L -c %i /proc/1/ns/net 2>/dev/null); '
            '[ -n "$host" ] || exit 0; '
            'for n in /proc/1/root/var/run/netns/*; do '
            'i=$(stat -L -c %i "$n" 2>/dev/null); '
            '[ -n "$i" ] && [ "$i" != "$host" ] || continue; '
            f'nsenter --net=$n ip addr 2>/dev/null | grep -qF " {pod_ip}/" '
            '&& echo netnspath:$n && break; done'
        )
        result = self.kubecli.get_lib_kubernetes().exec_cmd_in_pod(
            [cmd], pod_name, self.config.namespace, container_name
        )
        return [
            l for l in (result or "").splitlines() if l.startswith("netnspath:")
        ]

    def _list_drop_rules(
        self,
        handle: str,
        pod_name: str,
        container_name: str,
    ) -> list[str]:
        """
        Lists the INPUT/OUTPUT DROP rules in the namespace behind
        `handle`. Raises if the inspection itself failed, so an
        inaccessible namespace is never mistaken for a clean one.
        """
        cmd = (
            f"out=$(nsenter {nsenter_net_spec(handle)} -- iptables-save 2>&1); "
            f"rc=$?; echo {RC_MARKER}$rc; "
            "if [ $rc -eq 0 ]; then "
            "echo \"$out\" | grep -E '^-A (INPUT|OUTPUT).*DROP'; "
            "else echo \"$out\"; fi; true"
        )
        result = self.kubecli.get_lib_kubernetes().exec_cmd_in_pod(
            [cmd], pod_name, self.config.namespace, container_name
        )
        lines = (result or "").splitlines()
        if not lines or lines[0].strip() != f"{RC_MARKER}0":
            raise Exception(
                f"impossible to inspect iptables rules via "
                f"'nsenter {nsenter_net_spec(handle)}': "
                f"{chr(10).join(lines[1:]) if lines else 'no output'}"
            )
        return [l for l in lines[1:] if l.strip()]

    def _verify_rules_removed(
        self,
        target: str,
        cleanup_pids: list[str],
        pod_name: str,
        container_name: str,
        parallel: bool,
        baseline_rules: list[str] = None,
    ):
        """
        Verifies that no DROP rule added by this run is left behind in the
        target network namespace after cleanup (rules already present in
        `baseline_rules` before the run are ignored), and fails loudly with
        the surviving rules dumped for manual removal.
        """
        if not cleanup_pids:
            return
        remaining = Counter(
            self._list_drop_rules(cleanup_pids[0], pod_name, container_name)
        )
        remaining.subtract(Counter(baseline_rules or []))
        surviving = list(remaining.elements())
        if surviving:
            raise Exception(
                f"iptables DROP rules survived cleanup in the network "
                f"namespace of pod {target} namespace {self.config.namespace}. "
                f"Surviving rules:\n{chr(10).join(surviving)}\n"
                f"Manual removal may be required (e.g. nsenter "
                f"{nsenter_net_spec(cleanup_pids[0])} -- iptables -D ...)."
            )
        log_info(
            f"verified no DROP rules left in the network namespace of pod {target}",
            parallel,
            pod_name,
        )



    def __init__(self, config: NetworkFilterConfig, kubecli: KrknTelemetryOpenshift):
        super().__init__(config, kubecli)
        self.config = config

    def get_config(self) -> Tuple[NetworkChaosScenarioType, BaseNetworkChaosConfig]:
        return NetworkChaosScenarioType.Pod, self.config

    def get_targets(self) -> list[str]:
        return self.get_pod_targets(self.config)
