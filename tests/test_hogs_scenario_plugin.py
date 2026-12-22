#!/usr/bin/env python3

"""
Test suite for HogsScenarioPlugin class

Usage:
    python -m coverage run -a -m unittest tests/test_hogs_scenario_plugin.py -v

Assisted By: Claude Code
"""

import itertools
import queue
import unittest
from unittest.mock import MagicMock, patch

from krkn_lib.k8s import KrknKubernetes
from krkn_lib.models.k8s import NodeResources
from krkn_lib.models.krkn import HogConfig, HogType
from krkn_lib.telemetry.ocp import KrknTelemetryOpenshift

from krkn.scenario_plugins.hogs.hogs_scenario_plugin import HogsScenarioPlugin


class TestHogsScenarioPlugin(unittest.TestCase):

    def setUp(self):
        """
        Set up test fixtures for HogsScenarioPlugin
        """
        self.plugin = HogsScenarioPlugin()

    def test_get_scenario_types(self):
        """
        Test get_scenario_types returns correct scenario type
        """
        result = self.plugin.get_scenario_types()

        self.assertEqual(result, ["hog_scenarios"])
        self.assertEqual(len(result), 1)

    def _stub_config(self):
        config = MagicMock()
        config.type.value = "cpu"
        return config

    def test_run_scenario_drains_all_exceptions(self):
        """Multiple worker failures are aggregated into one exception."""
        q = queue.Queue()
        q.put(Exception("node-a failed"))
        q.put(Exception("node-b failed"))
        with self.assertRaises(Exception) as ctx:
            self.plugin.run_scenario(self._stub_config(), MagicMock(), [], q)
        msg = str(ctx.exception)
        self.assertIn("2 node(s)", msg)
        self.assertIn("node-a failed", msg)
        self.assertIn("node-b failed", msg)
        self.assertTrue(q.empty())

    def test_run_scenario_single_exception(self):
        """A single worker failure propagates in the combined exception."""
        q = queue.Queue()
        q.put(Exception("only failure"))
        with self.assertRaises(Exception) as ctx:
            self.plugin.run_scenario(self._stub_config(), MagicMock(), [], q)
        self.assertIn("only failure", str(ctx.exception))

    def test_run_scenario_no_exception(self):
        """Empty exception queue means run_scenario does not raise."""
        q = queue.Queue()
        # should not raise when queue is empty
        self.plugin.run_scenario(self._stub_config(), MagicMock(), [], q)

    def _run_worker_with_fake_clock(self, duration):
        """Run run_scenario_worker with a fake clock that advances 1 s per
        time.time() call and by the requested amount on time.sleep()."""
        clock = itertools.count(0, 1.0)
        config = HogConfig()
        config.type = HogType.cpu
        config.workers = 1
        config.duration = duration
        lib_k8s = MagicMock()
        lib_k8s.get_node_resources_info.return_value = NodeResources()
        lib_k8s.is_pod_running.return_value = False
        q = queue.Queue()
        module = "krkn.scenario_plugins.hogs.hogs_scenario_plugin.time"
        with patch(f"{module}.sleep",
                   side_effect=lambda s: [next(clock) for _ in range(int(s))]), \
             patch(f"{module}.time", side_effect=lambda: next(clock)):
            self.plugin.run_scenario_worker(config, lib_k8s, "node-1", q)
        return lib_k8s, q

    def test_run_scenario_worker_short_duration_no_zero_division(self):
        """Durations at or below the 3 s warm-up still yield one sample."""
        for duration in (4, 1):
            with self.subTest(duration=duration):
                lib_k8s, q = self._run_worker_with_fake_clock(duration)
                self.assertTrue(
                    q.empty(),
                    f"worker reported an error: {q.queue[0] if not q.empty() else None!r}",
                )
                lib_k8s.delete_pod.assert_called_once()


if __name__ == "__main__":
    unittest.main()
