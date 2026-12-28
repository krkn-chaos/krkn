import datetime
import os
import queue
import tempfile
import unittest
from unittest.mock import Mock, patch

from krkn.health_checks.prometheus_health_check_plugin import PrometheusHealthCheckPlugin
from krkn.summarized_reports.transform import build_chaos_report
from krkn.summarized_reports.transform_html import build_chaos_report_html


class TestPrometheusHealthCheckPlugin(unittest.TestCase):
    def setUp(self):
        self.prometheus = Mock()
        self.start = datetime.datetime(2026, 1, 1)
        self.end = datetime.datetime(2026, 1, 1, 0, 1)
        self.plugin = PrometheusHealthCheckPlugin(
            prometheus=self.prometheus,
            chaos_start_time=self.start,
            chaos_end_time=self.end,
        )

    def test_pre_and_post_use_one_instant_query(self):
        self.prometheus.process_query.return_value = [{"value": [1, "0"]}]
        config = {"enable_alerts": True, "config": [{"expr": "up == 0", "name": "down"}]}

        self.assertTrue(self.plugin.run_once(config, phase="pre")["passed"])
        result = self.plugin.run_once(config, phase="post")
        self.assertTrue(result["passed"])
        self.assertTrue(result["alerts"][0].status)
        self.assertEqual(self.prometheus.process_query.call_count, 2)
        self.prometheus.process_prom_query_in_range.assert_not_called()

    def test_during_uses_one_range_query_for_full_window(self):
        self.prometheus.process_prom_query_in_range.return_value = [{"values": [[1, "0"]]}]
        config = {"enable_alerts": True, "config": [{"expr": "up == 0", "name": "down"}]}

        result = self.plugin.run_once(config, telemetry_queue=queue.Queue(), phase="during")

        self.assertTrue(result["passed"])
        self.prometheus.process_prom_query_in_range.assert_called_once_with(
            "up == 0",
            start_time=self.start.replace(tzinfo=datetime.timezone.utc),
            end_time=self.end.replace(tzinfo=datetime.timezone.utc),
        )
        self.prometheus.process_query.assert_not_called()

    def test_during_normalizes_numeric_timestamps(self):
        self.prometheus.process_prom_query_in_range.return_value = [{"values": [[1, "0"]]}]
        self.plugin.chaos_start_time = 1767225600
        self.plugin.chaos_end_time = 1767225660
        config = {"enable_alerts": True, "config": [{"expr": "up", "name": "up"}]}

        self.plugin.run_once(config, phase="during")

        call = self.prometheus.process_prom_query_in_range.call_args
        self.assertIsInstance(call.kwargs["start_time"], datetime.datetime)
        self.assertIsInstance(call.kwargs["end_time"], datetime.datetime)
        self.assertEqual(call.kwargs["start_time"].timestamp(), 1767225600)

    def test_failed_alert_is_pushed_to_elastic_with_phase(self):
        elastic = Mock()
        self.plugin.elastic = elastic
        self.plugin.run_uuid = "run-1"
        self.plugin.elastic_alerts_index = "alerts"
        self.prometheus.process_query.return_value = [{"value": [1, "1"]}]
        config = {
            "enable_alerts": True,
            "config": [{
                "expr": "up == 0",
                "name": "down",
                "description": "Target is down",
                "severity": "critical",
            }],
        }

        result = self.plugin.run_once(config, phase="post")

        self.assertFalse(result["passed"])
        self.assertEqual(result["alerts"][0].phase, "post")
        self.assertFalse(result["alerts"][0].status)
        elastic.push_alert.assert_called_once()
        pushed_alert = elastic.push_alert.call_args.args[0]
        self.assertEqual(pushed_alert.phase, "post")
        self.assertEqual(elastic.push_alert.call_args.args[1], "alerts")

    def test_warning_alert_is_recorded_but_does_not_fail(self):
        self.prometheus.process_query.return_value = [{"value": [1, "1"]}]
        config = {
            "enable_alerts": True,
            "config": [{"expr": "up == 0", "name": "warning", "severity": "warning"}],
        }

        result = self.plugin.run_once(config, phase="post")

        self.assertTrue(result["passed"])
        self.assertEqual(result["failures"], [])
        self.assertEqual(result["alerts"][0].status, False)

    def test_failed_during_alert_renders_labels_and_value_everywhere(self):
        elastic = Mock()
        self.plugin.elastic = elastic
        self.plugin.run_uuid = "run-1"
        self.plugin.elastic_alerts_index = "alerts"
        self.prometheus.process_prom_query_in_range.return_value = [
            {"metric": {"pod": "etcd-master-0"}, "values": [[1, "0"], [2, "0.025"]]}
        ]
        config = {
            "enable_alerts": True,
            "config": [{
                "expr": "etcd_disk_wal_fsync_duration_seconds > 0.01",
                "description": "10 minutes avg. 99th etcd fsync latency on {{$labels.pod}} higher than 10ms. {{$value}}s",
                "severity": "critical",
            }],
        }

        with patch("krkn.health_checks.prometheus_health_check_plugin.ElasticAlert") as mock_elastic_alert:
            result = self.plugin.run_once(config, phase="during")

        expected = "10 minutes avg. 99th etcd fsync latency on etcd-master-0 higher than 10ms. 0.025s"
        self.assertFalse(result["passed"])
        self.assertEqual(result["alerts"][0].name, expected)
        self.assertEqual(result["alerts"][0].message, expected)
        self.assertEqual(result["failures"][0]["name"], expected)
        self.assertEqual(result["failures"][0]["message"], expected)
        self.assertEqual(mock_elastic_alert.call_args.kwargs["alert"], expected)
        elastic.push_alert.assert_called_once_with(mock_elastic_alert.return_value, "alerts")

        chaos_output = {
            "telemetry": {
                "run_uuid": "run-1",
                "scenarios": [],
                "alerts": [vars(a) for a in result["alerts"]],
            }
        }
        text_report = build_chaos_report(chaos_output)
        with tempfile.TemporaryDirectory() as tmpdir:
            html_path = os.path.join(tmpdir, "report.html")
            build_chaos_report_html(chaos_output, html_path)
            with open(html_path, "r", encoding="utf-8") as fh:
                html_report = fh.read()
        self.assertIn(expected, text_report)
        self.assertIn(expected, html_report)
        self.assertNotIn("{{$labels.", text_report)
        self.assertNotIn("{{$value}}", text_report)
        self.assertNotIn("{{$labels.", html_report)
        self.assertNotIn("{{$value}}", html_report)

    def test_failed_post_instant_alert_renders_labels_and_value(self):
        self.prometheus.process_query.return_value = [
            {"metric": {"node": "worker-1", "job": "kubelet"}, "value": [1, "1"]}
        ]
        config = {
            "enable_alerts": True,
            "config": [{
                "expr": "up == 0",
                "description": "{{$labels.node}}/{{$labels.job}} down ({{$value}})",
                "severity": "warning",
            }],
        }

        result = self.plugin.run_once(config, phase="post")

        self.assertEqual(result["alerts"][0].name, "worker-1/kubelet down (1)")
        self.assertEqual(result["alerts"][0].message, "worker-1/kubelet down (1)")

    def test_explicit_name_is_kept_while_templated_description_is_rendered(self):
        self.prometheus.process_query.return_value = [
            {"metric": {"pod": "api-0"}, "value": [1, "3"]}
        ]
        config = {
            "enable_alerts": True,
            "config": [{
                "name": "api_down",
                "expr": "up == 0",
                "description": "{{$labels.pod}} down count={{$value}}",
                "severity": "critical",
            }],
        }

        result = self.plugin.run_once(config, phase="post")

        self.assertEqual(result["alerts"][0].name, "api_down")
        self.assertEqual(result["alerts"][0].message, "api-0 down count=3")

    def test_passing_alert_keeps_template_unrendered(self):
        self.prometheus.process_prom_query_in_range.return_value = [
            {"metric": {"pod": "etcd-0"}, "values": [[1, "0"]]}
        ]
        template = "Latency on {{$labels.pod}} {{$value}}s"
        config = {
            "enable_alerts": True,
            "config": [{"expr": "latency > 10", "description": template, "severity": "warning"}],
        }

        result = self.plugin.run_once(config, phase="during")

        self.assertTrue(result["passed"])
        self.assertEqual(result["alerts"][0].name, template)
        self.assertEqual(result["alerts"][0].message, template)


if __name__ == "__main__":
    unittest.main()
