import queue
import unittest
from unittest.mock import patch, mock_open
from types import SimpleNamespace

from krkn_lib.gpu import GpuScenarioTelemetry
from krkn_lib.models.telemetry import ScenarioTelemetry

from run_kraken import main


class TestRunKraken(unittest.TestCase):

    @patch('run_kraken.yaml.safe_load')
    @patch('run_kraken.os.path.isfile')
    @patch('builtins.open', new_callable=mock_open)
    def test_main_without_telemetry_config(self, mock_file, mock_isfile, mock_yaml_load):
        """
        Test that main() doesn't crash when config has no telemetry section
        """
        mock_isfile.side_effect = lambda p: p == "/fake/config.yaml"
        mock_yaml_load.return_value = {
            "kraken": {"rollback_versions_directory": "/tmp/krkn-test-rollback"},
            "tunings": {},
            "performance_monitoring": {},
            "elastic": {},
        }

        options = SimpleNamespace(cfg="/fake/config.yaml")
        result = main(options, None)

        self.assertEqual(result, -1)

    def test_blocking_pre_check_exits_before_starting_during_checkers(self):
        """A blocking pre-check must not start continuous health checkers."""
        config = {
            "kraken": {"kubeconfig_path": "/fake/kubeconfig"},
            "tunings": {"iterations": 1},
            "performance_monitoring": {},
            "elastic": {},
            "cerberus": {},
            "telemetry": {},
        }

        class FakeHealthCheckFactory:
            loaded_plugins = {}
            failed_plugins = []

            def __init__(self):
                self.start_all_called = False

            def run_all_once(self, *args, **kwargs):
                return {
                    "passed": False,
                    "failures": [{"message": "unhealthy"}],
                    "details": {},
                    "exit_on_failure": True,
                }

            def start_all(self, *args, **kwargs):
                self.start_all_called = True
                return []

        factory = FakeHealthCheckFactory()
        options = SimpleNamespace(cfg="/fake/config.yaml")

        with patch("run_kraken.os.path.isfile", return_value=True), \
                patch("builtins.open", mock_open()), \
                patch("run_kraken.yaml.safe_load", return_value=config), \
                patch("run_kraken.RollbackConfig.register"), \
                patch("run_kraken.SafeLogger"), \
                patch("run_kraken.KrknKubernetes"), \
                patch("run_kraken.KrknOpenshift") as mock_ocp, \
                patch("run_kraken.KrknTelemetryKubernetes"), \
                patch("run_kraken.KrknTelemetryOpenshift"), \
                patch("run_kraken.ScenarioPluginFactory"), \
                patch("run_kraken.HealthCheckFactory", return_value=factory), \
                patch("run_kraken.collect_health_check_telemetry", return_value=([], [])):
            mock_ocp.return_value.is_openshift.return_value = False
            result = main(options, None)

        self.assertEqual(result, 4)
        self.assertFalse(factory.start_all_called)

    def test_gpu_telemetry_index_is_prepared_before_chaos(self):
        config = {
            "kraken": {
                "kubeconfig_path": "/fake/kubeconfig",
                "rollback_versions_directory": "/fake/rollback",
                "chaos_scenarios": [{"gpu_scenarios": ["gpu.yaml"]}],
                "report_formats": [],
            },
            "tunings": {"iterations": 1},
            "performance_monitoring": {},
            "elastic": {"enable_elastic": True, "telemetry_index": "runs"},
            "cerberus": {},
            "telemetry": {"archive_path": "/fake/archive"},
        }
        options = SimpleNamespace(cfg="/fake/config.yaml")
        with (
            patch.dict("os.environ", {}),
            patch("run_kraken.os.path.isfile", return_value=True),
            patch("builtins.open", mock_open()),
            patch("run_kraken.yaml.safe_load", return_value=config),
            patch("run_kraken.RollbackConfig.register"),
            patch("run_kraken.SafeLogger"),
            patch("run_kraken.KrknKubernetes"),
            patch("run_kraken.KrknOpenshift") as ocp,
            patch("run_kraken.KrknTelemetryKubernetes"),
            patch("run_kraken.KrknTelemetryOpenshift"),
            patch("run_kraken.KrknElastic") as elastic,
            patch("run_kraken.ScenarioPluginFactory") as scenarios,
            patch("run_kraken.HealthCheckFactory") as checks,
            patch("run_kraken.error_collection_handler", create=True) as errors,
        ):
            ocp.return_value.is_openshift.return_value = False
            checks.return_value.run_all_once.return_value = {
                "passed": True, "failures": [], "details": {},
            }
            checks.return_value.start_all.return_value = []
            errors.get_error_logs.return_value = []
            client = elastic.return_value

            def run_scenarios(*_):
                client.prepare_telemetry_index.assert_called_once_with(
                    "runs", require_gpu=True
                )
                scenario = ScenarioTelemetry()
                scenario.gpu = GpuScenarioTelemetry(fault_type="vram-pressure")
                return [], [scenario]

            plugin = scenarios.return_value.create_plugin.return_value
            plugin.run_scenarios.side_effect = run_scenarios
            for setup_error in (None, ValueError("incompatible mapping")):
                with self.subTest(setup_error=setup_error):
                    client.reset_mock()
                    plugin.run_scenarios.reset_mock()
                    client.prepare_telemetry_index.side_effect = setup_error
                    self.assertEqual(main(options, None), 0)
                    plugin.run_scenarios.assert_called_once()
                    if setup_error:
                        client.push_telemetry.assert_not_called()
                    else:
                        client.push_telemetry.assert_called_once()
                        run, index = client.push_telemetry.call_args.args
                        self.assertEqual(index, "runs")
                        self.assertEqual(run.scenarios[0].gpu.fault_type, "vram-pressure")

    def _run_main_with_post_check(
        self,
        post_result,
        failed_scenarios=None,
        continuous_checkers=None,
        during_result=None,
    ):
        config = {
            "kraken": {
                "kubeconfig_path": "/fake/kubeconfig",
                "rollback_versions_directory": "/fake/rollback",
                "chaos_scenarios": (
                    [{"pod_disruption_scenarios": ["pod.yaml"]}]
                    if failed_scenarios is not None
                    else []
                ),
                "report_formats": [],
            },
            "tunings": {"iterations": 1},
            "resiliency": {"resiliency_run_mode": "disabled"},
            "performance_monitoring": (
                {"enable_alerts": True, "prometheus_url": "http://prom:9090"}
                if during_result is not None
                else {}
            ),
            "elastic": {"enable_elastic": True, "telemetry_index": "runs"},
            "cerberus": {},
            "telemetry": {"archive_path": "/fake/archive"},
        }
        options = SimpleNamespace(cfg="/fake/config.yaml")

        def run_all_once(*args, **kwargs):
            check_type = kwargs.get("check_type")
            if check_type == "post":
                return post_result
            if check_type == "during" and during_result is not None:
                return during_result
            return {"passed": True, "failures": [], "details": {}}

        with (
            patch.dict("os.environ", {}),
            patch("run_kraken.os.path.isfile", return_value=True),
            patch("builtins.open", mock_open()),
            patch("run_kraken.yaml.safe_load", return_value=config),
            patch("run_kraken.RollbackConfig.register"),
            patch("run_kraken.SafeLogger"),
            patch("run_kraken.KrknKubernetes"),
            patch("run_kraken.KrknOpenshift") as ocp,
            patch("run_kraken.KrknTelemetryKubernetes"),
            patch("run_kraken.KrknTelemetryOpenshift") as telemetry_ocp,
            patch("run_kraken.KrknPrometheus"),
            patch("run_kraken.KrknElastic") as elastic,
            patch("run_kraken.ScenarioPluginFactory") as scenarios,
            patch("run_kraken.HealthCheckFactory") as checks,
            patch("run_kraken.error_collection_handler", create=True) as errors,
        ):
            ocp.return_value.is_openshift.return_value = True
            telemetry_ocp.return_value.collect_cluster_metadata.side_effect = (
                lambda telemetry: setattr(telemetry, "job_status", True)
            )
            checks.return_value._should_run_at_timing.return_value = (
                during_result is not None
            )
            checks.return_value.run_all_once.side_effect = run_all_once
            checks.return_value.start_all.return_value = continuous_checkers or []
            errors.get_error_logs.return_value = []
            if failed_scenarios is not None:
                plugin = scenarios.return_value.create_plugin.return_value
                plugin.run_scenarios.return_value = (
                    failed_scenarios,
                    [ScenarioTelemetry()],
                )
            result = main(options, None)
            pushed_run = elastic.return_value.push_telemetry.call_args.args[0]
            return result, pushed_run

    def test_blocking_post_check_returns_exit_code_4_and_marks_job_status_false(self):
        post_result = {
            "passed": False,
            "failures": [{"message": "unhealthy"}],
            "details": {},
            "exit_on_failure": True,
        }
        result, telemetry = self._run_main_with_post_check(post_result)
        self.assertEqual(result, 4)
        self.assertFalse(telemetry.job_status)

    def test_non_blocking_post_check_returns_exit_code_0_and_keeps_job_status_true(self):
        post_result = {
            "passed": True,
            "failures": [],
            "details": {
                "health_checks": {
                    "passed": False,
                    "failures": [{"message": "unhealthy"}],
                }
            },
            "exit_on_failure": False,
        }
        result, telemetry = self._run_main_with_post_check(post_result)
        self.assertEqual(result, 0)
        self.assertTrue(telemetry.job_status)

    def test_higher_priority_failures_still_beat_blocking_post_check_exit_code(self):
        post_result = {
            "passed": False,
            "failures": [{"message": "unhealthy"}],
            "details": {},
            "exit_on_failure": True,
        }
        result, telemetry = self._run_main_with_post_check(
            post_result, failed_scenarios=["scenarios/kube/pod.yml"]
        )
        self.assertEqual(result, 1)
        self.assertFalse(telemetry.job_status)

        checker = unittest.mock.Mock(
            spec=["get_return_value", "stop", "increment_iterations"]
        )
        checker.get_return_value.return_value = 3
        worker = unittest.mock.Mock()
        result, telemetry = self._run_main_with_post_check(
            post_result,
            continuous_checkers=[(checker, worker, queue.Queue())],
        )
        self.assertEqual(result, 3)
        self.assertFalse(telemetry.job_status)

        during_result = {
            "passed": False,
            "failures": [{"message": "slo breached"}],
            "details": {},
            "exit_on_failure": True,
        }
        result, telemetry = self._run_main_with_post_check(
            post_result, during_result=during_result
        )
        self.assertEqual(result, 1)
        self.assertFalse(telemetry.job_status)


if __name__ == "__main__":
    unittest.main()
