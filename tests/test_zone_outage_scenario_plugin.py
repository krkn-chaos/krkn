#!/usr/bin/env python3

"""
Test suite for ZoneOutageScenarioPlugin class

Usage:
    python -m coverage run -a -m unittest \
        tests/test_zone_outage_scenario_plugin.py -v

Assisted By: Claude Code
"""

import base64
import json
import logging
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import MagicMock, patch

import yaml

from krkn.rollback.config import RollbackContent
from krkn.rollback.serialization import Serializer
from krkn.scenario_plugins.zone_outage.zone_outage_scenario_plugin import (
    ZoneOutageScenarioPlugin,
)


class TestZoneOutageScenarioPlugin(unittest.TestCase):

    def setUp(self):
        """
        Set up test fixtures for ZoneOutageScenarioPlugin
        Creates a fresh plugin instance for each test to avoid state pollution
        """
        self.plugin = ZoneOutageScenarioPlugin()

    def tearDown(self):
        """
        Clean up after each test to prevent state leakage between tests
        """
        # Clear any cloud_object that might have been set
        if hasattr(self.plugin, 'cloud_object'):
            delattr(self.plugin, 'cloud_object')
        # Create a completely fresh instance for the next test
        self.plugin = None

    def test_get_scenario_types(self):
        """
        Test get_scenario_types returns correct scenario type
        """
        result = self.plugin.get_scenario_types()

        self.assertEqual(result, ["zone_outages_scenarios"])
        self.assertEqual(len(result), 1)

    @unittest.mock.patch('builtins.open', create=True)
    @unittest.mock.patch('yaml.safe_load')
    @unittest.mock.patch('krkn.scenario_plugins.zone_outage.zone_outage_scenario_plugin.gcp_node_scenarios')
    @unittest.mock.patch('krkn.cerberus.publish_kraken_status')
    def test_run_propagates_node_based_zone_failure(self, mock_cerberus, mock_gcp_scenarios, mock_yaml, mock_open):
        """
        Test that run() properly propagates failure from node_based_zone method
        This tests the fix for the ignored return value bug
        """
        # Setup mock scenario config for GCP
        mock_yaml.return_value = {
            "zone_outage": {
                "cloud_type": "gcp",
                "zone": "us-central1-a",
                "duration": 60,
                "timeout": 180,
                "kube_check": True
            }
        }

        mock_lib_telemetry = MagicMock()
        mock_kubecli = MagicMock()
        mock_lib_telemetry.get_lib_kubernetes.return_value = mock_kubecli

        # Mock GCP scenarios
        mock_gcp_instance = MagicMock()
        mock_affected_nodes_status = MagicMock()
        mock_affected_nodes_status.affected_nodes = []
        mock_gcp_instance.affected_nodes_status = mock_affected_nodes_status
        mock_gcp_scenarios.return_value = mock_gcp_instance

        # Mock node_based_zone to return failure
        with unittest.mock.patch.object(self.plugin, 'node_based_zone', return_value=1):
            mock_scenario_telemetry = MagicMock()
            mock_scenario_telemetry.affected_nodes = []  # Must be a list for .extend()

            # Execute the run method
            result = self.plugin.run(
                run_uuid="test-uuid",
                scenario="test_scenario.yaml",
                lib_telemetry=mock_lib_telemetry,
                scenario_telemetry=mock_scenario_telemetry
            )

            # Assert failure is properly propagated
            self.assertEqual(result, 1)

    @unittest.mock.patch('builtins.open', create=True)
    @unittest.mock.patch('yaml.safe_load')
    @unittest.mock.patch('krkn.scenario_plugins.zone_outage.zone_outage_scenario_plugin.gcp_node_scenarios')
    @unittest.mock.patch('krkn.cerberus.publish_kraken_status')
    def test_run_succeeds_when_node_based_zone_succeeds(self, mock_cerberus, mock_gcp_scenarios, mock_yaml, mock_open):
        """
        Test that run() returns 0 when node_based_zone succeeds
        """
        # Setup mock scenario config for GCP
        mock_yaml.return_value = {
            "zone_outage": {
                "cloud_type": "gcp",
                "zone": "us-central1-a",
                "duration": 60,
                "timeout": 180,
                "kube_check": True
            }
        }

        mock_lib_telemetry = MagicMock()
        mock_kubecli = MagicMock()
        mock_lib_telemetry.get_lib_kubernetes.return_value = mock_kubecli

        # Mock GCP scenarios
        mock_gcp_instance = MagicMock()
        mock_affected_nodes_status = MagicMock()
        mock_affected_nodes_status.affected_nodes = []
        mock_gcp_instance.affected_nodes_status = mock_affected_nodes_status
        mock_gcp_scenarios.return_value = mock_gcp_instance

        # Mock node_based_zone to return success
        with unittest.mock.patch.object(self.plugin, 'node_based_zone', return_value=0):
            mock_scenario_telemetry = MagicMock()
            mock_scenario_telemetry.affected_nodes = []  # Must be a list for .extend()

            # Execute the run method
            result = self.plugin.run(
                run_uuid="test-uuid",
                scenario="test_scenario.yaml",
                lib_telemetry=mock_lib_telemetry,
                scenario_telemetry=mock_scenario_telemetry
            )

            # Assert success
            self.assertEqual(result, 0)

    @unittest.mock.patch('builtins.open', create=True)
    @unittest.mock.patch('yaml.safe_load')
    @unittest.mock.patch('krkn.scenario_plugins.zone_outage.zone_outage_scenario_plugin.AWS')
    @unittest.mock.patch('krkn.cerberus.publish_kraken_status')
    def test_run_aws_network_based_zone(self, mock_cerberus, mock_aws_class, mock_yaml, mock_open):
        """
        Test that run() handles AWS network-based zone outage correctly
        """
        # Setup mock scenario config for AWS
        mock_yaml.return_value = {
            "zone_outage": {
                "cloud_type": "aws",
                "vpc_id": "vpc-12345",
                "subnet_id": ["subnet-1", "subnet-2"],
                "duration": 60
            }
        }
        
        mock_aws_instance = MagicMock()
        mock_aws_class.return_value = mock_aws_instance
        
        # Mock the network_based_zone method to return success
        with unittest.mock.patch.object(self.plugin, 'network_based_zone', return_value=0):
            mock_lib_telemetry = MagicMock()
            mock_scenario_telemetry = MagicMock()
            mock_scenario_telemetry.affected_nodes = []  # Must be a list for .extend()
            
            # Execute the run method
            result = self.plugin.run(
                run_uuid="test-uuid",
                scenario="test_scenario.yaml",
                lib_telemetry=mock_lib_telemetry,
                scenario_telemetry=mock_scenario_telemetry
            )
            
            # Assert success
            self.assertEqual(result, 0)

    @unittest.mock.patch('builtins.open', create=True)
    @unittest.mock.patch('yaml.safe_load')
    @unittest.mock.patch('krkn.scenario_plugins.zone_outage.zone_outage_scenario_plugin.AWS')
    @unittest.mock.patch('krkn.cerberus.publish_kraken_status')
    def test_run_aws_network_based_zone_failure(self, mock_cerberus, mock_aws_class, mock_yaml, mock_open):
        """
        Test that run() properly propagates failure from network_based_zone method
        """
        # Setup mock scenario config for AWS
        mock_yaml.return_value = {
            "zone_outage": {
                "cloud_type": "aws",
                "vpc_id": "vpc-12345",
                "subnet_id": ["subnet-1", "subnet-2"],
                "duration": 60
            }
        }

        mock_aws_instance = MagicMock()
        mock_aws_class.return_value = mock_aws_instance

        # Mock the network_based_zone method to return failure
        with unittest.mock.patch.object(self.plugin, 'network_based_zone', return_value=1):
            mock_lib_telemetry = MagicMock()
            mock_scenario_telemetry = MagicMock()
            mock_scenario_telemetry.affected_nodes = []  # Must be a list for .extend()

            # Execute the run method
            result = self.plugin.run(
                run_uuid="test-uuid",
                scenario="test_scenario.yaml",
                lib_telemetry=mock_lib_telemetry,
                scenario_telemetry=mock_scenario_telemetry
            )

            # Assert failure is properly propagated
            self.assertEqual(result, 1)


class TestRollbackGcpZoneOutage(unittest.TestCase):
    """Tests for the GCP zone outage rollback functionality"""

    @patch(
        "krkn.scenario_plugins.node_actions."
        "gcp_node_scenarios.gcp_node_scenarios"
    )
    def test_rollback_gcp_zone_outage_success(self, mock_gcp_class):
        """
        Test successful rollback starts all stopped nodes
        """
        rollback_data = {
            "nodes": ["node-1", "node-2", "node-3"],
            "timeout": 180,
            "kube_check": True,
        }
        encoded = base64.b64encode(
            json.dumps(rollback_data).encode("utf-8")
        ).decode("utf-8")

        rollback_content = RollbackContent(
            resource_identifier=encoded,
        )

        mock_lib_telemetry = MagicMock()
        mock_kubecli = MagicMock()
        mock_lib_telemetry.get_lib_kubernetes.return_value = mock_kubecli

        mock_cloud_instance = MagicMock()
        mock_gcp_class.return_value = mock_cloud_instance

        ZoneOutageScenarioPlugin.rollback_gcp_zone_outage(
            rollback_content, mock_lib_telemetry
        )

        self.assertEqual(
            mock_cloud_instance.node_start_scenario.call_count, 3
        )
        mock_cloud_instance.node_start_scenario.assert_any_call(
            1, "node-1", 180, None
        )
        mock_cloud_instance.node_start_scenario.assert_any_call(
            1, "node-2", 180, None
        )
        mock_cloud_instance.node_start_scenario.assert_any_call(
            1, "node-3", 180, None
        )

    @patch(
        "krkn.scenario_plugins.node_actions."
        "gcp_node_scenarios.gcp_node_scenarios"
    )
    def test_rollback_gcp_zone_outage_partial_failure(self, mock_gcp_class):
        """
        Test rollback continues when one node fails to start
        """
        rollback_data = {
            "nodes": ["node-1", "node-2"],
            "timeout": 180,
            "kube_check": True,
        }
        encoded = base64.b64encode(
            json.dumps(rollback_data).encode("utf-8")
        ).decode("utf-8")

        rollback_content = RollbackContent(
            resource_identifier=encoded,
        )

        mock_lib_telemetry = MagicMock()
        mock_kubecli = MagicMock()
        mock_lib_telemetry.get_lib_kubernetes.return_value = mock_kubecli

        mock_cloud_instance = MagicMock()
        mock_gcp_class.return_value = mock_cloud_instance
        mock_cloud_instance.node_start_scenario.side_effect = [
            Exception("GCP API error"),
            None,
        ]

        ZoneOutageScenarioPlugin.rollback_gcp_zone_outage(
            rollback_content, mock_lib_telemetry
        )

        self.assertEqual(
            mock_cloud_instance.node_start_scenario.call_count, 2
        )

    def test_rollback_gcp_zone_outage_invalid_data(self):
        """
        Test rollback raises exception for invalid base64 data
        """
        rollback_content = RollbackContent(
            resource_identifier="invalid_base64_data",
        )

        mock_lib_telemetry = MagicMock()

        with self.assertRaises(Exception):
            ZoneOutageScenarioPlugin.rollback_gcp_zone_outage(
                rollback_content, mock_lib_telemetry
            )


class TestZoneOutageRun(unittest.TestCase):
    """Tests for the run method of ZoneOutageScenarioPlugin"""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def _create_scenario_file(self, config=None):
        """Helper to create a temporary scenario YAML file"""
        default_config = {
            "zone_outage": {
                "cloud_type": "gcp",
                "zone": "us-central1-a",
                "duration": 1,
                "timeout": 10,
                "kube_check": True,
            }
        }
        if config:
            default_config["zone_outage"].update(config)
        scenario_file = self.tmp_path / "test_scenario.yaml"
        with open(scenario_file, "w") as f:
            yaml.dump(default_config, f)
        return str(scenario_file)

    def _create_mocks(self):
        """Helper to create mock objects for testing"""
        mock_lib_telemetry = MagicMock()
        mock_lib_kubernetes = MagicMock()
        mock_lib_telemetry.get_lib_kubernetes.return_value = (
            mock_lib_kubernetes
        )
        mock_scenario_telemetry = MagicMock()
        return mock_lib_telemetry, mock_lib_kubernetes, mock_scenario_telemetry

    @patch("time.sleep")
    @patch(
        "krkn.scenario_plugins.zone_outage."
        "zone_outage_scenario_plugin.gcp_node_scenarios"
    )
    def test_run_gcp_success(self, mock_gcp_class, mock_sleep):
        """Test successful GCP zone outage scenario execution"""
        scenario_file = self._create_scenario_file()
        mock_lib_telemetry, mock_lib_kubernetes, mock_scenario_telemetry = (
            self._create_mocks()
        )

        mock_lib_kubernetes.list_killable_nodes.return_value = ["node-1"]
        mock_cloud = MagicMock()
        mock_gcp_class.return_value = mock_cloud

        plugin = ZoneOutageScenarioPlugin()
        result = plugin.run(
            run_uuid=str(uuid.uuid4()),
            scenario=scenario_file,
            lib_telemetry=mock_lib_telemetry,
            scenario_telemetry=mock_scenario_telemetry,
        )

        self.assertEqual(result, 0)
        mock_lib_kubernetes.list_killable_nodes.assert_called_once()
        mock_cloud.node_stop_scenario.assert_called()
        mock_cloud.node_start_scenario.assert_called()

    def test_run_unsupported_cloud_type(self):
        """Test run returns 1 for unsupported cloud type"""
        scenario_file = self._create_scenario_file(
            {"cloud_type": "unsupported"}
        )
        mock_lib_telemetry, mock_lib_kubernetes, mock_scenario_telemetry = (
            self._create_mocks()
        )

        plugin = ZoneOutageScenarioPlugin()
        result = plugin.run(
            run_uuid=str(uuid.uuid4()),
            scenario=scenario_file,
            lib_telemetry=mock_lib_telemetry,
            scenario_telemetry=mock_scenario_telemetry,
        )

        self.assertEqual(result, 1)

    def test_run_gcp_exception(self):
        """Test run handles exceptions gracefully"""
        scenario_file = self._create_scenario_file()
        mock_lib_telemetry, mock_lib_kubernetes, mock_scenario_telemetry = (
            self._create_mocks()
        )

        mock_lib_telemetry.get_lib_kubernetes.side_effect = Exception(
            "Connection error"
        )

        plugin = ZoneOutageScenarioPlugin()
        result = plugin.run(
            run_uuid=str(uuid.uuid4()),
            scenario=scenario_file,
            lib_telemetry=mock_lib_telemetry,
            scenario_telemetry=mock_scenario_telemetry,
        )

        self.assertEqual(result, 1)

    @patch("time.sleep")
    @patch(
        "krkn.scenario_plugins.zone_outage."
        "zone_outage_scenario_plugin.ThreadPool"
    )
    @patch(
        "krkn.scenario_plugins.zone_outage."
        "zone_outage_scenario_plugin.gcp_node_scenarios"
    )
    def test_run_gcp_fails_clearly_when_zone_has_no_nodes(
        self, mock_gcp_class, mock_thread_pool, mock_sleep
    ):
        """Test an empty zone fails with a clear error before any rollback or pool is set up"""
        scenario_file = self._create_scenario_file()
        mock_lib_telemetry, mock_lib_kubernetes, mock_scenario_telemetry = (
            self._create_mocks()
        )
        mock_lib_kubernetes.list_killable_nodes.return_value = []

        plugin = ZoneOutageScenarioPlugin()
        with patch.object(
            plugin.rollback_handler, "set_rollback_callable"
        ) as mock_set_rollback, self.assertLogs(level="ERROR") as logs:
            result = plugin.run(
                run_uuid=str(uuid.uuid4()),
                scenario=scenario_file,
                lib_telemetry=mock_lib_telemetry,
                scenario_telemetry=mock_scenario_telemetry,
            )

        self.assertEqual(result, 1)
        self.assertIn("No killable nodes found in zone us-central1-a", logs.output[0])
        mock_set_rollback.assert_not_called()
        mock_thread_pool.assert_not_called()


class TestAzureZoneOutage(unittest.TestCase):
    """Tests for Azure zone outage functionality and rollback"""

    def setUp(self):
        self.plugin = ZoneOutageScenarioPlugin()
        self.scenario_config = {
            "resource_group": "rg-test",
            "vnet_name": "vnet-test",
            "subnet_name": "subnet-test",
            "duration": 1,
            "location": "centralindia",
        }

    @patch("krkn.scenario_plugins.zone_outage.zone_outage_scenario_plugin.Azure")
    def test_run_dispatches_azure_branch(self, mock_azure_class):
        """Test run() dispatches to network_based_zone_azure for cloud_type azure/az"""
        mock_azure_instance = MagicMock()
        mock_azure_class.return_value = mock_azure_instance

        temp_dir = tempfile.TemporaryDirectory()
        tmp_path = Path(temp_dir.name)
        scenario_file = tmp_path / "azure_scenario.yaml"

        with open(scenario_file, "w") as f:
            yaml.dump({"zone_outage": {"cloud_type": "azure", **self.scenario_config}}, f)

        mock_lib_telemetry = MagicMock()
        mock_scenario_telemetry = MagicMock()

        with patch.object(self.plugin, "network_based_zone_azure", return_value=0) as mock_method:
            result = self.plugin.run("test-uuid", str(scenario_file), mock_lib_telemetry, mock_scenario_telemetry)
            self.assertEqual(result, 0)
            mock_method.assert_called_once()

        temp_dir.cleanup()

    @patch("krkn.scenario_plugins.zone_outage.zone_outage_scenario_plugin.get_random_string", return_value="abcde")
    @patch("time.sleep")
    @patch("krkn.scenario_plugins.zone_outage.zone_outage_scenario_plugin.Azure")
    def test_network_based_zone_azure_success(self, mock_azure_class, mock_sleep, mock_random):
        """Test successful Azure network-based zone outage execution"""
        mock_azure_instance = MagicMock()
        mock_azure_class.return_value = mock_azure_instance
        self.plugin.cloud_object = mock_azure_instance

        mock_azure_instance.get_subnet_nsg.return_value = "nsg-original-id"
        mock_azure_instance.create_subnet_deny_security_group.return_value = "nsg-deny-id"

        with patch.object(
            self.plugin.rollback_handler, "set_rollback_callable", return_value=True
        ) as mock_set_rollback:
            result = self.plugin.network_based_zone_azure(self.scenario_config)

        self.assertEqual(result, 0)
        rollback_content = mock_set_rollback.call_args.args[1]
        # The isolated subnet may host the API server
        self.assertTrue(rollback_content.skip_kubernetes)
        mock_azure_instance.get_subnet_nsg.assert_called_with("rg-test", "vnet-test", "subnet-test")
        mock_azure_instance.create_subnet_deny_security_group.assert_called_with(
            "rg-test", "chaos-zone-deny-subnet-test-abcde", "centralindia"
        )
        self.assertEqual(mock_azure_instance.update_subnet_nsg.call_count, 2)
        mock_azure_instance.update_subnet_nsg.assert_any_call("rg-test", "vnet-test", "subnet-test", "nsg-deny-id")
        mock_azure_instance.update_subnet_nsg.assert_any_call("rg-test", "vnet-test", "subnet-test", "nsg-original-id")
        mock_azure_instance.delete_security_group.assert_called_with("rg-test", "chaos-zone-deny-subnet-test-abcde")

    def test_network_based_zone_azure_nsg_name_length(self):
        """Test the temporary NSG name stays within Azure's 80 character limit"""
        self.plugin.cloud_object = MagicMock()
        self.plugin.cloud_object.get_subnet_nsg.return_value = None
        self.scenario_config["subnet_name"] = "s" * 80

        with patch("time.sleep"), patch.object(
            self.plugin.rollback_handler, "set_rollback_callable", return_value=True
        ):
            self.assertEqual(self.plugin.network_based_zone_azure(self.scenario_config), 0)

        nsg_name = self.plugin.cloud_object.create_subnet_deny_security_group.call_args.args[1]
        self.assertEqual(len(nsg_name), 80)

    def test_network_based_zone_azure_aborts_without_rollback(self):
        """Test the subnet is not isolated when the rollback can't be registered"""
        self.plugin.cloud_object = MagicMock()
        self.plugin.cloud_object.get_subnet_nsg.return_value = None

        with patch.object(
            self.plugin.rollback_handler, "set_rollback_callable", return_value=False
        ):
            result = self.plugin.network_based_zone_azure(self.scenario_config)

        self.assertEqual(result, 1)
        self.plugin.cloud_object.create_subnet_deny_security_group.assert_not_called()
        self.plugin.cloud_object.update_subnet_nsg.assert_not_called()

    @patch("krkn.scenario_plugins.zone_outage.zone_outage_scenario_plugin.Azure")
    def test_network_based_zone_azure_failure(self, mock_azure_class):
        """Test Azure zone outage failure handling"""
        mock_azure_instance = MagicMock()
        mock_azure_class.return_value = mock_azure_instance
        self.plugin.cloud_object = mock_azure_instance

        mock_azure_instance.get_subnet_nsg.return_value = "nsg-original-id"
        mock_azure_instance.create_subnet_deny_security_group.side_effect = Exception("Azure API error")

        result = self.plugin.network_based_zone_azure(self.scenario_config)

        self.assertEqual(result, 1)

    @patch("krkn.scenario_plugins.zone_outage.zone_outage_scenario_plugin.get_random_string", return_value="abcde")
    def test_network_based_zone_azure_cleans_up_after_failure_during_outage(self, mock_random):
        """Test the subnet is restored and the temporary NSG deleted if the outage fails midway"""
        error = Exception("Azure API error")
        cloud = self.plugin.cloud_object = MagicMock()
        cloud.get_subnet_nsg.return_value = "nsg-original-id"
        cloud.create_subnet_deny_security_group.return_value = "nsg-deny-id"

        with patch("time.sleep", side_effect=error), patch.object(
            self.plugin.rollback_handler, "set_rollback_callable", return_value=True
        ):
            self.assertEqual(self.plugin.network_based_zone_azure(self.scenario_config), 1)

        self.assertEqual(
            [call.args[-1] for call in cloud.update_subnet_nsg.call_args_list],
            ["nsg-deny-id", "nsg-original-id"],
        )
        cloud.delete_security_group.assert_called_once_with(
            "rg-test", "chaos-zone-deny-subnet-test-abcde"
        )

    def test_network_based_zone_azure_reports_failed_cleanup(self):
        """Test a cleanup that fails too is reported, so krkn runs the rollback"""
        error = Exception("Azure API error")
        cloud = self.plugin.cloud_object = MagicMock()
        cloud.get_subnet_nsg.return_value = "nsg-original-id"
        cloud.update_subnet_nsg.side_effect = [None, error]

        with patch("time.sleep"), patch.object(
            self.plugin.rollback_handler, "set_rollback_callable", return_value=True
        ):
            self.assertEqual(self.plugin.network_based_zone_azure(self.scenario_config), 1)

        cloud.delete_security_group.assert_not_called()

    @staticmethod
    def _rollback_content():
        rollback_data = {
            "resource_group": "rg-test",
            "vnet_name": "vnet-test",
            "subnet_name": "subnet-test",
            "original_nsg_id": "nsg-original-id",
            "nsg_name": "chaos-zone-deny-subnet-test",
        }
        encoded = base64.b64encode(json.dumps(rollback_data).encode("utf-8")).decode("utf-8")
        return RollbackContent(resource_identifier=encoded, skip_kubernetes=True)

    @patch("krkn.scenario_plugins.node_actions.az_node_scenarios.Azure")
    def test_rollback_azure_zone_outage_success(self, mock_azure_class):
        """Test successful rollback of Azure zone outage"""
        ZoneOutageScenarioPlugin.rollback_azure_zone_outage(self._rollback_content())

        mock_azure = mock_azure_class.return_value
        mock_azure.update_subnet_nsg.assert_called_once_with(
            "rg-test", "vnet-test", "subnet-test", "nsg-original-id"
        )
        mock_azure.delete_security_group.assert_called_once_with("rg-test", "chaos-zone-deny-subnet-test")

    @patch("krkn.scenario_plugins.node_actions.az_node_scenarios.Azure")
    def test_rollback_azure_zone_outage_is_self_contained(self, mock_azure_class):
        """Test the rollback runs with only the names the rollback file provides"""
        name, code = Serializer("zone_outages_scenarios")._parse_rollback_callable_code(
            ZoneOutageScenarioPlugin.rollback_azure_zone_outage
        )
        namespace = {
            "logging": logging,
            "RollbackContent": RollbackContent,
            "KrknTelemetryOpenshift": MagicMock,
        }
        exec(code, namespace)  # nosec - executes this repository's own source

        namespace[name](self._rollback_content())

        mock_azure_class.return_value.update_subnet_nsg.assert_called_once()

    @patch("krkn.scenario_plugins.node_actions.az_node_scenarios.Azure")
    def test_rollback_azure_zone_outage_restore_failure(self, mock_azure_class):
        """Test a failed restore is raised and the NSG in use is not deleted"""
        mock_azure = mock_azure_class.return_value
        mock_azure.update_subnet_nsg.side_effect = Exception("Azure API error")

        with self.assertRaises(Exception):
            ZoneOutageScenarioPlugin.rollback_azure_zone_outage(self._rollback_content())

        mock_azure.delete_security_group.assert_not_called()

    @patch("krkn.scenario_plugins.node_actions.az_node_scenarios.Azure")
    def test_rollback_azure_zone_outage_delete_failure(self, mock_azure_class):
        """Test a failed delete is raised, so the rollback file is kept for a retry"""
        mock_azure = mock_azure_class.return_value
        mock_azure.delete_security_group.side_effect = Exception("Azure API error")

        with self.assertRaises(Exception):
            ZoneOutageScenarioPlugin.rollback_azure_zone_outage(self._rollback_content())

        mock_azure.update_subnet_nsg.assert_called_once()


if __name__ == "__main__":
    unittest.main()
