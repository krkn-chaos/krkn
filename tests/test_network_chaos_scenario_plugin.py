#!/usr/bin/env python3

"""
Test suite for NetworkChaosScenarioPlugin class

Usage:
    python -m coverage run -a -m unittest tests/test_network_chaos_scenario_plugin.py -v

Assisted By: Claude Code
"""

import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from krkn_lib.k8s import KrknKubernetes
from krkn_lib.models.telemetry import ScenarioTelemetry
from krkn_lib.telemetry.ocp import KrknTelemetryOpenshift

from krkn.scenario_plugins.network_chaos.network_chaos_scenario_plugin import NetworkChaosScenarioPlugin


class TestNetworkChaosScenarioPlugin(unittest.TestCase):

    def setUp(self):
        """
        Set up test fixtures for NetworkChaosScenarioPlugin
        """
        self.plugin = NetworkChaosScenarioPlugin()

    def test_get_scenario_types(self):
        """
        Test get_scenario_types returns correct scenario type
        """
        result = self.plugin.get_scenario_types()

        self.assertEqual(result, ["network_chaos_scenarios"])
        self.assertEqual(len(result), 1)

    def test_get_job_pods_empty_list_raises_exception(self):
        """
        Test get_job_pods raises descriptive error when no pods match the label selector
        """
        mock_kubecli = MagicMock(spec=KrknKubernetes)
        mock_kubecli.list_pods.return_value = []

        mock_api_response = MagicMock()
        mock_api_response.metadata.labels = {"controller-uid": "test-uid-123"}

        with self.assertRaises(Exception) as context:
            self.plugin.get_job_pods(mock_api_response, mock_kubecli)

        self.assertIn("No pods found matching label selector", str(context.exception))
        self.assertIn("controller-uid=test-uid-123", str(context.exception))

    def test_get_job_pods_returns_first_pod(self):
        """
        Test get_job_pods returns the first pod when pods are found
        """
        mock_kubecli = MagicMock(spec=KrknKubernetes)
        mock_kubecli.list_pods.return_value = ["pod-1", "pod-2"]

        mock_api_response = MagicMock()
        mock_api_response.metadata.labels = {"controller-uid": "test-uid-456"}

        result = self.plugin.get_job_pods(mock_api_response, mock_kubecli)

        self.assertEqual(result, "pod-1")
        mock_kubecli.list_pods.assert_called_once_with(
            label_selector="controller-uid=test-uid-456", namespace="default"
        )

    def _run_with_scenario_yaml(self, content, mock_kubecli, scenario_telemetry):
        mock_telemetry = MagicMock(spec=KrknTelemetryOpenshift)
        mock_telemetry.get_lib_kubernetes.return_value = mock_kubecli
        with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as f:
            f.write(content)
            scenario_path = f.name
        try:
            with patch(
                "krkn.scenario_plugins.network_chaos.network_chaos_scenario_plugin.common_node_functions.get_node_by_name",
                return_value=["worker-1"],
            ), patch.object(
                self.plugin, "verify_interface", return_value=["eth0"]
            ), patch.object(
                self.plugin, "wait_for_job"
            ), patch.object(
                self.plugin, "delete_job"
            ):
                return self.plugin.run(
                    "test-uuid", scenario_path, mock_telemetry, scenario_telemetry
                )
        finally:
            os.unlink(scenario_path)

    def test_run_uses_default_egress_when_omitted(self):
        """
        Test run() passes default egress dict instead of raising KeyError when egress is omitted
        """
        scenario_yaml = (
            "network_chaos:\n"
            "  duration: 30\n"
            "  node_name: worker-1\n"
            "  execution: serial\n"
            "  instance_count: 1\n"
        )
        mock_kubecli = MagicMock(spec=KrknKubernetes)
        mock_kubecli.create_job.return_value = MagicMock()
        telemetry = MagicMock(spec=ScenarioTelemetry)
        telemetry.exit_status = 0

        with patch.object(
            self.plugin, "get_egress_cmd", wraps=self.plugin.get_egress_cmd
        ) as spy_egress_cmd:
            rc = self._run_with_scenario_yaml(scenario_yaml, mock_kubecli, telemetry)

        self.assertEqual(rc, 0)
        self.assertEqual(telemetry.exit_status, 0)
        spy_egress_cmd.assert_called_once_with(
            "serial", ["eth0"], "bandwidth", {"bandwidth": "100mbit"}, duration=30
        )
        mock_kubecli.create_job.assert_called_once()

    def test_run_sets_exit_status_when_create_job_returns_none(self):
        """
        Test run() sets scenario_telemetry.exit_status = 1 when create_job returns None
        """
        scenario_yaml = (
            "network_chaos:\n"
            "  duration: 30\n"
            "  node_name: worker-1\n"
            "  execution: serial\n"
        )
        mock_kubecli = MagicMock(spec=KrknKubernetes)
        mock_kubecli.create_job.return_value = None
        telemetry = MagicMock(spec=ScenarioTelemetry)
        telemetry.exit_status = 0

        rc = self._run_with_scenario_yaml(scenario_yaml, mock_kubecli, telemetry)

        self.assertEqual(rc, 1)
        self.assertEqual(telemetry.exit_status, 1)

    def test_run_sets_exit_status_on_inner_exception(self):
        """
        Test run() sets scenario_telemetry.exit_status = 1 when job execution raises an exception
        """
        scenario_yaml = (
            "network_chaos:\n"
            "  duration: 30\n"
            "  node_name: worker-1\n"
            "  execution: serial\n"
        )
        mock_kubecli = MagicMock(spec=KrknKubernetes)
        mock_kubecli.create_job.side_effect = RuntimeError("job failed")
        telemetry = MagicMock(spec=ScenarioTelemetry)
        telemetry.exit_status = 0

        rc = self._run_with_scenario_yaml(scenario_yaml, mock_kubecli, telemetry)

        self.assertEqual(rc, 1)
        self.assertEqual(telemetry.exit_status, 1)


if __name__ == "__main__":
    unittest.main()
