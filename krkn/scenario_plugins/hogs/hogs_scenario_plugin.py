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
import base64
import copy
import json
import logging
import queue
import random
import re
import threading
import time


import yaml
from krkn_lib.models.telemetry import ScenarioTelemetry
from krkn_lib.telemetry.ocp import KrknTelemetryOpenshift
from krkn_lib.models.krkn import  HogConfig, HogType
from krkn_lib.models.k8s import NodeResources
from krkn_lib.k8s import KrknKubernetes
from krkn_lib.utils import get_random_string

from krkn.scenario_plugins.abstract_scenario_plugin import AbstractScenarioPlugin
from krkn.rollback.config import RollbackContent
from krkn.rollback.handler import set_rollback_context_decorator


class HogsScenarioPlugin(AbstractScenarioPlugin):
    
    @set_rollback_context_decorator
    def run(self, run_uuid: str, scenario: str, lib_telemetry: KrknTelemetryOpenshift,
            scenario_telemetry: ScenarioTelemetry) -> int:
        try:
            with open(scenario, "r") as f:
                scenario = yaml.safe_load(f)
            scenario_config = HogConfig.from_yaml_dict(scenario)
            
            # Get node-name if provided
            node_name = scenario.get('node-name')
            
            has_selector = True
            if not scenario_config.node_selector or not re.match("^.+=.*$", scenario_config.node_selector):
                if scenario_config.node_selector:
                    logging.warning(f"node selector {scenario_config.node_selector} not in right format (key=value)")
                node_selector = ""
            else:
                node_selector = scenario_config.node_selector

            if node_name:
                logging.info(f"Using specific node: {node_name}")
                all_nodes = lib_telemetry.get_lib_kubernetes().list_nodes("")
                if node_name not in all_nodes:
                    raise Exception(f"Specified node {node_name} not found or not available")
                available_nodes = [node_name]
            else:
                available_nodes = lib_telemetry.get_lib_kubernetes().list_nodes(node_selector)
                if len(available_nodes) == 0:
                    raise Exception("no available nodes to schedule workload")

                if not has_selector:
                    available_nodes = [available_nodes[random.randint(0, len(available_nodes) - 1)]]

            if scenario_config.number_of_nodes and len(available_nodes) > scenario_config.number_of_nodes:
                available_nodes = random.sample(available_nodes, scenario_config.number_of_nodes)

            exception_queue = queue.Queue()
            self.run_scenario(scenario_config, lib_telemetry.get_lib_kubernetes(), available_nodes, exception_queue)
            return 0
        except Exception as e:
            logging.error(f"scenario exception: {e}")
            return 1

    def get_scenario_types(self) -> list[str]:
        return ["hog_scenarios"]

    def run_scenario_worker(self, config: HogConfig,
                            lib_k8s: KrknKubernetes, node: str,
                            pod_name: str,
                            exception_queue: queue.Queue):
        try:
            if not config.workers:
                config.workers = lib_k8s.get_node_cpu_count(node)
                logging.info(f"[{node}] detected {config.workers} cpus for node {node}")

            logging.info(f"[{node}] workers number: {config.workers}")

            # using kubernetes.io/hostname = <node_name> selector to
            # precisely deploy each workload on each selected node
            config.node_selector = f"kubernetes.io/hostname={node}"
            node_resources_start = lib_k8s.get_node_resources_info(node)
            lib_k8s.deploy_hog(pod_name, config)
            start = time.time()
            # waiting 3 seconds before starting sample collection
            time.sleep(3)
            node_resources_end = lib_k8s.get_node_resources_info(node)

            samples: list[NodeResources] = []
            avg_node_resources = NodeResources()

            while time.time() - start < config.duration-1:
                samples.append(lib_k8s.get_node_resources_info(node))

            max_wait = 30
            wait = 0
            logging.info(f"[{node}] waiting {max_wait} up to seconds pod: {pod_name} namespace: {config.namespace} to finish")
            while lib_k8s.is_pod_running(pod_name, config.namespace):
                if wait >= max_wait:
                    raise Exception(f"[{node}] hog workload pod: {pod_name} namespace: {config.namespace} "
                                    f"didn't finish after {max_wait}")
                time.sleep(1)
                wait += 1
                continue

            logging.info(f"[{node}] deleting pod: {pod_name} namespace: {config.namespace}")
            lib_k8s.delete_pod(pod_name, config.namespace)

            for resource in samples:
                avg_node_resources.cpu += resource.cpu
                avg_node_resources.memory += resource.memory
                avg_node_resources.disk_space += resource.disk_space

            avg_node_resources.cpu = avg_node_resources.cpu/len(samples)
            avg_node_resources.memory = avg_node_resources.memory / len(samples)
            avg_node_resources.disk_space = avg_node_resources.disk_space / len(samples)

            if config.type == HogType.cpu:
                logging.info(f"[{node}] detected cpu consumption: "
                             f"{(avg_node_resources.cpu / (config.workers * 1000000000)) * 100} %")
            if config.type == HogType.memory:
                logging.info(f"[{node}] detected memory increase: "
                             f"{avg_node_resources.memory / node_resources_start.memory * 100} %")
            if config.type == HogType.io:
                logging.info(f"[{node}] detected disk space allocated: "
                             f"{(node_resources_start.disk_space - avg_node_resources.disk_space) / 1024 / 1024} MB")
        except Exception as e:
            exception_queue.put(e)

    def run_scenario(self, config: HogConfig,
                     lib_k8s: KrknKubernetes,
                     available_nodes: list[str],
                     exception_queue: queue.Queue):
        workers = []
        logging.info(f"running {config.type.value} hog scenario")
        logging.info(f"targeting nodes: [{','.join(available_nodes)}]")
        # Save the rollback for every node before any hog pod is deployed,
        # so a failure here leaves the cluster untouched.
        # One registration holds every pod name: repeated registrations in a
        # run share one version file, so each would overwrite the last.
        pod_names = {
            node: f"{config.type.value}-hog-{get_random_string(5)}"
            for node in available_nodes
        }
        rollback_data = base64.b64encode(
            json.dumps(list(pod_names.values())).encode("utf-8")
        ).decode("utf-8")
        if pod_names and not self.rollback_handler.set_rollback_callable(
            self.rollback_hog_pods,
            RollbackContent(
                namespace=config.namespace,
                resource_identifier=rollback_data,
            ),
        ):
            raise Exception(
                "failed to register rollback, not deploying any hog pod"
            )

        for node in available_nodes:
            config_copy = copy.deepcopy(config)
            worker = threading.Thread(target=self.run_scenario_worker,
                                      args=(config_copy, lib_k8s, node, pod_names[node], exception_queue))
            worker.daemon = True
            worker.start()
            workers.append(worker)

        for worker in workers:
            worker.join()

        errors = []
        while True:
            try:
                errors.append(str(exception_queue.get_nowait()))
            except queue.Empty:
                break
        if errors:
            raise Exception(
                f"hog scenario execution failed on {len(errors)} node(s): "
                + "; ".join(errors)
            )

    @staticmethod
    def rollback_hog_pods(rollback_content: RollbackContent, lib_telemetry: KrknTelemetryOpenshift):
        """
        Rollback function to delete the hog pods of a run.

        :param rollback_content: Rollback content containing namespace and the
            base64 JSON list of pod names as resource_identifier.
        :param lib_telemetry: Instance of KrknTelemetryOpenshift for Kubernetes operations
        """
        try:
            namespace = rollback_content.namespace
            # imported here because the rollback file only carries this function
            import base64  # noqa
            import json  # noqa
            pod_names = json.loads(
                base64.b64decode(rollback_content.resource_identifier.encode("utf-8")).decode("utf-8")
            )
            logging.info(
                f"Rolling back hog pods: {pod_names} in namespace: {namespace}"
            )
            for pod_name in pod_names:
                try:
                    lib_telemetry.get_lib_kubernetes().delete_pod(pod_name, namespace)
                except Exception as e:
                    logging.warning(f"Failed to delete hog pod {pod_name}: {e}")
            logging.info("Rollback of hog pods completed.")
        except Exception as e:
            logging.error(f"Failed to rollback hog pods: {e}")
