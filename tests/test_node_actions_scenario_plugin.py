#!/usr/bin/env python3

"""
Test suite for NodeActionsScenarioPlugin class

Usage:
    python -m coverage run -a -m unittest tests/test_node_actions_scenario_plugin.py -v

Assisted By: Claude Code
"""

import sys
import threading
import unittest
from unittest.mock import MagicMock, Mock, patch, mock_open, call
import yaml
import tempfile
import os

from krkn_lib.k8s import KrknKubernetes
from krkn_lib.telemetry.ocp import KrknTelemetryOpenshift
from krkn_lib.models.telemetry import ScenarioTelemetry
from krkn_lib.models.k8s import AffectedNode, AffectedNodeStatus

from krkn.scenario_plugins.node_actions import ibmcloud_node_scenarios
from krkn.scenario_plugins.node_actions.general_cloud_node_scenarios import general_node_scenarios
from krkn.scenario_plugins.node_actions.node_actions_scenario_plugin import NodeActionsScenarioPlugin


class TestNodeActionsScenarioPlugin(unittest.TestCase):

    def setUp(self):
        """
        Set up test fixtures for NodeActionsScenarioPlugin
        """
        # Reset node_general global variable before each test
        import krkn.scenario_plugins.node_actions.node_actions_scenario_plugin as plugin_module
        plugin_module.node_general = False

        self.plugin = NodeActionsScenarioPlugin()
        self.mock_kubecli = Mock(spec=KrknKubernetes)
        self.mock_lib_telemetry = Mock(spec=KrknTelemetryOpenshift)
        self.mock_lib_telemetry.get_lib_kubernetes.return_value = self.mock_kubecli
        self.mock_scenario_telemetry = Mock(spec=ScenarioTelemetry)
        self.mock_scenario_telemetry.affected_nodes = []

    def test_get_scenario_types(self):
        """
        Test get_scenario_types returns correct scenario type
        """
        result = self.plugin.get_scenario_types()

        self.assertEqual(result, ["node_scenarios"])
        self.assertEqual(len(result), 1)

    @patch('krkn.scenario_plugins.node_actions.node_actions_scenario_plugin.general_node_scenarios')
    def test_get_node_scenario_object_generic(self, mock_general_scenarios):
        """
        Test get_node_scenario_object returns general_node_scenarios for generic cloud type
        """
        node_scenario = {"cloud_type": "generic"}
        mock_general_instance = Mock()
        mock_general_scenarios.return_value = mock_general_instance

        result = self.plugin.get_node_scenario_object(node_scenario, self.mock_kubecli)

        self.assertEqual(result, mock_general_instance)
        mock_general_scenarios.assert_called_once()
        args = mock_general_scenarios.call_args[0]
        self.assertEqual(args[0], self.mock_kubecli)
        self.assertTrue(args[1])  # node_action_kube_check defaults to True
        self.assertIsInstance(args[2], AffectedNodeStatus)

    @patch('krkn.scenario_plugins.node_actions.node_actions_scenario_plugin.general_node_scenarios')
    def test_get_node_scenario_object_no_cloud_type(self, mock_general_scenarios):
        """
        Test get_node_scenario_object returns general_node_scenarios when cloud_type is not specified
        """
        node_scenario = {}
        mock_general_instance = Mock()
        mock_general_scenarios.return_value = mock_general_instance

        result = self.plugin.get_node_scenario_object(node_scenario, self.mock_kubecli)

        self.assertEqual(result, mock_general_instance)
        mock_general_scenarios.assert_called_once()

    @patch('krkn.scenario_plugins.node_actions.node_actions_scenario_plugin.aws_node_scenarios')
    def test_get_node_scenario_object_aws(self, mock_aws_scenarios):
        """
        Test get_node_scenario_object returns aws_node_scenarios for AWS cloud type
        """
        node_scenario = {"cloud_type": "aws"}
        mock_aws_instance = Mock()
        mock_aws_scenarios.return_value = mock_aws_instance

        result = self.plugin.get_node_scenario_object(node_scenario, self.mock_kubecli)

        self.assertEqual(result, mock_aws_instance)
        mock_aws_scenarios.assert_called_once()

    @patch('krkn.scenario_plugins.node_actions.node_actions_scenario_plugin.gcp_node_scenarios')
    def test_get_node_scenario_object_gcp(self, mock_gcp_scenarios):
        """
        Test get_node_scenario_object returns gcp_node_scenarios for GCP cloud type
        """
        node_scenario = {"cloud_type": "gcp"}
        mock_gcp_instance = Mock()
        mock_gcp_scenarios.return_value = mock_gcp_instance

        result = self.plugin.get_node_scenario_object(node_scenario, self.mock_kubecli)

        self.assertEqual(result, mock_gcp_instance)
        mock_gcp_scenarios.assert_called_once()

    @patch('krkn.scenario_plugins.node_actions.node_actions_scenario_plugin.azure_node_scenarios')
    def test_get_node_scenario_object_azure(self, mock_azure_scenarios):
        """
        Test get_node_scenario_object returns azure_node_scenarios for Azure cloud type
        """
        node_scenario = {"cloud_type": "azure"}
        mock_azure_instance = Mock()
        mock_azure_scenarios.return_value = mock_azure_instance

        result = self.plugin.get_node_scenario_object(node_scenario, self.mock_kubecli)

        self.assertEqual(result, mock_azure_instance)
        mock_azure_scenarios.assert_called_once()

    @patch('krkn.scenario_plugins.node_actions.node_actions_scenario_plugin.azure_node_scenarios')
    def test_get_node_scenario_object_az(self, mock_azure_scenarios):
        """
        Test get_node_scenario_object returns azure_node_scenarios for 'az' cloud type alias
        """
        node_scenario = {"cloud_type": "az"}
        mock_azure_instance = Mock()
        mock_azure_scenarios.return_value = mock_azure_instance

        result = self.plugin.get_node_scenario_object(node_scenario, self.mock_kubecli)

        self.assertEqual(result, mock_azure_instance)
        mock_azure_scenarios.assert_called_once()

    @patch('krkn.scenario_plugins.node_actions.node_actions_scenario_plugin.docker_node_scenarios')
    def test_get_node_scenario_object_docker(self, mock_docker_scenarios):
        """
        Test get_node_scenario_object returns docker_node_scenarios for Docker cloud type
        """
        node_scenario = {"cloud_type": "docker"}
        mock_docker_instance = Mock()
        mock_docker_scenarios.return_value = mock_docker_instance

        result = self.plugin.get_node_scenario_object(node_scenario, self.mock_kubecli)

        self.assertEqual(result, mock_docker_instance)
        mock_docker_scenarios.assert_called_once()

    @patch('krkn.scenario_plugins.node_actions.node_actions_scenario_plugin.vmware_node_scenarios')
    def test_get_node_scenario_object_vmware(self, mock_vmware_scenarios):
        """
        Test get_node_scenario_object returns vmware_node_scenarios for VMware cloud type
        """
        node_scenario = {"cloud_type": "vmware"}
        mock_vmware_instance = Mock()
        mock_vmware_scenarios.return_value = mock_vmware_instance

        result = self.plugin.get_node_scenario_object(node_scenario, self.mock_kubecli)

        self.assertEqual(result, mock_vmware_instance)
        mock_vmware_scenarios.assert_called_once()

    @patch('krkn.scenario_plugins.node_actions.node_actions_scenario_plugin.vmware_node_scenarios')
    def test_get_node_scenario_object_vsphere(self, mock_vmware_scenarios):
        """
        Test get_node_scenario_object returns vmware_node_scenarios for vSphere cloud type alias
        """
        node_scenario = {"cloud_type": "vsphere"}
        mock_vmware_instance = Mock()
        mock_vmware_scenarios.return_value = mock_vmware_instance

        result = self.plugin.get_node_scenario_object(node_scenario, self.mock_kubecli)

        self.assertEqual(result, mock_vmware_instance)
        mock_vmware_scenarios.assert_called_once()

    @patch('krkn.scenario_plugins.node_actions.node_actions_scenario_plugin.ibm_node_scenarios')
    def test_get_node_scenario_object_ibm(self, mock_ibm_scenarios):
        """
        Test get_node_scenario_object returns ibm_node_scenarios for IBM cloud type
        """
        node_scenario = {"cloud_type": "ibm"}
        mock_ibm_instance = Mock()
        mock_ibm_scenarios.return_value = mock_ibm_instance

        result = self.plugin.get_node_scenario_object(node_scenario, self.mock_kubecli)

        self.assertEqual(result, mock_ibm_instance)
        mock_ibm_scenarios.assert_called_once()

    @patch('krkn.scenario_plugins.node_actions.node_actions_scenario_plugin.ibm_node_scenarios')
    def test_get_node_scenario_object_ibmcloud(self, mock_ibm_scenarios):
        """
        Test get_node_scenario_object returns ibm_node_scenarios for ibmcloud cloud type alias
        """
        node_scenario = {"cloud_type": "ibmcloud", "disable_ssl_verification": False}
        mock_ibm_instance = Mock()
        mock_ibm_scenarios.return_value = mock_ibm_instance

        result = self.plugin.get_node_scenario_object(node_scenario, self.mock_kubecli)

        self.assertEqual(result, mock_ibm_instance)
        args = mock_ibm_scenarios.call_args[0]
        self.assertFalse(args[3])  # disable_ssl_verification should be False

    @patch('krkn.scenario_plugins.node_actions.node_actions_scenario_plugin.ibmcloud_power_node_scenarios')
    def test_get_node_scenario_object_ibmpower(self, mock_ibmpower_scenarios):
        """
        Test get_node_scenario_object returns ibmcloud_power_node_scenarios for ibmpower cloud type
        """
        node_scenario = {"cloud_type": "ibmpower"}
        mock_ibmpower_instance = Mock()
        mock_ibmpower_scenarios.return_value = mock_ibmpower_instance

        result = self.plugin.get_node_scenario_object(node_scenario, self.mock_kubecli)

        self.assertEqual(result, mock_ibmpower_instance)
        mock_ibmpower_scenarios.assert_called_once()

    def test_get_node_scenario_object_openstack(self):
        """
        Test get_node_scenario_object returns openstack_node_scenarios for OpenStack cloud type
        """
        with patch('krkn.scenario_plugins.node_actions.openstack_node_scenarios.openstack_node_scenarios') as mock_openstack:
            node_scenario = {"cloud_type": "openstack"}
            mock_openstack_instance = Mock()
            mock_openstack.return_value = mock_openstack_instance

            result = self.plugin.get_node_scenario_object(node_scenario, self.mock_kubecli)

            self.assertEqual(result, mock_openstack_instance)
            mock_openstack.assert_called_once()

    def test_get_node_scenario_object_alibaba(self):
        """
        Test get_node_scenario_object returns alibaba_node_scenarios for Alibaba cloud type
        """
        with patch('krkn.scenario_plugins.node_actions.alibaba_node_scenarios.alibaba_node_scenarios') as mock_alibaba:
            node_scenario = {"cloud_type": "alibaba"}
            mock_alibaba_instance = Mock()
            mock_alibaba.return_value = mock_alibaba_instance

            result = self.plugin.get_node_scenario_object(node_scenario, self.mock_kubecli)

            self.assertEqual(result, mock_alibaba_instance)
            mock_alibaba.assert_called_once()

    def test_get_node_scenario_object_alicloud(self):
        """
        Test get_node_scenario_object returns alibaba_node_scenarios for alicloud alias
        """
        with patch('krkn.scenario_plugins.node_actions.alibaba_node_scenarios.alibaba_node_scenarios') as mock_alibaba:
            node_scenario = {"cloud_type": "alicloud"}
            mock_alibaba_instance = Mock()
            mock_alibaba.return_value = mock_alibaba_instance

            result = self.plugin.get_node_scenario_object(node_scenario, self.mock_kubecli)

            self.assertEqual(result, mock_alibaba_instance)
            mock_alibaba.assert_called_once()

    def test_get_node_scenario_object_bm(self):
        """
        Test get_node_scenario_object returns bm_node_scenarios for bare metal cloud type
        """
        with patch('krkn.scenario_plugins.node_actions.bm_node_scenarios.bm_node_scenarios') as mock_bm:
            node_scenario = {
                "cloud_type": "bm",
                "bmc_info": "192.168.1.1",
                "bmc_user": "admin",
                "bmc_password": "password"
            }
            mock_bm_instance = Mock()
            mock_bm.return_value = mock_bm_instance

            result = self.plugin.get_node_scenario_object(node_scenario, self.mock_kubecli)

            self.assertEqual(result, mock_bm_instance)
            args = mock_bm.call_args[0]
            self.assertEqual(args[0], "192.168.1.1")
            self.assertEqual(args[1], "admin")
            self.assertEqual(args[2], "password")

    def test_get_node_scenario_object_unsupported_cloud(self):
        """
        Test get_node_scenario_object raises exception for unsupported cloud type
        """
        node_scenario = {"cloud_type": "unsupported_cloud"}

        with self.assertRaises(Exception) as context:
            self.plugin.get_node_scenario_object(node_scenario, self.mock_kubecli)

        self.assertIn("not currently supported", str(context.exception))
        self.assertIn("unsupported_cloud", str(context.exception))

    @patch('krkn.scenario_plugins.node_actions.node_actions_scenario_plugin.common_node_functions')
    def test_inject_node_scenario_with_node_name(self, mock_common_funcs):
        """
        Test inject_node_scenario with specific node name
        """
        node_scenario = {
            "node_name": "node1,node2",
            "instance_count": 2,
            "runs": 1,
            "timeout": 120,
            "duration": 60,
            "poll_interval": 15
        }
        action = "node_stop_start_scenario"
        mock_scenario_object = Mock()
        mock_scenario_object.affected_nodes_status = AffectedNodeStatus()
        mock_scenario_object.affected_nodes_status.affected_nodes = []

        mock_common_funcs.get_node_by_name.return_value = ["node1", "node2"]

        self.plugin.inject_node_scenario(
            action,
            node_scenario,
            mock_scenario_object,
            self.mock_kubecli,
            self.mock_scenario_telemetry
        )

        mock_common_funcs.get_node_by_name.assert_called_once_with(["node1", "node2"], self.mock_kubecli)
        self.assertEqual(mock_scenario_object.node_stop_start_scenario.call_count, 2)

    @patch('krkn.scenario_plugins.node_actions.node_actions_scenario_plugin.common_node_functions')
    def test_inject_node_scenario_keeps_telemetry_of_nodes_done_before_a_failure(self, mock_common_funcs):
        """
        A failure on a later node still reports the nodes that completed before it (#1653)
        """
        node_scenario = {"node_name": "node1,node2", "runs": 1, "timeout": 120, "duration": 0}
        action = "node_stop_scenario"
        mock_scenario_object = Mock()
        mock_scenario_object.affected_nodes_status = AffectedNodeStatus()
        done = AffectedNode("node1")

        def stop(_count, node, _timeout, _poll):
            if node == "node1":
                mock_scenario_object.affected_nodes_status.affected_nodes.append(done)
            else:
                raise RuntimeError("wait failed")

        mock_scenario_object.node_stop_scenario.side_effect = stop
        mock_common_funcs.get_node_by_name.return_value = ["node1", "node2"]

        with self.assertRaises(RuntimeError):
            self.plugin.inject_node_scenario(
                action,
                node_scenario,
                mock_scenario_object,
                self.mock_kubecli,
                self.mock_scenario_telemetry
            )
        self.assertEqual(self.mock_scenario_telemetry.affected_nodes, [done])

    @patch('krkn.scenario_plugins.node_actions.node_actions_scenario_plugin.common_node_functions')
    def test_inject_node_scenario_with_label_selector(self, mock_common_funcs):
        """
        Test inject_node_scenario with label selector
        """
        node_scenario = {
            "label_selector": "node-role.kubernetes.io/worker",
            "instance_count": 1
        }
        action = "node_reboot_scenario"
        mock_scenario_object = Mock()
        mock_scenario_object.affected_nodes_status = AffectedNodeStatus()
        mock_scenario_object.affected_nodes_status.affected_nodes = []

        mock_common_funcs.get_node.return_value = ["worker-node-1"]

        self.plugin.inject_node_scenario(
            action,
            node_scenario,
            mock_scenario_object,
            self.mock_kubecli,
            self.mock_scenario_telemetry
        )

        mock_common_funcs.get_node.assert_called_once_with("node-role.kubernetes.io/worker", 1, self.mock_kubecli)
        mock_scenario_object.node_reboot_scenario.assert_called_once()

    @patch('krkn.scenario_plugins.node_actions.node_actions_scenario_plugin.common_node_functions')
    def test_inject_node_scenario_with_exclude_label(self, mock_common_funcs):
        """
        Test inject_node_scenario with exclude label
        """
        node_scenario = {
            "label_selector": "node-role.kubernetes.io/worker",
            "exclude_label": "node-role.kubernetes.io/master",
            "instance_count": 2
        }
        action = "node_stop_scenario"
        mock_scenario_object = Mock()
        mock_scenario_object.affected_nodes_status = AffectedNodeStatus()
        mock_scenario_object.affected_nodes_status.affected_nodes = []

        mock_common_funcs.get_node.side_effect = [
            ["worker-1", "master-1"],
            ["master-1"]
        ]

        self.plugin.inject_node_scenario(
            action,
            node_scenario,
            mock_scenario_object,
            self.mock_kubecli,
            self.mock_scenario_telemetry
        )

        self.assertEqual(mock_common_funcs.get_node.call_count, 2)
        # Should only process worker-1 after excluding master-1
        self.assertEqual(mock_scenario_object.node_stop_scenario.call_count, 1)

    @patch('krkn.scenario_plugins.node_actions.node_actions_scenario_plugin.common_node_functions')
    def test_inject_node_scenario_parallel_mode(self, mock_common_funcs):
        """
        Test inject_node_scenario with parallel processing
        """
        node_scenario = {
            "node_name": "node1,node2,node3",
            "parallel": True
        }
        action = "restart_kubelet_scenario"
        mock_scenario_object = Mock()
        mock_scenario_object.affected_nodes_status = AffectedNodeStatus()
        mock_scenario_object.affected_nodes_status.affected_nodes = []

        mock_common_funcs.get_node_by_name.return_value = ["node1", "node2", "node3"]

        with patch.object(self.plugin, 'multiprocess_nodes') as mock_multiprocess:
            self.plugin.inject_node_scenario(
                action,
                node_scenario,
                mock_scenario_object,
                self.mock_kubecli,
                self.mock_scenario_telemetry
            )

            mock_multiprocess.assert_called_once()
            args = mock_multiprocess.call_args[0]
            self.assertEqual(args[0], ["node1", "node2", "node3"])
            self.assertEqual(args[2], action)

    def test_run_node_node_start_scenario(self):
        """
        Test run_node executes node_start_scenario action
        """
        node_scenario = {"runs": 2, "timeout": 300, "poll_interval": 10}
        action = "node_start_scenario"
        mock_scenario_object = Mock()

        self.plugin.run_node("test-node", mock_scenario_object, action, node_scenario)

        mock_scenario_object.node_start_scenario.assert_called_once_with(2, "test-node", 300, 10)

    def test_run_node_node_stop_scenario(self):
        """
        Test run_node executes node_stop_scenario action
        """
        node_scenario = {"runs": 1, "timeout": 120, "poll_interval": 15}
        action = "node_stop_scenario"
        mock_scenario_object = Mock()

        self.plugin.run_node("test-node", mock_scenario_object, action, node_scenario)

        mock_scenario_object.node_stop_scenario.assert_called_once_with(1, "test-node", 120, 15)

    def test_run_node_node_stop_start_scenario(self):
        """
        Test run_node executes node_stop_start_scenario action
        """
        node_scenario = {"runs": 1, "timeout": 120, "duration": 60, "poll_interval": 15}
        action = "node_stop_start_scenario"
        mock_scenario_object = Mock()

        self.plugin.run_node("test-node", mock_scenario_object, action, node_scenario)

        mock_scenario_object.node_stop_start_scenario.assert_called_once_with(1, "test-node", 120, 60, 15)

    def test_run_node_node_termination_scenario(self):
        """
        Test run_node executes node_termination_scenario action
        """
        node_scenario = {}
        action = "node_termination_scenario"
        mock_scenario_object = Mock()

        self.plugin.run_node("test-node", mock_scenario_object, action, node_scenario)

        mock_scenario_object.node_termination_scenario.assert_called_once_with(1, "test-node", 120, 15)

    def test_run_node_node_reboot_scenario(self):
        """
        Test run_node executes node_reboot_scenario action
        """
        node_scenario = {"soft_reboot": True}
        action = "node_reboot_scenario"
        mock_scenario_object = Mock()

        self.plugin.run_node("test-node", mock_scenario_object, action, node_scenario)

        mock_scenario_object.node_reboot_scenario.assert_called_once_with(1, "test-node", 120, True)

    def test_run_node_node_disk_detach_attach_scenario(self):
        """
        Test run_node executes node_disk_detach_attach_scenario action
        """
        node_scenario = {"duration": 90}
        action = "node_disk_detach_attach_scenario"
        mock_scenario_object = Mock()

        self.plugin.run_node("test-node", mock_scenario_object, action, node_scenario)

        mock_scenario_object.node_disk_detach_attach_scenario.assert_called_once_with(1, "test-node", 120, 90)

    def test_run_node_stop_start_kubelet_scenario(self):
        """
        Test run_node executes stop_start_kubelet_scenario action
        """
        node_scenario = {}
        action = "stop_start_kubelet_scenario"
        mock_scenario_object = Mock()

        self.plugin.run_node("test-node", mock_scenario_object, action, node_scenario)

        mock_scenario_object.stop_start_kubelet_scenario.assert_called_once_with(1, "test-node", 120)

    def test_run_node_restart_kubelet_scenario(self):
        """
        Test run_node executes restart_kubelet_scenario action
        """
        node_scenario = {}
        action = "restart_kubelet_scenario"
        mock_scenario_object = Mock()

        self.plugin.run_node("test-node", mock_scenario_object, action, node_scenario)

        mock_scenario_object.restart_kubelet_scenario.assert_called_once_with(1, "test-node", 120)

    def test_run_node_stop_kubelet_scenario(self):
        """
        Test run_node executes stop_kubelet_scenario action
        """
        node_scenario = {}
        action = "stop_kubelet_scenario"
        mock_scenario_object = Mock()

        self.plugin.run_node("test-node", mock_scenario_object, action, node_scenario)

        mock_scenario_object.stop_kubelet_scenario.assert_called_once_with(1, "test-node", 120)

    def test_run_node_node_crash_scenario(self):
        """
        Test run_node executes node_crash_scenario action
        """
        node_scenario = {}
        action = "node_crash_scenario"
        mock_scenario_object = Mock()

        self.plugin.run_node("test-node", mock_scenario_object, action, node_scenario)

        mock_scenario_object.node_crash_scenario.assert_called_once_with(1, "test-node", 120)

    def test_run_node_node_block_scenario(self):
        """
        Test run_node executes node_block_scenario action
        """
        node_scenario = {"duration": 100}
        action = "node_block_scenario"
        mock_scenario_object = Mock()

        self.plugin.run_node("test-node", mock_scenario_object, action, node_scenario)

        mock_scenario_object.node_block_scenario.assert_called_once_with(1, "test-node", 120, 100)

    @patch('logging.info')
    def test_run_node_stop_start_helper_node_scenario_openstack(self, mock_logging):
        """
        Test run_node executes stop_start_helper_node_scenario for OpenStack
        """
        node_scenario = {
            "cloud_type": "openstack",
            "helper_node_ip": "192.168.1.100",
            "service": "neutron-server"
        }
        action = "stop_start_helper_node_scenario"
        mock_scenario_object = Mock()

        self.plugin.run_node("test-node", mock_scenario_object, action, node_scenario)

        mock_scenario_object.helper_node_stop_start_scenario.assert_called_once_with(1, "192.168.1.100", 120)
        mock_scenario_object.helper_node_service_status.assert_called_once()

    @patch('logging.error')
    def test_run_node_stop_start_helper_node_scenario_non_openstack(self, mock_logging):
        """
        Test run_node logs error for stop_start_helper_node_scenario on non-OpenStack
        """
        node_scenario = {
            "cloud_type": "aws",
            "helper_node_ip": "192.168.1.100"
        }
        action = "stop_start_helper_node_scenario"
        mock_scenario_object = Mock()

        self.plugin.run_node("test-node", mock_scenario_object, action, node_scenario)

        mock_logging.assert_called()
        self.assertIn("not supported", str(mock_logging.call_args))

    @patch('logging.error')
    def test_run_node_stop_start_helper_node_scenario_missing_ip(self, mock_logging):
        """
        Test run_node raises exception when helper_node_ip is missing
        """
        node_scenario = {
            "cloud_type": "openstack",
            "helper_node_ip": None
        }
        action = "stop_start_helper_node_scenario"
        mock_scenario_object = Mock()

        with self.assertRaises(Exception) as context:
            self.plugin.run_node("test-node", mock_scenario_object, action, node_scenario)

        self.assertIn("Helper node IP address is not provided", str(context.exception))

    @patch('logging.info')
    def test_run_node_generic_cloud_skip_unsupported_action(self, mock_logging):
        """
        Test run_node skips unsupported actions for generic cloud type
        """
        # Set node_general to True for this test
        import krkn.scenario_plugins.node_actions.node_actions_scenario_plugin as plugin_module
        plugin_module.node_general = True

        node_scenario = {}
        action = "node_stop_scenario"
        mock_scenario_object = Mock()

        self.plugin.run_node("test-node", mock_scenario_object, action, node_scenario)

        mock_logging.assert_called()
        self.assertIn("not set up for generic cloud type", str(mock_logging.call_args))

    @patch('logging.info')
    def test_run_node_unknown_action(self, mock_logging):
        """
        Test run_node logs info for unknown action
        """
        node_scenario = {}
        action = "unknown_action"
        mock_scenario_object = Mock()

        self.plugin.run_node("test-node", mock_scenario_object, action, node_scenario)

        mock_logging.assert_called()
        # Could be either message depending on node_general state
        call_str = str(mock_logging.call_args)
        self.assertTrue(
            "no node action that matches" in call_str or
            "not set up for generic cloud type" in call_str
        )

    @patch('krkn.scenario_plugins.node_actions.node_actions_scenario_plugin.cerberus')
    @patch('krkn.scenario_plugins.node_actions.node_actions_scenario_plugin.common_node_functions')
    @patch('krkn.scenario_plugins.node_actions.node_actions_scenario_plugin.general_node_scenarios')
    @patch('builtins.open', new_callable=mock_open)
    @patch('time.time')
    def test_run_successful(self, mock_time, mock_file, mock_general_scenarios, mock_common_funcs, mock_cerberus):
        """
        Test successful run of node actions scenario
        """
        scenario_yaml = {
            "node_scenarios": [
                {
                    "cloud_type": "generic",
                    "node_name": "test-node",
                    "actions": ["stop_kubelet_scenario"]
                }
            ]
        }

        mock_file.return_value.__enter__.return_value.read.return_value = yaml.dump(scenario_yaml)
        mock_time.side_effect = [1000, 1100]
        mock_scenario_object = Mock()
        mock_scenario_object.affected_nodes_status = AffectedNodeStatus()
        mock_scenario_object.affected_nodes_status.affected_nodes = []
        mock_general_scenarios.return_value = mock_scenario_object
        mock_common_funcs.get_node_by_name.return_value = ["test-node"]
        mock_cerberus.get_status.return_value = None

        with patch('yaml.safe_load', return_value=scenario_yaml):
            result = self.plugin.run(
                "test-uuid",
                "/path/to/scenario.yaml",
                self.mock_lib_telemetry,
                self.mock_scenario_telemetry
            )

        self.assertEqual(result, 0)
        mock_cerberus.get_status.assert_called_once_with(1000, 1100)

    @patch('logging.error')
    @patch('builtins.open', new_callable=mock_open)
    def test_run_with_exception(self, mock_file, mock_logging):
        """
        Test run handles exceptions and returns 1
        """
        scenario_yaml = {
            "node_scenarios": [
                {
                    "cloud_type": "unsupported",
                    "actions": ["node_stop_scenario"]
                }
            ]
        }

        with patch('yaml.safe_load', return_value=scenario_yaml):
            result = self.plugin.run(
                "test-uuid",
                "/path/to/scenario.yaml",
                self.mock_lib_telemetry,
                self.mock_scenario_telemetry
            )

        self.assertEqual(result, 1)
        mock_logging.assert_called()

    def _assert_run_returns_error_for_invalid_actions(self, node_scenario):
        scenario_yaml = {
            "node_scenarios": [
                node_scenario
            ]
        }

        with patch('yaml.safe_load', return_value=scenario_yaml):
            with self.assertLogs('root', level='ERROR') as log_ctx:
                result = self.plugin.run(
                    "test-uuid",
                    "/path/to/scenario.yaml",
                    self.mock_lib_telemetry,
                    self.mock_scenario_telemetry
                )

        self.assertEqual(result, 1)
        self.assertTrue(
            any("actions" in msg for msg in log_ctx.output),
            f"Expected 'actions' in error log, got: {log_ctx.output}",
        )
        self.assertTrue(
            any("/path/to/scenario.yaml" in msg for msg in log_ctx.output),
            f"Expected scenario file path in error log, got: {log_ctx.output}",
        )

    @patch('krkn.scenario_plugins.node_actions.node_actions_scenario_plugin.general_node_scenarios')
    @patch('builtins.open', new_callable=mock_open)
    def test_run_returns_error_when_actions_empty(self, mock_file, mock_general_scenarios):
        """
        Test run returns 1 when actions is an empty list
        """
        self._assert_run_returns_error_for_invalid_actions(
            {
                "cloud_type": "generic",
                "actions": []
            }
        )
        mock_general_scenarios.assert_not_called()

    @patch('krkn.scenario_plugins.node_actions.node_actions_scenario_plugin.general_node_scenarios')
    @patch('builtins.open', new_callable=mock_open)
    def test_run_returns_error_when_actions_missing(self, mock_file, mock_general_scenarios):
        """
        Test run returns 1 when actions is missing
        """
        self._assert_run_returns_error_for_invalid_actions(
            {
                "cloud_type": "generic"
            }
        )
        mock_general_scenarios.assert_not_called()

    @patch('krkn.scenario_plugins.node_actions.node_actions_scenario_plugin.general_node_scenarios')
    @patch('builtins.open', new_callable=mock_open)
    def test_run_returns_error_when_actions_none(self, mock_file, mock_general_scenarios):
        """
        Test run returns 1 when actions is None
        """
        self._assert_run_returns_error_for_invalid_actions(
            {
                "cloud_type": "generic",
                "actions": None
            }
        )
        mock_general_scenarios.assert_not_called()

    @patch('logging.info')
    def test_multiprocess_nodes(self, mock_logging):
        """
        Test multiprocess_nodes executes run_node for multiple nodes in parallel
        """
        nodes = ["node1", "node2", "node3"]
        mock_scenario_object = Mock()
        action = "restart_kubelet_scenario"
        node_scenario = {}

        with patch('krkn.scenario_plugins.node_actions.node_actions_scenario_plugin.ThreadPool') as mock_pool:
            mock_pool_instance = Mock()
            mock_pool.return_value = mock_pool_instance

            self.plugin.multiprocess_nodes(nodes, mock_scenario_object, action, node_scenario)

            mock_pool.assert_called_once_with(processes=3)
            mock_pool_instance.starmap.assert_called_once()
            mock_pool_instance.close.assert_called_once()

    @patch('logging.info')
    def test_multiprocess_nodes_with_exception(self, mock_logging):
        """
        Test multiprocess_nodes logs a pool error and raises it, so the
        scenario fails like it does in serial mode (#1633)
        """
        nodes = ["node1", "node2"]
        mock_scenario_object = Mock()
        action = "node_reboot_scenario"
        node_scenario = {}

        with patch('krkn.scenario_plugins.node_actions.node_actions_scenario_plugin.ThreadPool') as mock_pool:
            mock_pool.side_effect = Exception("Pool error")

            with self.assertRaises(Exception) as ctx:
                self.plugin.multiprocess_nodes(nodes, mock_scenario_object, action, node_scenario)

            self.assertEqual(str(ctx.exception), "Pool error")
            mock_logging.assert_called()
            self.assertIn("Error on pool multiprocessing", str(mock_logging.call_args))

    def test_multiprocess_nodes_raises_when_a_node_fails(self):
        """
        A node action that raises in the pool fails multiprocess_nodes;
        the other nodes still run
        """
        ran = []

        def run_node(node, *args):
            if node == "bad":
                raise RuntimeError("stop failed on bad")
            ran.append(node)

        with patch.object(self.plugin, 'run_node', side_effect=run_node):
            with self.assertRaises(RuntimeError):
                self.plugin.multiprocess_nodes(
                    ["good1", "bad", "good2"], Mock(), "node_stop_scenario", {}
                )

        self.assertEqual(sorted(ran), ["good1", "good2"])

    @patch('krkn.scenario_plugins.node_actions.node_actions_scenario_plugin.cerberus')
    @patch('krkn.scenario_plugins.node_actions.node_actions_scenario_plugin.common_node_functions')
    @patch('krkn.scenario_plugins.node_actions.node_actions_scenario_plugin.general_node_scenarios')
    @patch('builtins.open', new_callable=mock_open)
    def _run_with_one_failing_node(self, parallel, mock_file, mock_general_scenarios, mock_common_funcs, mock_cerberus):
        scenario_yaml = {
            "node_scenarios": [
                {
                    "cloud_type": "generic",
                    "node_name": "good1,bad",
                    "actions": ["stop_kubelet_scenario"],
                    "parallel": parallel,
                }
            ]
        }
        mock_scenario_object = Mock()
        mock_scenario_object.affected_nodes_status = AffectedNodeStatus()
        mock_scenario_object.affected_nodes_status.affected_nodes = []

        def stop_kubelet(count, node, timeout):
            if node == "bad":
                raise RuntimeError("stop failed on bad")

        mock_scenario_object.stop_kubelet_scenario.side_effect = stop_kubelet
        mock_general_scenarios.return_value = mock_scenario_object
        mock_common_funcs.get_node_by_name.return_value = ["good1", "bad"]

        with patch('yaml.safe_load', return_value=scenario_yaml):
            return self.plugin.run(
                "test-uuid",
                "/path/to/scenario.yaml",
                self.mock_lib_telemetry,
                self.mock_scenario_telemetry
            )

    def test_run_fails_when_a_node_fails_in_parallel(self):
        """A failed node fails the scenario in parallel mode (#1633)"""
        self.assertEqual(self._run_with_one_failing_node(True), 1)

    def test_run_fails_when_a_node_fails_in_serial(self):
        """A failed node fails the scenario in serial mode"""
        self.assertEqual(self._run_with_one_failing_node(False), 1)

    @patch('krkn.scenario_plugins.node_actions.node_actions_scenario_plugin.cerberus')
    @patch('krkn.scenario_plugins.node_actions.node_actions_scenario_plugin.common_node_functions')
    @patch('krkn.scenario_plugins.node_actions.node_actions_scenario_plugin.general_node_scenarios')
    @patch('builtins.open', new_callable=mock_open)
    def _run_with_every_node_excluded(self, parallel, mock_file, mock_general_scenarios, mock_common_funcs, mock_cerberus):
        scenario_yaml = {
            "node_scenarios": [
                {
                    "cloud_type": "generic",
                    "label_selector": "node-role.kubernetes.io/worker",
                    "exclude_label": "node-role.kubernetes.io/infra",
                    "instance_count": 2,
                    "actions": ["stop_kubelet_scenario"],
                    "parallel": parallel,
                }
            ]
        }
        mock_scenario_object = Mock()
        mock_scenario_object.affected_nodes_status = AffectedNodeStatus()
        mock_scenario_object.affected_nodes_status.affected_nodes = []
        mock_general_scenarios.return_value = mock_scenario_object
        # the exclude label matches every selected node
        mock_common_funcs.get_node.side_effect = [["node-A", "node-B"], ["node-A", "node-B"]]

        with patch('yaml.safe_load', return_value=scenario_yaml):
            rc = self.plugin.run(
                "test-uuid",
                "/path/to/scenario.yaml",
                self.mock_lib_telemetry,
                self.mock_scenario_telemetry
            )
        mock_scenario_object.stop_kubelet_scenario.assert_not_called()
        return rc

    def test_run_passes_with_every_node_excluded_in_parallel(self):
        """An empty selection is not a failure in parallel mode either"""
        self.assertEqual(self._run_with_every_node_excluded(True), 0)

    def test_run_passes_with_every_node_excluded_in_serial(self):
        self.assertEqual(self._run_with_every_node_excluded(False), 0)

    @patch('krkn.scenario_plugins.node_actions.node_actions_scenario_plugin.cerberus')
    @patch('krkn.scenario_plugins.node_actions.node_actions_scenario_plugin.common_node_functions')
    @patch('krkn.scenario_plugins.node_actions.node_actions_scenario_plugin.general_node_scenarios')
    @patch('builtins.open', new_callable=mock_open)
    def _run_with_a_missing_named_node(self, parallel, mock_file, mock_general_scenarios, mock_common_funcs, mock_cerberus):
        scenario_yaml = {
            "node_scenarios": [
                {
                    "cloud_type": "generic",
                    "node_name": "ghost-node",
                    "actions": ["stop_kubelet_scenario"],
                    "parallel": parallel,
                }
            ]
        }
        mock_scenario_object = Mock()
        mock_scenario_object.affected_nodes_status = AffectedNodeStatus()
        mock_scenario_object.affected_nodes_status.affected_nodes = []
        mock_general_scenarios.return_value = mock_scenario_object
        # get_node_by_name returns None when a named node isn't killable
        mock_common_funcs.get_node_by_name.return_value = None

        with patch('yaml.safe_load', return_value=scenario_yaml):
            return self.plugin.run(
                "test-uuid",
                "/path/to/scenario.yaml",
                self.mock_lib_telemetry,
                self.mock_scenario_telemetry
            )

    def test_run_fails_with_a_missing_named_node_in_parallel(self):
        """A missing named node is a failure, not an empty selection"""
        self.assertEqual(self._run_with_a_missing_named_node(True), 1)

    def test_run_fails_with_a_missing_named_node_in_serial(self):
        self.assertEqual(self._run_with_a_missing_named_node(False), 1)

    def test_multiprocess_nodes_closes_and_joins_pool_when_a_node_fails(self):
        """The pool is cleaned up when a node fails, and the error still
        reaches run()"""
        with patch('krkn.scenario_plugins.node_actions.node_actions_scenario_plugin.ThreadPool') as mock_pool:
            mock_pool_instance = Mock()
            mock_pool_instance.starmap.side_effect = RuntimeError("node failed")
            mock_pool.return_value = mock_pool_instance

            with self.assertRaises(RuntimeError):
                self.plugin.multiprocess_nodes(["node1", "node2"], Mock(), "node_stop_scenario", {})

            mock_pool_instance.close.assert_called_once()
            mock_pool_instance.join.assert_called_once()

    def test_multiprocess_nodes_does_not_wait_for_workers_when_interrupted(self):
        """Ctrl-C (or a signal handler that exits) must not wait in join()
        for a node action that is still running"""
        for interrupt in (KeyboardInterrupt(), SystemExit(1)):
            with self.subTest(type(interrupt).__name__), \
                    patch('krkn.scenario_plugins.node_actions.node_actions_scenario_plugin.ThreadPool') as mock_pool:
                mock_pool.return_value.starmap.side_effect = interrupt

                with self.assertRaises(type(interrupt)):
                    self.plugin.multiprocess_nodes(["node1"], Mock(), "node_stop_scenario", {})

                mock_pool.return_value.close.assert_called_once()
                mock_pool.return_value.join.assert_not_called()

    def test_multiprocess_nodes_fails_for_every_exit_code(self):
        for code in (0, None, "message"):
            with self.subTest(code=code), \
                    patch.object(self.plugin, 'run_node', side_effect=SystemExit(code)):
                error = self._result_of(lambda: self.plugin.multiprocess_nodes(
                    ["node1"], Mock(), "node_stop_scenario", {}
                ))
                self.assertIsInstance(error, RuntimeError)
                self.assertIn("exited with code %s" % code, str(error))

    def _result_of(self, func):
        """Run func in a daemon thread; return what it returned or raised.
        Fails instead of hanging the test run if func never finishes."""
        outcome = []

        def target():
            try:
                outcome.append(func())
            except BaseException as e:
                outcome.append(e)

        thread = threading.Thread(target=target, daemon=True)
        thread.start()
        thread.join(10)
        if not outcome:
            self.fail("multiprocess_nodes never returned")
        return outcome[0]

    def test_multiprocess_nodes_fails_when_a_node_action_exits(self):
        """sys.exit() in a worker kills its thread, so starmap would wait
        forever; it has to fail the scenario, after the other nodes ran"""
        ran = []

        def run_node(node, *args):
            if node == "bad":
                sys.exit(3)
            ran.append(node)

        with patch.object(self.plugin, 'run_node', side_effect=run_node):
            error = self._result_of(lambda: self.plugin.multiprocess_nodes(
                ["good1", "bad", "good2"], Mock(), "node_stop_scenario", {}
            ))

        self.assertIsInstance(error, RuntimeError)
        self.assertIn("bad", str(error))
        self.assertIn("3", str(error))
        self.assertIsInstance(error.__cause__, SystemExit)
        self.assertEqual(sorted(ran), ["good1", "good2"])

    def _run_ibm_stop_of_a_node_missing_from_the_vpc(self, parallel):
        """run() with the real IBM helpers: get_instance_id calls sys.exit(1)"""
        ibm = ibmcloud_node_scenarios.IbmCloud.__new__(ibmcloud_node_scenarios.IbmCloud)
        ibm.list_instances = lambda: []
        scenario_object = ibmcloud_node_scenarios.ibm_node_scenarios.__new__(
            ibmcloud_node_scenarios.ibm_node_scenarios
        )
        scenario_object.ibmcloud = ibm
        scenario_object.kubecli = Mock()
        scenario_object.affected_nodes_status = AffectedNodeStatus()
        scenario_object.node_action_kube_check = False
        return self._run_with_scenario_object(
            scenario_object, "ibmcloud", "node_stop_scenario", parallel
        )

    def _run_with_scenario_object(self, scenario_object, cloud_type, action, parallel):
        module = 'krkn.scenario_plugins.node_actions.node_actions_scenario_plugin.'
        scenario_yaml = {
            "node_scenarios": [
                {
                    "cloud_type": cloud_type,
                    "node_name": "node1,node2",
                    "actions": [action],
                    "parallel": parallel,
                }
            ]
        }
        self.mock_lib_telemetry.get_lib_kubernetes.return_value.list_killable_nodes.return_value = [
            "node1", "node2"
        ]
        with patch('builtins.open', mock_open(read_data=yaml.dump(scenario_yaml))), \
                patch(module + 'cerberus'), \
                patch(module + 'node_general', False), \
                patch.object(self.plugin, 'get_node_scenario_object', return_value=scenario_object):
            return self._result_of(lambda: self.plugin.run(
                "test-uuid", "/path/to/scenario.yaml",
                self.mock_lib_telemetry, self.mock_scenario_telemetry
            ))

    def test_run_fails_when_the_ibm_helper_exits_in_parallel(self):
        self.assertEqual(self._run_ibm_stop_of_a_node_missing_from_the_vpc(True), 1)

    def test_run_still_exits_when_the_ibm_helper_exits_in_serial(self):
        """Serial mode is unchanged: the SystemExit leaves run()"""
        result = self._run_ibm_stop_of_a_node_missing_from_the_vpc(False)
        self.assertIsInstance(result, SystemExit)
        self.assertEqual(result.code, 1)

    def _run_stop_kubelet_with_a_failing_node_watch(self, parallel):
        """run() with the real stop_kubelet_scenario, which ignores a failing
        oc command and only raises when the node watch does"""
        scenario_object = general_node_scenarios(Mock(), True, AffectedNodeStatus())
        scenario_object.kubecli.watch_node_status.side_effect = RuntimeError("watch failed")
        with patch('subprocess.run'):
            return self._run_with_scenario_object(
                scenario_object, "generic", "stop_kubelet_scenario", parallel
            )

    def test_run_fails_when_the_kubelet_node_watch_fails_in_parallel(self):
        self.assertEqual(self._run_stop_kubelet_with_a_failing_node_watch(True), 1)

    def test_run_fails_when_the_kubelet_node_watch_fails_in_serial(self):
        self.assertEqual(self._run_stop_kubelet_with_a_failing_node_watch(False), 1)

    @patch('krkn.scenario_plugins.node_actions.node_actions_scenario_plugin.common_node_functions')
    def test_inject_node_scenario_excludes_consecutive_nodes(self, mock_common_funcs):
        """
        Regression test for issue #1058 - node exclusion was skipping nodes
        when consecutive nodes appeared in the exclude list.
        """
        node_scenario = {
            "label_selector": "node-role.kubernetes.io/worker",
            "exclude_label": "node-role.kubernetes.io/infra",
            "instance_count": 4
        }
        action = "node_stop_scenario"
        mock_scenario_object = Mock()
        mock_scenario_object.affected_nodes_status = AffectedNodeStatus()
        mock_scenario_object.affected_nodes_status.affected_nodes = []

        # 4 worker nodes, exclude node-A and node-B (consecutive in list)
        mock_common_funcs.get_node.side_effect = [
            ["node-A", "node-B", "node-C", "node-D"],
            ["node-A", "node-B"]
        ]

        self.plugin.inject_node_scenario(
            action,
            node_scenario,
            mock_scenario_object,
            self.mock_kubecli,
            self.mock_scenario_telemetry
        )

        # only node-C and node-D should be processed
        self.assertEqual(mock_scenario_object.node_stop_scenario.call_count, 2)
        calls = mock_scenario_object.node_stop_scenario.call_args_list
        processed_nodes = [call[0][1] for call in calls]
        self.assertIn("node-C", processed_nodes)
        self.assertIn("node-D", processed_nodes)
        self.assertNotIn("node-A", processed_nodes)
        self.assertNotIn("node-B", processed_nodes)


if __name__ == "__main__":
    unittest.main()
