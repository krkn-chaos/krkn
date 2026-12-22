#!/usr/bin/env python3

"""
Tests for NetworkChaosConfig loss handling (#1748)

Usage:
    python -m unittest tests/test_network_chaos_ng_config.py -v
"""

import os
import unittest
from unittest.mock import MagicMock

import yaml

from krkn.scenario_plugins.network_chaos_ng.models import NetworkChaosConfig
from krkn.scenario_plugins.network_chaos_ng.modules.utils_network_chaos import (
    get_build_tc_tree_commands,
)
from krkn.scenario_plugins.network_chaos_ng.network_chaos_factory import (
    NetworkChaosFactory,
)

LOSS_ERROR = "loss must be a number followed without the `%` symbol"
LOSS_RANGE_ERROR = "loss must be between 0 and 100"
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def make_config(loss):
    return NetworkChaosConfig(
        id="pod_network_chaos",
        image="test-image",
        wait_duration=1,
        test_duration=30,
        label_selector="",
        service_account="",
        taints=[],
        namespace="default",
        instance_count=1,
        execution="parallel",
        interfaces=[],
        target="test-pod",
        ingress=True,
        egress=True,
        loss=loss,
    )


class TestNetworkChaosConfigLoss(unittest.TestCase):

    def test_int_loss_is_valid_and_stored_as_string(self):
        config = make_config(10)
        self.assertEqual(config.validate(), [])
        self.assertEqual(config.loss, "10")

    def test_int_zero_loss_is_valid(self):
        config = make_config(0)
        self.assertEqual(config.validate(), [])
        self.assertEqual(config.loss, "0")

    def test_string_loss_is_valid(self):
        config = make_config("10")
        self.assertEqual(config.validate(), [])
        self.assertEqual(config.loss, "10")

    def test_empty_or_missing_loss_is_valid(self):
        for loss in ("", None):
            with self.subTest(loss=loss):
                self.assertEqual(make_config(loss).validate(), [])

    def test_invalid_loss_values_get_the_validation_message(self):
        for loss in ("10%", 0.5, 0.0, True, False, "²", "٣"):
            with self.subTest(loss=loss):
                self.assertIn(LOSS_ERROR, make_config(loss).validate())

    def test_loss_at_the_bounds_is_valid(self):
        for loss in (0, 100, "100"):
            with self.subTest(loss=loss):
                self.assertEqual(make_config(loss).validate(), [])

    def test_loss_above_100_is_rejected(self):
        for loss in (101, 150, "150"):
            with self.subTest(loss=loss):
                self.assertIn(LOSS_RANGE_ERROR, make_config(loss).validate())

    def test_int_loss_builds_tc_command(self):
        config = make_config(10)
        commands = get_build_tc_tree_commands(
            ["eth0"], delay="100ms", loss=config.loss
        )
        self.assertTrue(any("loss 10%" in c for c in commands))

    def test_shipped_kube_examples_build(self):
        for name in ("pod-network-chaos.yml", "node-network-chaos.yml"):
            with self.subTest(scenario=name):
                path = os.path.join(REPO_ROOT, "scenarios", "kube", name)
                with open(path) as file:
                    entries = yaml.safe_load(file)
                for entry in entries:
                    NetworkChaosFactory.get_instance(entry, MagicMock())


if __name__ == "__main__":
    unittest.main()
