#!/usr/bin/env python3

"""
Test suite for TimeActionsScenarioPlugin class

Usage:
    python -m coverage run -a -m unittest tests/test_time_actions_scenario_plugin.py -v

Assisted By: Claude Code
"""

import datetime
import unittest
from unittest.mock import MagicMock, patch

from krkn_lib.k8s import KrknKubernetes
from krkn_lib.telemetry.ocp import KrknTelemetryOpenshift

from krkn.scenario_plugins.time_actions.time_actions_scenario_plugin import TimeActionsScenarioPlugin


class TestTimeActionsScenarioPlugin(unittest.TestCase):

    def setUp(self):
        """
        Set up test fixtures for TimeActionsScenarioPlugin
        """
        self.plugin = TimeActionsScenarioPlugin()

    def tearDown(self):
        """Clean up after each test to prevent state leakage"""
        self.plugin = None

    def test_get_scenario_types(self):
        """
        Test get_scenario_types returns correct scenario type
        """
        result = self.plugin.get_scenario_types()

        self.assertEqual(result, ["time_scenarios"])
        self.assertEqual(len(result), 1)

    @patch("krkn.scenario_plugins.time_actions.time_actions_scenario_plugin.logging")
    @patch("builtins.open", side_effect=RuntimeError("disk quota exceeded"))
    def test_exception_variable_bound_in_except_handler(self, mock_open, mock_logging):
        """run() must bind exception variable so logging shows actual error, not NameError"""
        result = self.plugin.run(
            run_uuid="test-uuid",
            scenario="fake_scenario.yaml",
            lib_telemetry=MagicMock(),
            scenario_telemetry=MagicMock(),
        )

        self.assertEqual(result, 1)
        logged_msg = mock_logging.error.call_args[0][0]
        self.assertIn("disk quota exceeded", logged_msg)
        self.assertNotIn("NameError", logged_msg)
    @unittest.mock.patch('builtins.open', create=True)
    @unittest.mock.patch('yaml.safe_load')
    @unittest.mock.patch('logging.error')
    def test_run_exception_handling_with_variable(self, mock_logging_error, mock_yaml, mock_open):
        """
        Test that run() properly captures exception variable and logs it
        This tests the fix for the undefined variable 'e' bug
        """
        # Setup mock to raise exception
        mock_yaml.side_effect = RuntimeError("Test exception message")
        
        mock_lib_telemetry = MagicMock()
        mock_scenario_telemetry = MagicMock()
        
        # Execute the run method
        result = self.plugin.run(
            run_uuid="test-uuid",
            scenario="test_scenario.yaml",
            lib_telemetry=mock_lib_telemetry,
            scenario_telemetry=mock_scenario_telemetry
        )
        
        # Assert failure is returned
        self.assertEqual(result, 1)
        
        # Assert logging.error was called with the exception message
        mock_logging_error.assert_called_once()
        error_call_args = str(mock_logging_error.call_args)
        self.assertIn("Test exception message", error_call_args)
        self.assertIn("TimeActionsScenarioPlugin", error_call_args)

    @unittest.mock.patch('builtins.open', create=True)
    @unittest.mock.patch('yaml.safe_load')
    def test_run_with_skew_time_exception(self, mock_yaml, mock_open):
        """
        Test that run() handles exceptions from skew_time method
        """
        # Setup mock scenario config
        mock_yaml.return_value = {
            "time_scenarios": [
                {
                    "action": "skew_time",
                    "object_type": "node",
                    "object_name": ["test-node"]
                }
            ]
        }
        
        mock_lib_telemetry = MagicMock()
        mock_kubecli = MagicMock()
        mock_lib_telemetry.get_lib_kubernetes.return_value = mock_kubecli
        
        # Make skew_time raise an exception
        with unittest.mock.patch.object(self.plugin, 'skew_time', side_effect=Exception("Skew failed")):
            mock_scenario_telemetry = MagicMock()
                
            # Execute the run method
            result = self.plugin.run(
                run_uuid="test-uuid",
                scenario="test_scenario.yaml",
                    lib_telemetry=mock_lib_telemetry,
                scenario_telemetry=mock_scenario_telemetry
            )
            
            # Assert failure is returned
            self.assertEqual(result, 1)

    @patch('krkn.scenario_plugins.time_actions.time_actions_scenario_plugin.KrknKubernetes')
    def test_exec_with_shell_fallback_detects_persistent_shell_error(self, mock_kubecli_class):
        """Test that exec_with_shell_fallback returns False when both direct and shell execution fail persistently"""
        mock_kubecli = MagicMock()
        mock_kubecli_class.return_value = mock_kubecli
        mock_kubecli.exec_cmd_in_pod.side_effect = Exception("Command failed")
        
        result = self.plugin.exec_with_shell_fallback(
            "test", "test-pod", "default", "test-container", mock_kubecli
        )
        
        self.assertFalse(result)

    @patch('krkn.scenario_plugins.time_actions.time_actions_scenario_plugin.KrknKubernetes')
    def test_exec_with_shell_fallback_fails_after_max_retries(self, mock_kubecli_class):
        """Test that exec_with_shell_fallback returns False after exhausting all retries"""
        mock_kubecli = MagicMock()
        mock_kubecli_class.return_value = mock_kubecli
        mock_kubecli.exec_cmd_in_pod.side_effect = Exception("Command failed")
        
        result = self.plugin.exec_with_shell_fallback(
            "test", "test-pod", "default", "test-container", mock_kubecli, max_retries=2
        )
        
        self.assertFalse(result)

    @patch('krkn.scenario_plugins.time_actions.time_actions_scenario_plugin.KrknKubernetes')
    def test_exec_with_shell_fallback_retries_on_error(self, mock_kubecli_class):
        """Test that exec_with_shell_fallback succeeds after retrying"""
        mock_kubecli = MagicMock()
        mock_kubecli_class.return_value = mock_kubecli
        # First two calls fail, third succeeds
        mock_kubecli.exec_cmd_in_pod.side_effect = [
            Exception("First failure"),
            Exception("Second failure"), 
            "success"
        ]
        
        result = self.plugin.exec_with_shell_fallback(
            "test", "test-pod", "default", "test-container", mock_kubecli, max_retries=3
        )
        
        self.assertEqual(result, "success")

    @patch('krkn.scenario_plugins.time_actions.time_actions_scenario_plugin.time.sleep')
    def test_pod_exec_handles_exceptions(self, mock_sleep):
        """Test that pod_exec catches transient exceptions and retries"""
        mock_kubecli = MagicMock()
        mock_kubecli.exec_cmd_in_pod.side_effect = [Exception("Network error"), "Unauthorized", "success"]

        result = self.plugin.pod_exec("pod", "cmd", "ns", "container", mock_kubecli)

        self.assertEqual(result, "success")
        self.assertEqual(mock_kubecli.exec_cmd_in_pod.call_count, 3)

    @patch('krkn.scenario_plugins.time_actions.time_actions_scenario_plugin.time.sleep')
    def test_pod_exec_returns_false_when_every_attempt_fails(self, mock_sleep):
        """Test that pod_exec reports a command that never ran"""
        mock_kubecli = MagicMock()
        mock_kubecli.exec_cmd_in_pod.side_effect = Exception("(401) Unauthorized")

        self.assertIs(self.plugin.pod_exec("pod", "cmd", "ns", "container", mock_kubecli), False)
        self.assertEqual(mock_kubecli.exec_cmd_in_pod.call_count, 5)

    POD_SCENARIO = {"action": "skew_date", "object_type": "pod", "namespace": "ns", "label_selector": "app=a"}

    @staticmethod
    def _kubecli_with_pods(*pods):
        mock_kubecli = MagicMock()
        mock_kubecli.list_pods.return_value = list(pods)
        mock_kubecli.get_containers_in_pod.return_value = ["app"]
        mock_kubecli.exec_cmd_in_pod.return_value = "Sat Jan  1 00:00:00 UTC 2000"
        return mock_kubecli

    def test_skew_time_sets_the_pod_clock(self):
        """Test that the pod clock is set, not just printed"""
        for action, command in (("skew_date", "date -s 2000-01-01"), ("skew_time", "date -s 01:01:01")):
            mock_kubecli = self._kubecli_with_pods("pod-a")
            scenario = {**self.POD_SCENARIO, "action": action}

            self.assertEqual(self.plugin.skew_time(scenario, mock_kubecli), ("pod", [["pod-a", "ns", "app"]]))
            mock_kubecli.exec_cmd_in_pod.assert_called_once_with(command, "pod-a", "ns", "app")

    def test_skew_time_finds_all_containers_before_skewing(self):
        """Test that no lookup is needed once a clock is wrong, as the API may reject it"""
        mock_kubecli = self._kubecli_with_pods("pod-a", "pod-b")

        self.plugin.skew_time(self.POD_SCENARIO, mock_kubecli)

        calls = [c[0] for c in mock_kubecli.method_calls if c[0] in ("get_containers_in_pod", "exec_cmd_in_pod")]
        self.assertEqual(calls, ["get_containers_in_pod"] * 2 + ["exec_cmd_in_pod"] * 2)

    @patch('krkn.scenario_plugins.time_actions.time_actions_scenario_plugin.time.sleep')
    def test_skew_time_waits_longer_only_after_a_clock_changed(self, mock_sleep):
        """Test that a permanent error on the first pod fails fast"""
        denied = Exception("impossible to determine the shell to run command")

        for responses, attempts in (([denied] * 5, 5), (["Sat Jan  1 00:00:00 UTC 2000"] + [denied] * 30, 31)):
            mock_kubecli = self._kubecli_with_pods("pod-a", "pod-b")
            mock_kubecli.exec_cmd_in_pod.side_effect = responses

            with self.assertRaises(RuntimeError):
                self.plugin.skew_time(self.POD_SCENARIO, mock_kubecli)
            self.assertEqual(mock_kubecli.exec_cmd_in_pod.call_count, attempts)

    def test_skew_time_reports_missing_permission(self):
        """Test that a container without SYS_TIME is reported instead of counted as skewed"""
        mock_kubecli = self._kubecli_with_pods("pod-a")
        mock_kubecli.exec_cmd_in_pod.return_value = (
            "date: cannot set date: Operation not permitted\nSat Jan  1 00:00:00 UTC 2000"
        )

        with self.assertLogs(level="INFO") as logs:
            self.plugin.skew_time(self.POD_SCENARIO, mock_kubecli)

        output = "\n".join(logs.output)
        self.assertIn("SYS_TIME", output)
        self.assertNotIn("Reset date/time on pod", output)

    @patch('krkn.scenario_plugins.time_actions.time_actions_scenario_plugin.time.sleep')
    def test_skew_node_logs_a_command_that_never_ran(self, mock_sleep):
        """Test that a failed node skew is still logged as an error"""
        mock_kubecli = MagicMock()
        mock_kubecli.exec_command_on_node.return_value = "Network time on: no"
        mock_kubecli.exec_cmd_in_pod.side_effect = Exception("(401) Unauthorized")

        with self.assertLogs(level="ERROR") as logs:
            self.plugin.skew_node("test-node", "skew_date", mock_kubecli)

        self.assertIn("failed to execute skew command", logs.output[0])

    @patch('krkn.scenario_plugins.time_actions.time_actions_scenario_plugin.time.sleep')
    @patch('krkn.scenario_plugins.time_actions.time_actions_scenario_plugin.datetime')
    def test_check_date_time_retries_until_the_clock_is_back(self, mock_datetime, mock_sleep):
        """Test that exec errors while the clock recovers are retried"""
        skewed, start, reset, now = (datetime.datetime(year, 1, 1) for year in (2000, 2026, 2027, 2028))

        for object_type, names in (("node", ["test-node"]), ("pod", [["test-pod", "ns", "app"]])):
            with self.subTest(object_type), patch.object(
                self.plugin, "string_to_date", side_effect=lambda output: reset if output == "reset" else skewed
            ):
                mock_datetime.datetime.now.return_value.replace.side_effect = [start] + [now] * 5
                mock_kubecli = MagicMock()
                mock_kubecli.exec_command_on_node.return_value = "skewed"
                mock_kubecli.exec_cmd_in_pod.side_effect = [
                    Exception("(401) Unauthorized"), "skewed", Exception("TLS handshake error"), "reset",
                ]

                self.assertEqual(self.plugin.check_date_time(object_type, names, mock_kubecli), [])
                self.assertEqual(mock_kubecli.exec_cmd_in_pod.call_count, 4)

    @patch('krkn.scenario_plugins.time_actions.time_actions_scenario_plugin.time.sleep')
    def test_check_date_time_fails_if_the_clock_stays_unreachable(self, mock_sleep):
        """Test that a clock that can't be read is a failure, not a reset"""
        for object_type, names in (("node", ["test-node"]), ("pod", [["test-pod", "ns", "app"]])):
            with self.subTest(object_type):
                mock_kubecli = MagicMock()
                mock_kubecli.exec_command_on_node.return_value = "Mon Jan  1 00:00:00 UTC 2001"
                mock_kubecli.exec_cmd_in_pod.side_effect = Exception("(401) Unauthorized")
                with self.assertRaisesRegex(RuntimeError, f"test-{object_type}"):
                    self.plugin.check_date_time(object_type, names, mock_kubecli)


if __name__ == "__main__":
    unittest.main()
