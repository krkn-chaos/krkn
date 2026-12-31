#!/usr/bin/env python
"""
Tests for krkn.prometheus.collector module.

How to run these tests:

    # Run all tests in this file
    python -m unittest tests.test_prometheus_collector

    # Run all tests with verbose output
    python -m unittest tests.test_prometheus_collector -v

    # Run a specific test class
    python -m unittest tests.test_prometheus_collector.TestSLOPassed
    python -m unittest tests.test_prometheus_collector.TestEvaluateSLOs

    # Run a specific test method
    python -m unittest tests.test_prometheus_collector.TestSLOPassed.test_empty_result_returns_none
    python -m unittest tests.test_prometheus_collector.TestEvaluateSLOs.test_evaluate_single_slo_passing

    # Run with coverage
    python -m coverage run -m unittest tests.test_prometheus_collector
    python -m coverage report -m
"""

import datetime
import unittest
from unittest.mock import Mock, patch, MagicMock
from concurrent.futures import ThreadPoolExecutor

from krkn.prometheus.collector import slo_passed, evaluate_slos, format_prometheus_description


class TestSLOPassed(unittest.TestCase):
    """Test cases for the slo_passed function."""

    def test_empty_result_returns_none(self):
        """Test that an empty result list returns None."""
        result = slo_passed([])
        self.assertIsNone(result)

    def test_result_with_values_all_zero_returns_true(self):
        """Test that all zero values in 'values' returns True."""
        prometheus_result = [
            {
                "values": [
                    [1234567890, "0"],
                    [1234567891, "0"],
                    [1234567892, "0"],
                ]
            }
        ]
        result = slo_passed(prometheus_result)
        self.assertTrue(result)

    def test_result_with_values_containing_nonzero_returns_false(self):
        """Test that any non-zero value in 'values' returns False."""
        prometheus_result = [
            {
                "values": [
                    [1234567890, "0"],
                    [1234567891, "1.5"],  # Non-zero value
                    [1234567892, "0"],
                ]
            }
        ]
        result = slo_passed(prometheus_result)
        self.assertFalse(result)

    def test_result_with_single_value_zero_returns_true(self):
        """Test that a single 'value' field with zero returns True."""
        prometheus_result = [
            {
                "value": [1234567890, "0"]
            }
        ]
        result = slo_passed(prometheus_result)
        self.assertTrue(result)

    def test_result_with_single_value_nonzero_returns_false(self):
        """Test that a single 'value' field with non-zero returns False."""
        prometheus_result = [
            {
                "value": [1234567890, "5.2"]
            }
        ]
        result = slo_passed(prometheus_result)
        self.assertFalse(result)

    def test_result_with_no_samples_returns_none(self):
        """Test that result with no 'values' or 'value' keys returns None."""
        prometheus_result = [
            {
                "metric": {"job": "test"}
            }
        ]
        result = slo_passed(prometheus_result)
        self.assertIsNone(result)

    def test_result_with_invalid_value_type_in_values(self):
        """Test handling of invalid value types in 'values' field."""
        prometheus_result = [
            {
                "values": [
                    [1234567890, "invalid"],  # Will raise ValueError
                    [1234567891, "0"],
                ]
            }
        ]
        # Should continue processing after ValueError and find the zero
        result = slo_passed(prometheus_result)
        self.assertTrue(result)

    def test_result_with_invalid_value_in_single_value_returns_false(self):
        """Test that invalid value type in 'value' field returns False."""
        prometheus_result = [
            {
                "value": [1234567890, "invalid"]
            }
        ]
        result = slo_passed(prometheus_result)
        self.assertFalse(result)

    def test_result_with_none_value_in_values(self):
        """Test handling of None values in 'values' field."""
        prometheus_result = [
            {
                "values": [
                    [1234567890, None],  # Will raise TypeError
                    [1234567891, "0"],
                ]
            }
        ]
        # Should continue processing after TypeError and find the zero
        result = slo_passed(prometheus_result)
        self.assertTrue(result)

    def test_result_with_multiple_series_first_has_nonzero(self):
        """Test that first non-zero value in any series returns False immediately."""
        prometheus_result = [
            {
                "values": [
                    [1234567890, "0"],
                    [1234567891, "2.0"],  # Non-zero in first series
                ]
            },
            {
                "values": [
                    [1234567890, "0"],
                    [1234567891, "0"],
                ]
            }
        ]
        result = slo_passed(prometheus_result)
        self.assertFalse(result)

    def test_result_with_float_zero(self):
        """Test that float zero is handled correctly."""
        prometheus_result = [
            {
                "values": [
                    [1234567890, "0.0"],
                    [1234567891, "0.00"],
                ]
            }
        ]
        result = slo_passed(prometheus_result)
        self.assertTrue(result)

    def test_result_with_scientific_notation(self):
        """Test values in scientific notation."""
        prometheus_result = [
            {
                "values": [
                    [1234567890, "0e0"],
                    [1234567891, "1e-10"],  # Very small but non-zero
                ]
            }
        ]
        result = slo_passed(prometheus_result)
        self.assertFalse(result)


class TestEvaluateSLOs(unittest.TestCase):
    """Test cases for the evaluate_slos function."""

    def setUp(self):
        """Set up test fixtures."""
        self.mock_prom_cli = Mock()
        self.start_time = datetime.datetime(2025, 1, 1, 0, 0, 0)
        self.end_time = datetime.datetime(2025, 1, 1, 1, 0, 0)

    def test_evaluate_single_slo_passing(self):
        """Test evaluation of a single passing SLO."""
        slo_list = [
            {
                "name": "test_slo",
                "expr": "sum(rate(http_requests_total[5m]))"
            }
        ]

        # Mock the Prometheus response with all zeros (passing)
        self.mock_prom_cli.process_prom_query_in_range.return_value = [
            {
                "values": [
                    [1234567890, "0"],
                    [1234567891, "0"],
                ]
            }
        ]

        results = evaluate_slos(
            self.mock_prom_cli,
            slo_list,
            self.start_time,
            self.end_time
        )

        self.assertEqual(results["test_slo"], True)
        self.mock_prom_cli.process_prom_query_in_range.assert_called_once_with(
            "sum(rate(http_requests_total[5m]))",
            start_time=self.start_time,
            end_time=self.end_time,
        )

    def test_evaluate_single_slo_failing(self):
        """Test evaluation of a single failing SLO."""
        slo_list = [
            {
                "name": "test_slo",
                "expr": "sum(rate(errors[5m]))"
            }
        ]

        # Mock the Prometheus response with non-zero value (failing)
        self.mock_prom_cli.process_prom_query_in_range.return_value = [
            {
                "values": [
                    [1234567890, "0"],
                    [1234567891, "5"],  # Non-zero indicates failure
                ]
            }
        ]

        results = evaluate_slos(
            self.mock_prom_cli,
            slo_list,
            self.start_time,
            self.end_time
        )

        self.assertEqual(results["test_slo"], False)

    def test_evaluate_slo_with_no_data_returns_true(self):
        """Test that SLO with no data (None) is treated as passing."""
        slo_list = [
            {
                "name": "test_slo",
                "expr": "absent(metric)"
            }
        ]

        # Mock the Prometheus response with no samples
        self.mock_prom_cli.process_prom_query_in_range.return_value = []

        results = evaluate_slos(
            self.mock_prom_cli,
            slo_list,
            self.start_time,
            self.end_time
        )

        # No data should be treated as passing
        self.assertEqual(results["test_slo"], True)

    def test_evaluate_slo_query_exception_returns_false(self):
        """Test that an exception during query results in False."""
        slo_list = [
            {
                "name": "test_slo",
                "expr": "invalid_query"
            }
        ]

        # Mock the Prometheus client to raise an exception
        self.mock_prom_cli.process_prom_query_in_range.side_effect = Exception("Query failed")

        with patch('krkn.prometheus.collector.logging') as mock_logging:
            results = evaluate_slos(
                self.mock_prom_cli,
                slo_list,
                self.start_time,
                self.end_time
            )

        # Exception should result in False
        self.assertEqual(results["test_slo"], False)
        mock_logging.error.assert_called_once()

    def test_evaluate_multiple_slos(self):
        """Test evaluation of multiple SLOs with mixed results."""
        slo_list = [
            {
                "name": "slo_pass",
                "expr": "query1"
            },
            {
                "name": "slo_fail",
                "expr": "query2"
            },
            {
                "name": "slo_no_data",
                "expr": "query3"
            }
        ]

        # Mock different responses for each query
        def mock_query_side_effect(expr, start_time, end_time):
            if expr == "query1":
                return [{"values": [[1234567890, "0"]]}]
            elif expr == "query2":
                return [{"values": [[1234567890, "1"]]}]
            else:  # query3
                return []

        self.mock_prom_cli.process_prom_query_in_range.side_effect = mock_query_side_effect

        results = evaluate_slos(
            self.mock_prom_cli,
            slo_list,
            self.start_time,
            self.end_time
        )

        self.assertEqual(results["slo_pass"], True)
        self.assertEqual(results["slo_fail"], False)
        self.assertEqual(results["slo_no_data"], True)
        self.assertEqual(len(results), 3)

    def test_evaluate_empty_slo_list(self):
        """Test evaluation with an empty SLO list."""
        slo_list = []

        results = evaluate_slos(
            self.mock_prom_cli,
            slo_list,
            self.start_time,
            self.end_time
        )

        self.assertEqual(results, {})
        self.mock_prom_cli.process_prom_query_in_range.assert_not_called()

    @patch('krkn.prometheus.collector.logging')
    def test_evaluate_slos_logs_info_message(self, mock_logging):
        """Test that evaluation logs an info message with SLO count."""
        slo_list = [
            {"name": "slo1", "expr": "query1"},
            {"name": "slo2", "expr": "query2"},
        ]

        self.mock_prom_cli.process_prom_query_in_range.return_value = [
            {"values": [[1234567890, "0"]]}
        ]

        evaluate_slos(
            self.mock_prom_cli,
            slo_list,
            self.start_time,
            self.end_time
        )

        # Check that info logging was called with the expected message
        mock_logging.info.assert_called_once()
        call_args = mock_logging.info.call_args[0]
        self.assertIn("Evaluating %d SLOs", call_args[0])
        self.assertEqual(call_args[1], 2)

    @patch('krkn.prometheus.collector.logging')
    def test_evaluate_slos_logs_debug_for_no_data(self, mock_logging):
        """Test that no data scenario logs a debug message."""
        slo_list = [
            {"name": "test_slo", "expr": "query"}
        ]

        self.mock_prom_cli.process_prom_query_in_range.return_value = []

        evaluate_slos(
            self.mock_prom_cli,
            slo_list,
            self.start_time,
            self.end_time
        )

        # Check that debug logging was called
        mock_logging.debug.assert_called_once()
        call_args = mock_logging.debug.call_args[0]
        self.assertIn("no data", call_args[0])
        self.assertIn("test_slo", call_args[1])

    def test_evaluate_slos_respects_max_workers(self):
        """Test that max_workers caps to slo count when slo count < max_workers."""
        slo_list = [
            {"name": f"slo_{i}", "expr": f"query_{i}"}
            for i in range(8)
        ]

        self.mock_prom_cli.process_prom_query_in_range.return_value = [
            {"values": [[1234567890, "0"]]}
        ]

        with patch('krkn.prometheus.collector.ThreadPoolExecutor', wraps=ThreadPoolExecutor) as mock_pool:
            evaluate_slos(
                self.mock_prom_cli,
                slo_list,
                self.start_time,
                self.end_time,
                max_workers=25
            )
            # min(8, 25) = 8 — pool should be capped to the SLO count
            mock_pool.assert_called_once_with(max_workers=8)

    def test_evaluate_slos_max_workers_capped_to_slo_count(self):
        """Test that max_workers is capped to the number of SLOs."""
        slo_list = [
            {"name": "slo_1", "expr": "query_1"},
            {"name": "slo_2", "expr": "query_2"},
        ]

        self.mock_prom_cli.process_prom_query_in_range.return_value = [
            {"values": [[1234567890, "0"]]}
        ]

        with patch('krkn.prometheus.collector.ThreadPoolExecutor', wraps=ThreadPoolExecutor) as mock_pool:
            evaluate_slos(
                self.mock_prom_cli,
                slo_list,
                self.start_time,
                self.end_time,
                max_workers=10
            )
            # Should use min(2, 10) = 2 workers
            mock_pool.assert_called_once_with(max_workers=2)

    def test_evaluate_slos_parallel_all_queries_executed(self):
        """Test that all SLOs are evaluated when running in parallel."""
        slo_list = [
            {"name": f"slo_{i}", "expr": f"query_{i}"}
            for i in range(15)
        ]

        self.mock_prom_cli.process_prom_query_in_range.return_value = [
            {"values": [[1234567890, "0"]]}
        ]

        results = evaluate_slos(
            self.mock_prom_cli,
            slo_list,
            self.start_time,
            self.end_time
        )

        self.assertEqual(len(results), 15)
        self.assertEqual(self.mock_prom_cli.process_prom_query_in_range.call_count, 15)
        for i in range(15):
            self.assertTrue(results[f"slo_{i}"])

    def test_evaluate_slos_parallel_mixed_results(self):
        """Test parallel evaluation with mixed pass/fail/error results."""
        slo_list = [
            {"name": "slo_pass", "expr": "pass_query"},
            {"name": "slo_fail", "expr": "fail_query"},
            {"name": "slo_error", "expr": "error_query"},
            {"name": "slo_nodata", "expr": "nodata_query"},
        ]

        def mock_query_side_effect(expr, start_time, end_time):
            if expr == "pass_query":
                return [{"values": [[1234567890, "0"]]}]
            elif expr == "fail_query":
                return [{"values": [[1234567890, "1"]]}]
            elif expr == "error_query":
                raise Exception("Connection timeout")
            else:
                return []

        self.mock_prom_cli.process_prom_query_in_range.side_effect = mock_query_side_effect

        results = evaluate_slos(
            self.mock_prom_cli,
            slo_list,
            self.start_time,
            self.end_time,
            max_workers=4
        )

        self.assertTrue(results["slo_pass"])
        self.assertFalse(results["slo_fail"])
        self.assertFalse(results["slo_error"])
        self.assertTrue(results["slo_nodata"])

    def test_evaluate_slos_exception_isolation(self):
        """Test that one SLO exception doesn't affect others."""
        slo_list = [
            {"name": "slo_before", "expr": "query_before"},
            {"name": "slo_broken", "expr": "query_broken"},
            {"name": "slo_after", "expr": "query_after"},
        ]

        def mock_query_side_effect(expr, start_time, end_time):
            if expr == "query_broken":
                raise RuntimeError("Prometheus unavailable")
            return [{"values": [[1234567890, "0"]]}]

        self.mock_prom_cli.process_prom_query_in_range.side_effect = mock_query_side_effect

        results = evaluate_slos(
            self.mock_prom_cli,
            slo_list,
            self.start_time,
            self.end_time
        )

        self.assertTrue(results["slo_before"])
        self.assertFalse(results["slo_broken"])
        self.assertTrue(results["slo_after"])

    def test_evaluate_slos_single_worker(self):
        """Test that max_workers=1 (sequential fallback) works correctly."""
        slo_list = [
            {"name": "slo_a", "expr": "query_a"},
            {"name": "slo_b", "expr": "query_b"},
            {"name": "slo_c", "expr": "query_c"},
        ]

        def mock_query_side_effect(expr, start_time, end_time):
            if expr == "query_b":
                return [{"values": [[1234567890, "1"]]}]
            return [{"values": [[1234567890, "0"]]}]

        self.mock_prom_cli.process_prom_query_in_range.side_effect = mock_query_side_effect

        with patch('krkn.prometheus.collector.ThreadPoolExecutor', wraps=ThreadPoolExecutor) as mock_pool:
            results = evaluate_slos(
                self.mock_prom_cli,
                slo_list,
                self.start_time,
                self.end_time,
                max_workers=1
            )
            mock_pool.assert_called_once_with(max_workers=1)

        self.assertEqual(len(results), 3)
        self.assertTrue(results["slo_a"])
        self.assertFalse(results["slo_b"])
        self.assertTrue(results["slo_c"])

    def test_evaluate_slos_malformed_slo_dict(self):
        """Test that a SLO dict missing required keys is recorded as failed."""
        slo_list = [
            {"name": "good_slo", "expr": "good_query"},
            {"name": "no_expr_slo"},              # missing "expr"
            {"expr": "orphan_query"},              # missing "name"
            {"name": "another_good", "expr": "another_query"},
        ]

        self.mock_prom_cli.process_prom_query_in_range.return_value = [
            {"values": [[1234567890, "0"]]}
        ]

        results = evaluate_slos(
            self.mock_prom_cli,
            slo_list,
            self.start_time,
            self.end_time
        )

        self.assertTrue(results["good_slo"])
        self.assertTrue(results["another_good"])
        # Malformed SLOs are recorded as failed
        self.assertFalse(results["no_expr_slo"])
        self.assertFalse(results["<unknown>"])

    def test_evaluate_slos_zero_max_workers_clamped_to_one(self):
        """Test that max_workers=0 is clamped to 1 instead of raising ValueError."""
        slo_list = [
            {"name": "slo_1", "expr": "query_1"},
        ]

        self.mock_prom_cli.process_prom_query_in_range.return_value = [
            {"values": [[1234567890, "0"]]}
        ]

        with patch('krkn.prometheus.collector.ThreadPoolExecutor', wraps=ThreadPoolExecutor) as mock_pool:
            results = evaluate_slos(
                self.mock_prom_cli,
                slo_list,
                self.start_time,
                self.end_time,
                max_workers=0
            )
            mock_pool.assert_called_once_with(max_workers=1)

        self.assertEqual(len(results), 1)
        self.assertTrue(results["slo_1"])

    def test_evaluate_slos_negative_max_workers_clamped_to_one(self):
        """Test that negative max_workers is clamped to 1."""
        slo_list = [
            {"name": "slo_a", "expr": "query_a"},
            {"name": "slo_b", "expr": "query_b"},
        ]

        self.mock_prom_cli.process_prom_query_in_range.return_value = [
            {"values": [[1234567890, "0"]]}
        ]

        with patch('krkn.prometheus.collector.ThreadPoolExecutor', wraps=ThreadPoolExecutor) as mock_pool:
            results = evaluate_slos(
                self.mock_prom_cli,
                slo_list,
                self.start_time,
                self.end_time,
                max_workers=-5
            )
            mock_pool.assert_called_once_with(max_workers=1)

        self.assertEqual(len(results), 2)
        self.assertTrue(results["slo_a"])
        self.assertTrue(results["slo_b"])

    def test_evaluate_slos_populates_rendered_names_only_for_failing_templated_slos(self):
        """rendered_names captures formatted descriptions for failing templated SLOs."""
        slo_list = [
            {"name": "{{$labels.pod}} latency {{$value}}s", "expr": "fail_templated"},
            {"name": "{{$labels.pod}} ok {{$value}}", "expr": "pass_templated"},
            {"name": "plain failing slo", "expr": "fail_plain"},
        ]

        def mock_query_side_effect(expr, start_time, end_time):
            if expr == "fail_templated":
                return [{"metric": {"pod": "etcd-0"}, "values": [[1, "0"], [2, "0.025"]]}]
            if expr == "pass_templated":
                return [{"metric": {"pod": "etcd-1"}, "values": [[1, "0"]]}]
            return [{"metric": {"pod": "etcd-2"}, "values": [[1, "1"]]}]

        self.mock_prom_cli.process_prom_query_in_range.side_effect = mock_query_side_effect
        rendered = {}

        results = evaluate_slos(
            self.mock_prom_cli,
            slo_list,
            self.start_time,
            self.end_time,
            rendered_names=rendered,
        )

        self.assertFalse(results["{{$labels.pod}} latency {{$value}}s"])
        self.assertTrue(results["{{$labels.pod}} ok {{$value}}"])
        self.assertFalse(results["plain failing slo"])
        self.assertEqual(
            rendered,
            {"{{$labels.pod}} latency {{$value}}s": "etcd-0 latency 0.025s"},
        )

    def test_evaluate_slos_clears_rendered_name_when_duplicate_slo_later_has_no_rendered_name(self):
        """A later duplicate evaluation with no rendered name must clear any prior display name."""
        dup_name = "openshift apiserver cpu usage increased significantly by {{$value}}%"
        for second_outcome, expected_passed in (("pass", True), ("error", False)):
            with self.subTest(second_outcome=second_outcome):
                slo_list = [
                    {"name": dup_name, "expr": "first_fails"},
                    {"name": dup_name, "expr": second_outcome},
                ]

                def mock_query_side_effect(expr, start_time, end_time):
                    if expr == "first_fails":
                        return [{"metric": {}, "values": [[1, "9.5"]]}]
                    if expr == "error":
                        raise RuntimeError("Prometheus error")
                    return [{"metric": {}, "values": [[1, "0"]]}]

                self.mock_prom_cli.process_prom_query_in_range.side_effect = mock_query_side_effect
                rendered = {}

                results = evaluate_slos(
                    self.mock_prom_cli,
                    slo_list,
                    self.start_time,
                    self.end_time,
                    max_workers=1,
                    rendered_names=rendered,
                )

                self.assertEqual(results[dup_name], expected_passed)
                self.assertEqual(rendered, {})

    def test_evaluate_slos_chunks_long_windows_and_short_circuits(self):
        mock_prom = unittest.mock.MagicMock()
        # 7 days = 604,800s -> 7 chunks of <= 100,000s; fail on chunk 3
        mock_prom.process_prom_query_in_range.side_effect = [
            [],
            [{"metric": {}, "values": [[100, "0"]]}],
            [{"metric": {}, "values": [[200, "1"]]}],
        ]
        slo_list = [{"name": "slo1", "expr": "up == 0"}]
        end = datetime.datetime(2026, 12, 28, 12, 0, 0)
        start = end - datetime.timedelta(days=7)

        results = evaluate_slos(mock_prom, slo_list, start, end)

        self.assertEqual(results, {"slo1": False})
        self.assertEqual(mock_prom.process_prom_query_in_range.call_count, 3)
        calls = mock_prom.process_prom_query_in_range.call_args_list
        self.assertEqual(calls[0].kwargs["start_time"], start)
        for i, call in enumerate(calls):
            self.assertLessEqual(
                (call.kwargs["end_time"] - call.kwargs["start_time"]).total_seconds(),
                100_000,
            )
            if i + 1 < len(calls):
                self.assertEqual(call.kwargs["end_time"], calls[i + 1].kwargs["start_time"])

    def test_evaluate_slos_passing_long_window_queries_all_chunks(self):
        mock_prom = unittest.mock.MagicMock()
        mock_prom.process_prom_query_in_range.return_value = []
        slo_list = [{"name": "slo1", "expr": "up == 0"}]
        end = datetime.datetime(2026, 12, 28, 12, 0, 0)
        start = end - datetime.timedelta(days=7)

        results = evaluate_slos(mock_prom, slo_list, start, end)

        self.assertEqual(results, {"slo1": True})
        self.assertEqual(mock_prom.process_prom_query_in_range.call_count, 7)
        calls = mock_prom.process_prom_query_in_range.call_args_list
        self.assertEqual(calls[0].kwargs["start_time"], start)
        self.assertEqual(calls[-1].kwargs["end_time"], end)
        for i, call in enumerate(calls):
            self.assertLessEqual(
                (call.kwargs["end_time"] - call.kwargs["start_time"]).total_seconds(),
                100_000,
            )
            if i + 1 < len(calls):
                self.assertEqual(call.kwargs["end_time"], calls[i + 1].kwargs["start_time"])

    def test_evaluate_slos_short_window_makes_single_query(self):
        mock_prom = unittest.mock.MagicMock()
        mock_prom.process_prom_query_in_range.return_value = []
        slo_list = [{"name": "slo1", "expr": "up == 0"}]
        end = datetime.datetime(2026, 12, 28, 12, 0, 0)
        start = end - datetime.timedelta(hours=24)

        results = evaluate_slos(mock_prom, slo_list, start, end)

        self.assertEqual(results, {"slo1": True})
        self.assertEqual(mock_prom.process_prom_query_in_range.call_count, 1)
        _, kwargs = mock_prom.process_prom_query_in_range.call_args
        self.assertEqual(kwargs["start_time"], start)
        self.assertEqual(kwargs["end_time"], end)

    def test_evaluate_slos_detects_brief_violation_missed_by_coarse_step(self):
        end = datetime.datetime(2026, 12, 28, 12, 0, 0)
        start = end - datetime.timedelta(days=7)
        # Brief 20s outage at [start+30s, start+50s], strictly between 61s steps (0s, 61s)
        breach_start = start.timestamp() + 30
        breach_end = start.timestamp() + 50

        def fake_range(expr, start_time, end_time, granularity=10):
            ts = start_time.timestamp()
            end_ts = end_time.timestamp()
            values = []
            while ts <= end_ts:
                if breach_start <= ts <= breach_end:
                    values.append([ts, "1"])
                ts += granularity
            return [{"metric": {}, "values": values}] if values else []

        mock_prom = unittest.mock.MagicMock()
        mock_prom.process_prom_query_in_range.side_effect = fake_range

        results = evaluate_slos(mock_prom, [{"name": "slo1", "expr": "up == 0"}], start, end)
        self.assertEqual(results, {"slo1": False})

    def test_evaluate_slos_rejects_mixed_naive_and_aware_datetimes(self):
        mock_prom = unittest.mock.MagicMock()
        start = datetime.datetime(2026, 12, 28, 11, 0, 0, tzinfo=datetime.timezone.utc)
        end = datetime.datetime(2026, 12, 28, 12, 0, 0)

        with self.assertRaises(ValueError):
            evaluate_slos(mock_prom, [{"name": "slo1", "expr": "up == 0"}], start, end)
        mock_prom.process_prom_query_in_range.assert_not_called()

    @unittest.mock.patch("krkn.prometheus.collector.logging")
    def test_evaluate_slos_mixed_empty_and_passing_chunks_skips_no_data_log(self, mock_logging):
        mock_prom = unittest.mock.MagicMock()
        mock_prom.process_prom_query_in_range.side_effect = [
            [],
            [{"metric": {}, "values": [[100, "0"]]}],
        ]
        end = datetime.datetime(2026, 12, 28, 12, 0, 0)
        start = end - datetime.timedelta(hours=31)

        results = evaluate_slos(mock_prom, [{"name": "slo1", "expr": "up == 0"}], start, end)
        self.assertEqual(results, {"slo1": True})
        mock_logging.debug.assert_not_called()

    @unittest.mock.patch("krkn.prometheus.collector.logging")
    def test_evaluate_slos_all_empty_chunks_logs_no_data_once(self, mock_logging):
        mock_prom = unittest.mock.MagicMock()
        mock_prom.process_prom_query_in_range.return_value = []
        end = datetime.datetime(2026, 12, 28, 12, 0, 0)
        start = end - datetime.timedelta(days=7)

        results = evaluate_slos(mock_prom, [{"name": "slo1", "expr": "up == 0"}], start, end)
        self.assertEqual(results, {"slo1": True})
        mock_logging.debug.assert_called_once()

    def test_evaluate_slos_later_chunk_exception_returns_false_and_stops(self):
        mock_prom = unittest.mock.MagicMock()
        mock_prom.process_prom_query_in_range.side_effect = [
            [],
            RuntimeError("prometheus timeout"),
        ]
        end = datetime.datetime(2026, 12, 28, 12, 0, 0)
        start = end - datetime.timedelta(days=7)

        results = evaluate_slos(mock_prom, [{"name": "slo1", "expr": "up == 0"}], start, end)
        self.assertEqual(results, {"slo1": False})
        self.assertEqual(mock_prom.process_prom_query_in_range.call_count, 2)


class TestFormatPrometheusDescription(unittest.TestCase):
    """Test cases for format_prometheus_description."""

    def test_formats_range_query_placeholders(self):
        desc = "10 minutes avg. 99th etcd fsync latency on {{$labels.pod}} higher than 10ms. {{$value}}s"
        result = [{"metric": {"pod": "etcd-master-0"}, "values": [[1700000000, "0.025"]]}]
        self.assertEqual(
            format_prometheus_description(desc, result),
            "10 minutes avg. 99th etcd fsync latency on etcd-master-0 higher than 10ms. 0.025s",
        )

    def test_formats_instant_query_placeholders(self):
        desc = "{{$labels.node}}/{{$labels.job}} down (val={{$value}})"
        result = [{"metric": {"node": "worker-1", "job": "kubelet"}, "value": [1700000000, "1"]}]
        self.assertEqual(
            format_prometheus_description(desc, result),
            "worker-1/kubelet down (val=1)",
        )

    def test_prefers_violating_series_and_nonzero_sample(self):
        desc = "Pod {{$labels.pod}} failed with {{$value}}"
        result = [
            {"metric": {"pod": "etcd-healthy"}, "values": [[1, "0"], [2, "0"]]},
            {"metric": {"pod": "etcd-bad"}, "values": [[1, "0"], [2, "18.5"]]},
        ]
        self.assertEqual(
            format_prometheus_description(desc, result),
            "Pod etcd-bad failed with 18.5",
        )

    def test_leaves_missing_label_placeholder_intact(self):
        desc = "{{$labels.namespace}}/{{$labels.pod}} down {{$value}}"
        result = [{"metric": {"pod": "api-0"}, "value": [1, "1"]}]
        self.assertEqual(
            format_prometheus_description(desc, result),
            "{{$labels.namespace}}/api-0 down 1",
        )

    def test_handles_whitespace_hyphens_and_backslashes(self):
        desc = "Alert {{ $labels.pod-name }} value={{ $value }}"
        result = [{"metric": {"pod-name": "web-1"}, "value": [1, r"1\2"]}]
        self.assertEqual(
            format_prometheus_description(desc, result),
            r"Alert web-1 value=1\2",
        )

    def test_returns_unchanged_without_placeholders_or_data(self):
        plain = "Plain description"
        self.assertEqual(format_prometheus_description(plain, [{"metric": {"pod": "a"}}]), plain)
        templated = "{{$labels.pod}} down"
        self.assertEqual(format_prometheus_description(templated, []), templated)
        self.assertEqual(format_prometheus_description(templated, None), templated)

    def test_fallback_when_no_violating_samples_and_empty_series_first(self):
        desc = "pod={{$labels.pod}} val={{$value}}"
        range_with_leading_empty = [
            {"metric": {"pod": "empty-pod"}, "values": []},
            {"metric": {"pod": "real-pod"}, "values": [[1, "0"]]},
        ]
        self.assertEqual(
            format_prometheus_description(desc, range_with_leading_empty),
            "pod=real-pod val=0",
        )
        instant_zero = [{"metric": {"pod": "ok-pod"}, "value": [1, "0"]}]
        self.assertEqual(format_prometheus_description(desc, instant_zero), "pod=ok-pod val=0")
        metric_only = [{"metric": {"pod": "only-metric"}}]
        self.assertEqual(
            format_prometheus_description(desc, metric_only),
            "pod=only-metric val={{$value}}",
        )

    def test_malformed_payloads_and_non_numeric_samples(self):
        desc = "pod={{$labels.pod}} val={{$value}}"
        for payload in ("not-a-list", ["bad", {}], [{"values": []}]):
            with self.subTest(payload=payload):
                self.assertEqual(format_prometheus_description(desc, payload), desc)

        mixed_samples = [
            "ignored-item",
            {"metric": {"pod": "p1"}, "values": [[1, "bad"], [2, "0"], [3, "5"]]},
        ]
        self.assertEqual(format_prometheus_description(desc, mixed_samples), "pod=p1 val=5")

    def test_does_not_expand_placeholders_inside_label_values(self):
        desc = "pod={{$labels.pod}} a={{$labels.a}} val={{$value}}"
        result = [{
            "metric": {"pod": "bad-{{$value}}", "a": "{{$labels.b}}", "b": "INJECTED"},
            "value": [1, "42"],
        }]
        self.assertEqual(
            format_prometheus_description(desc, result),
            "pod=bad-{{$value}} a={{$labels.b}} val=42",
        )


if __name__ == '__main__':
    unittest.main()
