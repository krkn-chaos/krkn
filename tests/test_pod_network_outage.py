#!/usr/bin/env python3

"""
Test suite for pod network outage plugin

This test suite covers the get_test_pods function in pod_network_outage_plugin
using mocks to avoid needing actual Kubernetes infrastructure.

Test Coverage:
- get_test_pods with exclude_label filters
- get_test_pods with pod_name taking precedence over label filters
- get_test_pods with both pod_name and exclude_label

IMPORTANT: These tests use mocking and do NOT require any Kubernetes cluster.
All Kubernetes API calls are mocked via unittest.mock.

Usage:
    python -m unittest tests/test_pod_network_outage.py -v

    # Run with coverage
    python -m coverage run -a -m unittest tests/test_pod_network_outage.py -v

Assisted By: Claude Code
"""

import unittest
from unittest.mock import MagicMock, patch

from krkn.scenario_plugins.native.pod_network_outage.pod_network_outage_plugin import (
    EgressParams,
    IngressParams,
    check_cookie,
    get_test_pods,
    list_bridges,
    pod_egress_shaping,
    pod_ingress_shaping,
)


class TestPodNetworkOutage(unittest.TestCase):
    def test_check_cookie_does_not_duplicate_chroot(self):
        mock_kubecli = MagicMock()
        mock_kubecli.exec_cmd_in_pod.return_value = "cookie=0x1"
        mock_template = MagicMock()
        mock_template.render.return_value = "metadata:\n  name: test"

        check_cookie("node-1", mock_template, "br-int", 1234, mock_kubecli, "img")

        cmd = mock_kubecli.exec_cmd_in_pod.call_args.args[0]
        self.assertEqual(cmd[0], "/host")
        self.assertEqual(
            mock_kubecli.exec_cmd_in_pod.call_args.kwargs.get("base_command"),
            "chroot",
        )

    def test_check_cookie_raises_instead_of_sys_exit(self):
        mock_kubecli = MagicMock()
        mock_kubecli.exec_cmd_in_pod.return_value = ""
        mock_template = MagicMock()
        mock_template.render.return_value = "metadata:\n  name: test"

        with self.assertRaises(RuntimeError):
            check_cookie("node-1", mock_template, "br-int", 1234, mock_kubecli, "img")

    def test_list_bridges_raises_instead_of_sys_exit(self):
        mock_kubecli = MagicMock()
        mock_kubecli.exec_cmd_in_pod.return_value = ""
        mock_template = MagicMock()
        mock_template.render.return_value = "metadata:\n  name: test"

        with self.assertRaises(RuntimeError):
            list_bridges("node-1", mock_template, mock_kubecli, "img")

    def test_pod_egress_shaping_returns_error_when_network_params_none(self):
        params = EgressParams(namespace="default", pod_name="app-0")

        output_id, _ = pod_egress_shaping(params)

        self.assertEqual(output_id, "error")

    def test_pod_ingress_shaping_returns_error_when_network_params_none(self):
        params = IngressParams(namespace="default", pod_name="app-0")

        output_id, _ = pod_ingress_shaping(params)

        self.assertEqual(output_id, "error")

    def test_list_pods_with_exclude_label(self):
        """Test that get_test_pods passes exclude_label to kubecli.list_pods"""
        mock_kubecli = MagicMock()
        mock_kubecli.list_pods.return_value = ["pod2", "pod3"]

        result = get_test_pods(None, "app=test", "test-namespace", mock_kubecli, "skip=true")

        mock_kubecli.list_pods.assert_called_once_with(
            label_selector="app=test",
            namespace="test-namespace",
            exclude_label="skip=true",
        )
        self.assertEqual(result, ["pod2", "pod3"])

    def test_list_pods_without_exclude_label(self):
        """Test that get_test_pods works without exclude_label"""
        mock_kubecli = MagicMock()
        mock_kubecli.list_pods.return_value = ["pod1", "pod2", "pod3"]

        result = get_test_pods(None, "app=test", "test-namespace", mock_kubecli)

        mock_kubecli.list_pods.assert_called_once_with(
            label_selector="app=test",
            namespace="test-namespace",
            exclude_label=None,
        )
        self.assertEqual(result, ["pod1", "pod2", "pod3"])

    def test_get_test_pods_with_exclude_label(self):
        """Test that get_test_pods passes exclude_label to list_pods correctly"""
        # Create mock kubecli
        mock_kubecli = MagicMock()
        mock_kubecli.list_pods.return_value = ["pod2", "pod3"]

        # Test get_test_pods with exclude_label
        result = get_test_pods(
            None, "app=test", "test-namespace", mock_kubecli, "skip=true"
        )

        # Verify list_pods was called with the correct parameters
        mock_kubecli.list_pods.assert_called_once_with(
            label_selector="app=test",
            namespace="test-namespace",
            exclude_label="skip=true",
        )

        # Verify the result
        self.assertEqual(result, ["pod2", "pod3"])

    def test_get_test_pods_with_pod_name_and_exclude_label(self):
        """Test that get_test_pods prioritizes pod_name over label filters"""
        # Create mock kubecli
        mock_kubecli = MagicMock()
        mock_kubecli.list_pods.return_value = ["pod1", "pod2", "pod3"]

        # Test get_test_pods with both pod_name and exclude_label
        # The pod_name should take precedence
        result = get_test_pods(
            "pod1", "app=test", "test-namespace", mock_kubecli, "skip=true"
        )

        # Verify list_pods was called with the correct parameters
        mock_kubecli.list_pods.assert_called_once_with(
            label_selector="app=test",
            namespace="test-namespace",
            exclude_label="skip=true",
        )

        # Verify the result contains only the specified pod
        self.assertEqual(result, ["pod1"])

    @patch(
        "krkn.scenario_plugins.native.pod_network_outage.pod_network_outage_plugin.delete_jobs"
    )
    @patch(
        "krkn.scenario_plugins.native.pod_network_outage.pod_network_outage_plugin.wait_for_job",
        side_effect=RuntimeError("wait failed"),
    )
    @patch(
        "krkn.scenario_plugins.native.pod_network_outage.pod_network_outage_plugin.apply_net_policy",
        return_value=["egress-job-1"],
    )
    @patch(
        "krkn.scenario_plugins.native.pod_network_outage.pod_network_outage_plugin.check_bridge_interface"
    )
    @patch(
        "krkn.scenario_plugins.native.pod_network_outage.pod_network_outage_plugin.get_test_pods",
        return_value=["app-0"],
    )
    @patch(
        "krkn.scenario_plugins.native.pod_network_outage.pod_network_outage_plugin.get_bridge_name",
        return_value="br-int",
    )
    @patch(
        "krkn.scenario_plugins.native.pod_network_outage.pod_network_outage_plugin.KrknKubernetes"
    )
    def test_pod_egress_shaping_cleans_up_jobs_after_wait_failure(
        self,
        mock_krkn_k8s,
        mock_get_bridge_name,
        mock_get_test_pods,
        mock_check_bridge,
        mock_apply_net_policy,
        mock_wait_for_job,
        mock_delete_jobs,
    ):
        """Test that delete_jobs runs when wait_for_job fails after kubecli is initialized"""
        mock_kubecli = MagicMock()
        mock_pod = MagicMock()
        mock_pod.status.pod_ip = "10.0.0.1"
        mock_pod.spec.node_name = "node-1"
        mock_pod.metadata.labels = {"app": "test"}
        mock_kubecli.read_pod.return_value = mock_pod
        mock_krkn_k8s.return_value = mock_kubecli

        params = EgressParams(
            namespace="default",
            pod_name="app-0",
            network_params={"latency": "100ms"},
            execution_type="parallel",
        )

        output_id, _ = pod_egress_shaping(params)

        self.assertEqual(output_id, "error")
        mock_wait_for_job.assert_called_once()
        mock_delete_jobs.assert_called_once_with(mock_kubecli, ["egress-job-1"])

    @patch(
        "krkn.scenario_plugins.native.pod_network_outage.pod_network_outage_plugin.delete_jobs"
    )
    @patch(
        "krkn.scenario_plugins.native.pod_network_outage.pod_network_outage_plugin.delete_virtual_interfaces"
    )
    @patch(
        "krkn.scenario_plugins.native.pod_network_outage.pod_network_outage_plugin.wait_for_job",
        side_effect=RuntimeError("wait failed"),
    )
    @patch(
        "krkn.scenario_plugins.native.pod_network_outage.pod_network_outage_plugin.apply_ingress_policy",
        return_value=["ingress-job-1"],
    )
    @patch(
        "krkn.scenario_plugins.native.pod_network_outage.pod_network_outage_plugin.check_bridge_interface"
    )
    @patch(
        "krkn.scenario_plugins.native.pod_network_outage.pod_network_outage_plugin.get_test_pods",
        return_value=["app-0"],
    )
    @patch(
        "krkn.scenario_plugins.native.pod_network_outage.pod_network_outage_plugin.get_bridge_name",
        return_value="br-int",
    )
    @patch(
        "krkn.scenario_plugins.native.pod_network_outage.pod_network_outage_plugin.KrknKubernetes"
    )
    def test_pod_ingress_shaping_cleans_up_after_wait_failure(
        self,
        mock_krkn_k8s,
        mock_get_bridge_name,
        mock_get_test_pods,
        mock_check_bridge,
        mock_apply_ingress_policy,
        mock_wait_for_job,
        mock_delete_ifb,
        mock_delete_jobs,
    ):
        """Test that interface and job cleanup run when wait_for_job fails after kubecli is initialized"""
        mock_kubecli = MagicMock()
        mock_pod = MagicMock()
        mock_pod.status.pod_ip = "10.0.0.1"
        mock_pod.spec.node_name = "node-1"
        mock_pod.metadata.labels = {"app": "test"}
        mock_kubecli.read_pod.return_value = mock_pod
        mock_krkn_k8s.return_value = mock_kubecli

        params = IngressParams(
            namespace="default",
            pod_name="app-0",
            network_params={"latency": "100ms"},
            execution_type="parallel",
        )

        output_id, _ = pod_ingress_shaping(params)

        self.assertEqual(output_id, "error")
        mock_wait_for_job.assert_called_once()
        mock_delete_ifb.assert_called_once()
        self.assertEqual(mock_delete_ifb.call_args.args[0], mock_kubecli)
        self.assertEqual(list(mock_delete_ifb.call_args.args[1]), ["node-1"])
        self.assertEqual(mock_delete_ifb.call_args.args[3], params.image)
        mock_delete_jobs.assert_called_once_with(mock_kubecli, ["ingress-job-1"])


if __name__ == "__main__":
    unittest.main()
