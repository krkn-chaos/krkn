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
import logging
import random
import re
import time
import queue
import threading
import traceback
import concurrent.futures
from asyncio import Future
from datetime import datetime
from dataclasses import dataclass

import yaml
from krkn_lib.k8s import KrknKubernetes
from krkn_lib.k8s.pod_monitor import select_and_monitor_by_namespace_pattern_and_label, \
    select_and_monitor_by_name_pattern_and_namespace_pattern
from krkn_lib.models.telemetry import ScenarioTelemetry
from krkn_lib.telemetry.ocp import KrknTelemetryOpenshift
from krkn_lib.models.pod_monitor.models import PodsSnapshot

from krkn.scenario_plugins.pod_disruption.models.models import InputParams
from krkn.scenario_plugins.abstract_scenario_plugin import AbstractScenarioPlugin

@dataclass
class Pod:
    namespace: str
    name: str
    creation_timestamp : str

class PodDisruptionScenarioPlugin(AbstractScenarioPlugin):
    def run(
        self,
        run_uuid: str,
        scenario: str,
        lib_telemetry: KrknTelemetryOpenshift,
        scenario_telemetry: ScenarioTelemetry,
    ) -> int:
        try:
            with open(scenario, "r") as f:
                cont_scenario_config = yaml.safe_load(f)
                for kill_scenario in cont_scenario_config:
                    kill_scenario_config = InputParams(kill_scenario["config"])
                    future_snapshot=self.start_monitoring(
                        kill_scenario_config,
                        lib_telemetry
                    )
                    ret = self.killing_pods(
                        kill_scenario_config, lib_telemetry.get_lib_kubernetes()
                    )
                    # returning 2 if configuration issue and exiting immediately
                    if ret > 1:
                        # Cancel the monitoring future since killing_pods already failed
                        logging.info("Cancelling pod monitoring future")
                        future_snapshot.cancel()
                        # Wait for the future to finish (monitoring will stop when stop_event is set)
                        while not future_snapshot.done():
                            logging.info("waiting for future to finish")
                            time.sleep(1)
                        logging.info("future snapshot cancelled and finished")
                        # Get the snapshot result (even if cancelled, it will have partial data)
                        snapshot = future_snapshot.result()
                        result = snapshot.get_pods_status()
                        scenario_telemetry.affected_pods = result

                        logging.error("PodDisruptionScenarioPlugin failed during setup" + str(result))
                        return 1
                    
                    snapshot = future_snapshot.result()
                    result = snapshot.get_pods_status()
                    scenario_telemetry.affected_pods = result
                    if len(result.unrecovered) > 0:
                        logging.info("PodDisruptionScenarioPlugin failed with unrecovered pods")
                        return 1

                    if ret > 0:
                        logging.info("PodDisruptionScenarioPlugin failed")
                        return 1
                    
        except (RuntimeError, Exception) as e:
            logging.error("Stack trace:\n%s", traceback.format_exc())
            logging.error("PodDisruptionScenariosPlugin exiting due to Exception %s" % e)
            return 1
        else:
            return 0

    def get_scenario_types(self) -> list[str]:
        return ["pod_disruption_scenarios"]

    def start_monitoring(self, kill_scenario: InputParams, lib_telemetry: KrknTelemetryOpenshift) -> Future:

        recovery_time = kill_scenario.krkn_pod_recovery_time
        if (
            kill_scenario.namespace_pattern
            and kill_scenario.label_selector
        ):
            namespace_pattern = kill_scenario.namespace_pattern
            label_selector = kill_scenario.label_selector
            future_snapshot = select_and_monitor_by_namespace_pattern_and_label(
                namespace_pattern=namespace_pattern,
                label_selector=label_selector,
                max_timeout=recovery_time,
                v1_client=lib_telemetry.get_lib_kubernetes().cli
            )
            logging.info(
                f"waiting up to {recovery_time} seconds for pod recovery, "
                f"pod label pattern: {label_selector} namespace pattern: {namespace_pattern}"
            )
            return future_snapshot

        elif (
            kill_scenario.namespace_pattern
            and kill_scenario.name_pattern
        ):
            namespace_pattern = kill_scenario.namespace_pattern
            name_pattern = kill_scenario.name_pattern
            future_snapshot = select_and_monitor_by_name_pattern_and_namespace_pattern(
                pod_name_pattern=name_pattern,
                namespace_pattern=namespace_pattern,
                max_timeout=recovery_time,
                v1_client=lib_telemetry.get_lib_kubernetes().cli
            )
            logging.info(
                f"waiting up to {recovery_time} seconds for pod recovery, "
                f"pod name pattern: {name_pattern} namespace pattern: {namespace_pattern}"
            )
            return future_snapshot
        else:
            raise Exception(
                f"impossible to determine monitor parameters, check {kill_scenario} configuration"
            )
    
    def _select_pods_with_field_selector(self, name_pattern, label_selector, namespace, kubecli: KrknKubernetes, field_selector: str, node_name: str = None):
        """Helper function to select pods using either label_selector or name_pattern with field_selector, optionally filtered by node"""
        # Combine field selectors if node targeting is specified
        if node_name:
            node_field_selector = f"spec.nodeName={node_name}"
            if field_selector:
                combined_field_selector = f"{field_selector},{node_field_selector}"
            else:
                combined_field_selector = node_field_selector
        else:
            combined_field_selector = field_selector
        
        if label_selector:
            return kubecli.select_pods_by_namespace_pattern_and_label(
                label_selector=label_selector, 
                namespace_pattern=namespace, 
                field_selector=combined_field_selector
            )
        else:  # name_pattern
            return kubecli.select_pods_by_name_pattern_and_namespace_pattern(
                pod_name_pattern=name_pattern, 
                namespace_pattern=namespace, 
                field_selector=combined_field_selector
            )

    def get_pods(self, name_pattern, label_selector, namespace, kubecli: KrknKubernetes, field_selector: str = None, node_label_selector: str = None, node_names: list = None): 
        if label_selector and name_pattern: 
            logging.error('Only, one of name pattern or label pattern can be specified')
            return []
        
        if not label_selector and not name_pattern:
            logging.error('Name pattern or label pattern must be specified ')
            return []
        
        # If specific node names are provided, make multiple calls with field selector
        if node_names:
            # A node listed twice would return its pods twice.
            node_names = list(dict.fromkeys(node_names))
            logging.debug(f"Targeting pods on {len(node_names)} specific nodes")
            all_pods = []
            for node_name in node_names:
                pods = self._select_pods_with_field_selector(
                    name_pattern, label_selector, namespace, kubecli, field_selector, node_name
                )
                
                if pods:
                    all_pods.extend(pods)
            
            logging.debug(f"Found {len(all_pods)} target pods across {len(node_names)} nodes")
            return all_pods
        
        #  Node label selector approach - use field selectors
        if node_label_selector:
            # Get nodes matching the label selector first
            nodes_with_label = kubecli.list_nodes(label_selector=node_label_selector)
            if not nodes_with_label:
                logging.debug(f"No nodes found with label selector: {node_label_selector}")
                return []
            
            logging.debug(f"Targeting pods on {len(nodes_with_label)} nodes with label: {node_label_selector}")
            # Use field selector for each node
            all_pods = []
            for node_name in nodes_with_label:
                pods = self._select_pods_with_field_selector(
                    name_pattern, label_selector, namespace, kubecli, field_selector, node_name
                )
                
                if pods:
                    all_pods.extend(pods)
            
            logging.debug(f"Found {len(all_pods)} target pods across {len(nodes_with_label)} nodes")
            return all_pods
        
        # Standard pod selection (no node targeting)
        return self._select_pods_with_field_selector(
            name_pattern, label_selector, namespace, kubecli, field_selector
        )
    
    def select_target_pods(self, config: InputParams, kubecli: KrknKubernetes):
        """Read-only target selection shared by the real run and dry-run.

        :return: (all running pods matching the criteria, the subset left
            after `exclude_label`), both as lists of (pod, namespace) tuples
        """
        pods = self.get_pods(config.name_pattern,config.label_selector,config.namespace_pattern, kubecli, field_selector="status.phase=Running", node_label_selector=config.node_label_selector, node_names=config.node_names)
        exclude_pods = set()
        if config.exclude_label:
            _exclude_pods = self.get_pods(
                "",
                config.exclude_label,
                config.namespace_pattern,
                kubecli,
                field_selector="status.phase=Running",
                node_label_selector=config.node_label_selector,
                node_names=config.node_names,
            )
            for pod in _exclude_pods:
                exclude_pods.add((pod[0], pod[1]))

        eligible_pods = []
        for pod in pods:
            if (pod[0], pod[1]) in exclude_pods:
                logging.info(f"Excluding pod {pod[0]} in namespace {pod[1]} from chaos")
            else:
                eligible_pods.append(pod)
        return pods, eligible_pods

    def preview_targets(self, scenario: str, kubecli: KrknKubernetes) -> list[dict]:
        """Read-only preview of the pods each entry would kill, see
        `AbstractScenarioPlugin.preview_targets` for the returned dicts.

        :raises ValueError: if the file is not a list of entries with a
            `config` mapping, `namespace_pattern` is missing, not exactly one
            of `name_pattern`/`label_selector` is set, or a pattern is not a
            valid regex
        """
        with open(scenario, "r") as f:
            scenario_config = yaml.safe_load(f)
        if not isinstance(scenario_config, list):
            raise ValueError("expected a list of pod disruption entries")

        previews = []
        for kill_scenario in scenario_config:
            if not isinstance(kill_scenario, dict) or not isinstance(kill_scenario.get("config"), dict):
                raise ValueError("each pod disruption entry needs a 'config' mapping")
            config = InputParams(kill_scenario["config"])
            # Same preconditions start_monitoring() enforces before any pod is touched.
            if not config.namespace_pattern:
                raise ValueError("namespace_pattern must be specified")
            if bool(config.name_pattern) == bool(config.label_selector):
                raise ValueError(
                    "exactly one of name_pattern or label_selector must be specified"
                )
            for key in ("namespace_pattern", "name_pattern"):
                pattern = getattr(config, key)
                if not pattern:
                    continue
                try:
                    re.compile(pattern)
                except (re.error, TypeError) as e:
                    raise ValueError(f"invalid regex in {key} '{pattern}': {e}") from e

            pods, eligible_pods = self.select_target_pods(config, kubecli)
            issues = []
            if len(eligible_pods) < config.kill:
                issues.append(
                    f"not enough pods match: kill={config.kill} but only "
                    f"{len(eligible_pods)} eligible, the real run would fail"
                )
            criteria = {
                "namespace_pattern": config.namespace_pattern,
                "name_pattern": config.name_pattern,
                "label_selector": config.label_selector,
                "exclude_label": config.exclude_label,
                "node_label_selector": config.node_label_selector,
                "node_names": config.node_names,
                "kill": config.kill,
            }
            previews.append({
                "id": kill_scenario.get("id", ""),
                "criteria": {k: v for k, v in criteria.items() if v not in ("", [], None)},
                "targets": eligible_pods,
                "count": min(config.kill, len(eligible_pods)),
                "issues": issues,
            })
        return previews

    def killing_pods(self, config: InputParams, kubecli: KrknKubernetes):
        # region Select target pods
        try:
            namespace = config.namespace_pattern
            if not namespace: 
                logging.error('Namespace pattern must be specified')

            if config.kill < 0:
                logging.error(
                    f"Kill count must be a non-negative integer, got {config.kill} (exit code: 1)"
                )
                return 1

            pods, eligible_pods = self.select_target_pods(config, kubecli)

            pods_count = len(pods)
            if len(eligible_pods) < config.kill:
                logging.error(
                    f"Not enough pods match the criteria, expected {config.kill} but found only {len(eligible_pods)} pods (exit code: 1)"
                )
                return 1

            random.shuffle(eligible_pods)
            pods_to_kill = eligible_pods[:config.kill]

            if config.execution == "parallel":
                self._delete_pods_parallel(pods_to_kill, kubecli, config.force)
            else:
                for pod in pods_to_kill:
                    if config.force:
                        logging.info(f'Force deleting pod {pod[0]} (grace_period_seconds=0)')
                        kubecli.delete_pod(pod[0], pod[1], grace_period_seconds=0)
                    else:
                        logging.info(f'Gracefully deleting pod {pod[0]}')
                        kubecli.delete_pod(pod[0], pod[1])
            
            return_val = self.wait_for_pods(config.label_selector,config.name_pattern,config.namespace_pattern, pods_count, config.duration, config.timeout, kubecli, config.node_label_selector, config.node_names)
        except Exception as e:
            raise(e)

        return return_val

    def wait_for_pods(
        self, label_selector, pod_name, namespace, pod_count, duration, wait_timeout, kubecli: KrknKubernetes, node_label_selector, node_names
    ):
        timeout = False
        start_time = datetime.now()

        while not timeout:
            pods = self.get_pods(name_pattern=pod_name, label_selector=label_selector,namespace=namespace, field_selector="status.phase=Running", kubecli=kubecli, node_label_selector=node_label_selector, node_names=node_names)
            if pod_count == len(pods):
                return 0
            
            time.sleep(duration)

            now_time = datetime.now()

            time_diff = now_time - start_time
            if time_diff.seconds > wait_timeout:
                logging.error("timeout while waiting for pods to come up")
                return 1

        return 0

    def _delete_pods_parallel(self, pods: list, kubecli: KrknKubernetes, force: bool = False):
        """Delete pods concurrently using a thread pool to avoid unbounded threads."""
        error_queue = queue.Queue()

        def _delete(pod):
            try:
                if force:
                    logging.info(f'[parallel] Force deleting pod {pod[0]} (grace_period_seconds=0)')
                    kubecli.delete_pod(pod[0], pod[1], grace_period_seconds=0)
                else:
                    logging.info(f'[parallel] Gracefully deleting pod {pod[0]}')
                    kubecli.delete_pod(pod[0], pod[1])
            except Exception as exc:
                error_queue.put(exc)

        # Cap the number of workers to prevent overloading the apiserver
        max_workers = min(10, len(pods)) if pods else 1
        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = [executor.submit(_delete, pod) for pod in pods]
            concurrent.futures.wait(futures)

        errors = []
        while True:
            try:
                errors.append(error_queue.get_nowait())
            except queue.Empty:
                break

        if errors:
            raise Exception(
                f"parallel pod deletion failed with {len(errors)} error(s): "
                + "; ".join(str(e) for e in errors)
            )
