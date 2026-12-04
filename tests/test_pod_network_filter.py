#!/usr/bin/env python3

"""
Test suite for PodNetworkFilterModule PID resolution, cleanup re-resolution
and post-cleanup verification (issue #1711).

Usage:
    python -m unittest tests/test_pod_network_filter.py -v
    python -m coverage run -a -m unittest tests/test_pod_network_filter.py -v
"""

import queue
import unittest
from unittest.mock import MagicMock, call, patch

from krkn.scenario_plugins.network_chaos_ng.models import (
    NetworkChaosScenarioType,
    NetworkFilterConfig,
)
from krkn.scenario_plugins.network_chaos_ng.modules.pod_network_filter import (
    PodNetworkFilterModule,
    _RC_MARKER as _RC,
)

MODULE = "krkn.scenario_plugins.network_chaos_ng.modules.pod_network_filter"


def _make_config(**overrides):
    defaults = dict(
        id="pod_network_filter",
        image="quay.io/krkn-chaos/krkn-hub-multiarch:workload-krkn-network-chaos",
        wait_duration=1,
        test_duration=10,
        label_selector="",
        service_account="",
        taints=[],
        namespace="test-ns",
        instance_count=1,
        execution="serial",
        target="target-pod",
        interfaces=[],
        ingress=False,
        egress=True,
        ports=[443],
        protocols=["tcp"],
    )
    defaults.update(overrides)
    return NetworkFilterConfig(**defaults)


def _make_pod_info(node_name="node-1"):
    pod_info = MagicMock()
    pod_info.nodeName = node_name
    return pod_info


class PodFilterTestBase(unittest.TestCase):
    def setUp(self):
        self.mock_kubecli = MagicMock()
        self.mock_kubernetes = MagicMock()
        self.mock_kubecli.get_lib_kubernetes.return_value = self.mock_kubernetes

        self.config = _make_config()
        self.module = PodNetworkFilterModule(self.config, self.mock_kubecli)

        self.mock_kubernetes.check_if_pod_exists.return_value = True
        self.mock_kubernetes.get_pod_info.return_value = _make_pod_info()
        self.mock_kubernetes.get_container_ids.return_value = ["abc123"]
        self.mock_kubernetes.get_pod_pids.return_value = ["1111"]
        self.exec_outputs = {}
        self.mock_kubernetes.exec_cmd_in_pod.side_effect = self._exec

    def _exec(self, cmds, *args, **kwargs):
        """Answers helper-pod commands by kind (filter / netns path / iptables-save)."""
        cmd = cmds[0]
        for key, out in self.exec_outputs.items():
            if key in cmd:
                return out(cmd) if callable(out) else out
        return ""


FILTER = "readlink /proc/$p/ns/net"
NETNS = "/proc/1/root/var/run/netns/*"
SAVE = "iptables-save"
CLEAN = f"{_RC}0\n"


class TestResolveTargetPids(PodFilterTestBase):
    def resolve(self, **kw):
        return self.module._resolve_target_pids(
            "target-pod", "abc123", "helper-pod", "helper-ctr", False, **kw
        )

    def test_host_netns_pids_are_dropped(self):
        self.mock_kubernetes.get_pod_pids.return_value = ["17097", "17099"]
        self.exec_outputs[FILTER] = "net:[2] 17099\n"
        self.assertEqual(self.resolve(), ["17099"])

    def test_one_pid_per_distinct_netns(self):
        self.mock_kubernetes.get_pod_pids.return_value = ["1", "2", "3"]
        self.exec_outputs[FILTER] = "net:[9] 1\nnet:[9] 2\nnet:[9] 3\n"
        self.assertEqual(self.resolve(), ["1"])

    def test_filter_requires_nonempty_pod_netns(self):
        # dead PIDs (empty readlink) must not pass the filter
        self.exec_outputs[FILTER] = ""
        self.exec_outputs[NETNS] = ""
        cmd_holder = []
        with self.assertRaises(Exception):
            self.resolve(pod_ip="10.0.0.1")
        cmd = self.mock_kubernetes.exec_cmd_in_pod.call_args_list[0][0][0][0]
        self.assertIn('[ -n "$n" ]', cmd)

    def test_all_host_pids_never_returned_raw(self):
        # every candidate is in the host netns: no raw-PID fallback
        self.mock_kubernetes.get_pod_pids.return_value = ["17097"]
        self.exec_outputs[FILTER] = ""
        with self.assertRaises(Exception) as ctx:
            self.resolve()
        self.assertIn("impossible to resolve", str(ctx.exception))

    def test_pod_gone_returns_none(self):
        self.mock_kubernetes.check_if_pod_exists.return_value = False
        self.assertIsNone(self.resolve())

    def test_pod_deleted_between_check_and_pids_returns_none(self):
        self.mock_kubernetes.check_if_pod_exists.side_effect = [True, False]
        self.mock_kubernetes.get_pod_pids.side_effect = Exception("target pod gone")
        self.assertIsNone(self.resolve())

    def test_get_pod_pids_error_with_pod_alive_propagates(self):
        self.mock_kubernetes.get_pod_pids.side_effect = Exception("exec failed")
        with self.assertRaises(Exception) as ctx:
            self.resolve()
        self.assertIn("exec failed", str(ctx.exception))

    def test_backoff_falls_back_to_netns_path(self):
        self.mock_kubernetes.get_pod_pids.return_value = None
        self.exec_outputs[NETNS] = "netnspath:/proc/1/root/var/run/netns/abc\n"
        self.assertEqual(
            self.resolve(pod_ip="10.1.2.3"),
            ["netnspath:/proc/1/root/var/run/netns/abc"],
        )

    def test_netns_path_lookup_handles_ipv6(self):
        self.mock_kubernetes.get_pod_pids.return_value = None
        self.exec_outputs[NETNS] = "netnspath:/n/x\n"
        self.resolve(pod_ip="fd01::5")
        cmd = self.mock_kubernetes.exec_cmd_in_pod.call_args[0][0][0]
        self.assertIn("ip addr", cmd)
        self.assertNotIn("-4", cmd)
        self.assertIn("fd01::5", cmd)

    def test_existing_pod_without_resolvable_netns_raises(self):
        # must not be reported as "pod gone"
        self.mock_kubernetes.get_pod_pids.return_value = None
        with self.assertRaises(Exception):
            self.resolve(pod_ip=None)
        with self.assertRaises(Exception):
            self.resolve(pod_ip="10.9.9.9")


class TestVerifyRulesRemoved(PodFilterTestBase):
    def verify(self, pids=("2222",), baseline=None):
        self.module._verify_rules_removed(
            "target-pod", list(pids), "helper-pod", "helper-ctr", False, baseline
        )

    def test_surviving_rules_raise_with_details(self):
        self.exec_outputs[SAVE] = CLEAN + "-A OUTPUT -p tcp --dport 443 -j DROP\n"
        with self.assertRaises(Exception) as ctx:
            self.verify()
        self.assertIn("survived cleanup", str(ctx.exception))
        self.assertIn("-A OUTPUT -p tcp --dport 443 -j DROP", str(ctx.exception))

    def test_clean_namespace_passes(self):
        self.exec_outputs[SAVE] = CLEAN
        self.verify()

    def test_preexisting_rules_are_ignored(self):
        rule = "-A INPUT -s 1.2.3.4 -j DROP"
        self.exec_outputs[SAVE] = CLEAN + rule + "\n"
        self.verify(baseline=[rule])

    def test_extra_copy_of_preexisting_rule_is_flagged(self):
        rule = "-A INPUT -s 1.2.3.4 -j DROP"
        self.exec_outputs[SAVE] = CLEAN + rule + "\n" + rule + "\n"
        with self.assertRaises(Exception):
            self.verify(baseline=[rule])

    def test_failed_inspection_is_not_a_pass(self):
        self.exec_outputs[SAVE] = f"{_RC}1\nsetting locale failed\n"
        with self.assertRaises(Exception) as ctx:
            self.verify()
        self.assertIn("impossible to inspect", str(ctx.exception))

    def test_empty_output_is_not_a_pass(self):
        self.exec_outputs[SAVE] = ""
        with self.assertRaises(Exception):
            self.verify()

    def test_skipped_when_target_gone(self):
        self.module._verify_rules_removed(
            "target-pod", None, "helper-pod", "helper-ctr", False
        )
        self.mock_kubernetes.exec_cmd_in_pod.assert_not_called()

    def test_netns_path_handle_uses_net_equals_form(self):
        self.exec_outputs[SAVE] = CLEAN
        self.verify(pids=("netnspath:/n/x",))
        cmd = self.mock_kubernetes.exec_cmd_in_pod.call_args[0][0][0]
        self.assertIn("nsenter --net=/n/x", cmd)


@patch(f"{MODULE}.setup_network_chaos_ng_scenario")
@patch(f"{MODULE}.generate_namespaced_rules")
@patch(f"{MODULE}.apply_network_rules")
@patch(f"{MODULE}.clean_network_rules_namespaced")
@patch(f"{MODULE}.time.sleep")
class TestRun(PodFilterTestBase):
    def setUp(self):
        super().setUp()
        self.exec_outputs[FILTER] = "net:[7] 1111\n"
        self.exec_outputs[SAVE] = CLEAN

    def prime(self, mock_generate, mock_setup):
        mock_setup.return_value = (["abc123"], ["eth0"])
        mock_generate.return_value = ([], ["rule-apply"])

    def test_restart_uses_fresh_container_id_and_pids(
        self, mock_sleep, mock_clean, mock_apply, mock_generate, mock_setup
    ):
        self.prime(mock_generate, mock_setup)
        self.mock_kubernetes.get_container_ids.side_effect = [["old"], ["new"]]
        self.mock_kubernetes.get_pod_pids.side_effect = [["1111"], ["3333"]]
        self.exec_outputs[FILTER] = lambda cmd: (
            "net:[7] 3333\n" if "3333" in cmd else "net:[7] 1111\n"
        )

        self.module.run("target-pod")

        self.assertEqual(
            [c.kwargs["pod_container_id"] for c in self.mock_kubernetes.get_pod_pids.call_args_list],
            ["old", "new"],
        )
        self.assertEqual(mock_clean.call_args[0][5], ["3333"])
        self.mock_kubernetes.delete_pod.assert_called_once()

    def test_pod_gone_at_cleanup_skips_cleanup(
        self, mock_sleep, mock_clean, mock_apply, mock_generate, mock_setup
    ):
        self.prime(mock_generate, mock_setup)
        self.mock_kubernetes.check_if_pod_exists.side_effect = [True, False]
        self.module.run("target-pod")
        mock_clean.assert_not_called()
        self.mock_kubernetes.delete_pod.assert_called_once()

    def test_unresolvable_netns_at_cleanup_fails_and_deletes_helper(
        self, mock_sleep, mock_clean, mock_apply, mock_generate, mock_setup
    ):
        self.prime(mock_generate, mock_setup)
        self.mock_kubernetes.get_pod_pids.side_effect = [["1111"], None]
        with self.assertRaises(Exception) as ctx:
            self.module.run("target-pod")
        self.assertIn("impossible to resolve", str(ctx.exception))
        mock_clean.assert_not_called()
        self.mock_kubernetes.delete_pod.assert_called_once()

    def test_surviving_rules_fail_run_but_helper_is_deleted(
        self, mock_sleep, mock_clean, mock_apply, mock_generate, mock_setup
    ):
        self.prime(mock_generate, mock_setup)
        outputs = iter([CLEAN, CLEAN + "-A OUTPUT -p tcp --dport 443 -j DROP\n"])
        self.exec_outputs[SAVE] = lambda cmd: next(outputs)
        with self.assertRaises(Exception) as ctx:
            self.module.run("target-pod")
        self.assertIn("survived cleanup", str(ctx.exception))
        self.mock_kubernetes.delete_pod.assert_called_once()

    def test_preexisting_drop_rule_does_not_fail_run(
        self, mock_sleep, mock_clean, mock_apply, mock_generate, mock_setup
    ):
        self.prime(mock_generate, mock_setup)
        self.exec_outputs[SAVE] = CLEAN + "-A INPUT -s 9.9.9.9 -j DROP\n"
        self.module.run("target-pod")
        self.mock_kubernetes.delete_pod.assert_called_once()

    def test_apply_aborts_when_target_missing(
        self, mock_sleep, mock_clean, mock_apply, mock_generate, mock_setup
    ):
        self.prime(mock_generate, mock_setup)
        self.mock_kubernetes.check_if_pod_exists.return_value = False
        with self.assertRaises(Exception):
            self.module.run("target-pod")
        mock_apply.assert_not_called()

    def test_cleanup_failure_goes_to_error_queue_in_parallel(
        self, mock_sleep, mock_clean, mock_apply, mock_generate, mock_setup
    ):
        self.prime(mock_generate, mock_setup)
        self.exec_outputs[SAVE] = f"{_RC}1\nboom\n"
        q = queue.Queue()
        self.module.run("target-pod", q)
        self.assertIn("impossible to inspect", q.get_nowait())


if __name__ == "__main__":
    unittest.main()
