#!/usr/bin/env python3

"""
Test suite for PodNetworkFilterModule: PID/netns resolution, guaranteed
cleanup, exact rule removal, pod-identity checks and post-cleanup
verification (issues #1711, #1712).

The helper-pod shell is simulated by FakeNode, an in-memory model of the
node's network namespaces and iptables chains, so the tests assert on the
resulting state (rules left in which namespace, helper pod left or not)
rather than on command strings.

Usage:
    python -m unittest tests/test_pod_network_filter.py -v
    python -m coverage run -a -m unittest tests/test_pod_network_filter.py -v
"""

import queue
import re
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from krkn.scenario_plugins.network_chaos_ng.models import NetworkFilterConfig
from krkn.scenario_plugins.network_chaos_ng.modules.pod_network_filter import (
    RC_MARKER,
    PodNetworkFilterModule,
)
from krkn.scenario_plugins.network_chaos_ng.modules.utils_network_filter import (
    insert_to_delete_rule,
    netns_id_cmd,
    parse_netns_id,
)

MODULE = "krkn.scenario_plugins.network_chaos_ng.modules.pod_network_filter"
HOST_NS = "net:[1]"
TARGET = "target-pod"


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
        target=TARGET,
        interfaces=[],
        ingress=False,
        egress=True,
        ports=[443],
        protocols=["tcp"],
    )
    defaults.update(overrides)
    return NetworkFilterConfig(**defaults)


class FakeNode:
    """In-memory node: network namespaces, PIDs, iptables chains, one target pod."""

    def __init__(self):
        self.netns = {}  # ns id -> {"ips", "path", "chains"}
        self.pid_ns = {}  # pid -> ns id
        self.pods = set()  # helper pods that exist
        self.pod = None  # current target pod
        self.target_pids = []  # what get_pod_pids returns
        self.container_ids = ["cid-1"]
        self.inserts = 0
        self.fail_insert_at = None  # 1-based insertion that raises
        self.ignore_deletes = False
        self.broken_save = False
        self._next_ns = 100
        self._next_pid = 5000
        self._next_ts = 1
        self.add_ns(HOST_NS, "/proc/1/root/var/run/netns/host-never", ["192.168.0.1"])
        self.pid_ns["1"] = HOST_NS
        self.pid_ns["900"] = HOST_NS  # conmon-like supervisor
        self.create_pod()

    # ---- world building -------------------------------------------------
    def add_ns(self, ns_id, path, ips):
        self.netns[ns_id] = {
            "ips": list(ips),
            "path": path,
            "chains": {"INPUT": [], "OUTPUT": []},
        }

    def create_pod(self, node="node-1", ip=None, existing_rules=()):
        self._next_ns += 1
        self._next_pid += 1
        self._next_ts += 1
        ns_id = f"net:[{self._next_ns}]"
        ip = ip or f"10.0.0.{self._next_ns}"
        self.add_ns(ns_id, f"/proc/1/root/var/run/netns/{self._next_ns}", [ip])
        for chain, spec in existing_rules:
            self.netns[ns_id]["chains"][chain].append(spec)
        pid = str(self._next_pid)
        self.pid_ns[pid] = ns_id
        self.pod = SimpleNamespace(
            nodeName=node,
            podIP=ip,
            creation_timestamp=f"ts-{self._next_ts}",
            ns_id=ns_id,
        )
        self.target_pids = ["900", pid]  # supervisor first, as in real life
        return ns_id, pid

    def restart_container(self):
        """Same pod, same netns, new container process and id."""
        self._next_pid += 1
        for pid in self.target_pids:
            if self.pid_ns.get(pid) == self.pod.ns_id:
                del self.pid_ns[pid]
        pid = str(self._next_pid)
        self.pid_ns[pid] = self.pod.ns_id
        self.target_pids = ["900", pid]
        self.container_ids = [f"cid-{pid}"]

    def container_in_backoff(self):
        for pid in list(self.pid_ns):
            if self.pid_ns[pid] == self.pod.ns_id:
                del self.pid_ns[pid]
        self.target_pids = []

    def delete_pod_instance(self):
        self.pod = None
        self.target_pids = []

    def chain(self, ns_id, name):
        return self.netns[ns_id]["chains"][name]

    # ---- fake KrknKubernetes ---------------------------------------------
    def kubernetes(self):
        k = MagicMock()
        k.get_pod_info.side_effect = lambda name, ns="default": self.pod
        k.check_if_pod_exists.side_effect = lambda name, ns="default": (
            name in self.pods or (name == TARGET and self.pod is not None)
        )
        k.get_container_ids.side_effect = lambda *a, **kw: list(self.container_ids)
        k.get_pod_pids.side_effect = self._get_pod_pids
        k.delete_pod.side_effect = lambda name, ns="default": self.pods.discard(name)
        k.exec_cmd_in_pod.side_effect = self._exec
        return k

    def _get_pod_pids(self, **kwargs):
        if self.pod is None:
            raise Exception("target pod gone")
        return list(self.target_pids) or None

    def _ns_of_spec(self, pid, path):
        if pid is not None:
            return self.pid_ns.get(pid)
        for ns_id, ns in self.netns.items():
            if ns["path"] == path:
                return ns_id
        return None

    def _exec(self, cmds, *args, **kwargs):
        cmd = cmds[0]

        if "readlink /proc/$p/ns/net" in cmd:  # host-netns PID filter
            pids = re.search(r"for p in (.*?); do", cmd).group(1).split()
            out = []
            for pid in pids:
                ns_id = self.pid_ns.get(pid)
                if ns_id and ns_id != HOST_NS:
                    out.append(f"{ns_id} {pid}")
            return "\n".join(out)

        if "/proc/1/root/var/run/netns/*" in cmd:  # netns path lookup by pod IP
            ip = re.search(r'grep -qF " (.*?)/"', cmd).group(1)
            # the host netns is bind-mounted in that directory too; only a
            # lookup that excludes it by inode may skip it
            excludes_host = "stat -L -c %i /proc/1/ns/net" in cmd
            for ns_id, ns in self.netns.items():
                if ns_id == HOST_NS and excludes_host:
                    continue
                if ip in ns["ips"]:
                    return f"netnspath:{ns['path']}"
            return ""

        m = re.search(r"readlink /proc/(\d+)/ns/net", cmd)
        if m:  # netns identity of a PID
            return self.pid_ns.get(m.group(1), "")
        m = re.search(r'stat -L -c %i "(.*?)"', cmd)
        if m:  # netns identity of a path
            ns_id = self._ns_of_spec(None, m.group(1))
            return ns_id or ""

        m = re.search(
            r"nsenter (?:--target (\d+) --net|--net=(\S+)) -- (.*)", cmd, re.S
        )
        if not m:
            return ""
        ns_id = self._ns_of_spec(m.group(1), m.group(2))
        inner = m.group(3)

        if inner.startswith("iptables-save"):
            if ns_id is None or self.broken_save:
                return f"{RC_MARKER}1\nnsenter: cannot open: No such file\n"
            lines = [
                f"-A {chain} {spec}"
                for chain in ("INPUT", "OUTPUT")
                for spec in self.chain(ns_id, chain)
                if spec.endswith("-j DROP")
            ]
            return "\n".join([f"{RC_MARKER}0"] + lines)

        if ns_id is None:  # namespace gone: nsenter fails, output is text
            return "nsenter: cannot open: No such file or directory"

        ins = re.match(r"iptables -I (INPUT|OUTPUT) 1 (.*)", inner)
        if ins:
            self.inserts += 1
            if self.fail_insert_at == self.inserts:
                raise RuntimeError("exec failed")
            self.chain(ns_id, ins.group(1)).insert(0, ins.group(2))
            return ""

        dele = re.match(r"iptables -D (INPUT|OUTPUT) (.*)", inner)
        if dele:
            if self.ignore_deletes:
                return ""
            chain = self.chain(ns_id, dele.group(1))
            arg = dele.group(2).strip()
            if arg.isdigit():
                if chain:
                    chain.pop(int(arg) - 1)
                    return ""
            elif arg in chain:
                chain.remove(arg)
                return ""
            return "iptables: Bad rule (does a matching rule exist in that chain?)."
        return ""


OUR_RULE = "-p tcp --dport 443 -m state --state NEW,RELATED,ESTABLISHED -j DROP"
OTHER_RULE = "-s 9.9.9.9 -j DROP"


@patch(f"{MODULE}.time.sleep")
@patch(f"{MODULE}.setup_network_chaos_ng_scenario")
class TestRun(unittest.TestCase):
    def setUp(self):
        self.node = FakeNode()
        self.kubecli = MagicMock()
        self.kubecli.get_lib_kubernetes.return_value = self.node.kubernetes()
        self.sleep_hook = lambda: None

    def module(self, **cfg):
        return PodNetworkFilterModule(_make_config(**cfg), self.kubecli)

    def go(self, mock_setup, mock_sleep, interfaces=("eth0",), queue_=None, **cfg):
        def setup(*args, **kwargs):
            self.node.pods.add(args[2])  # helper pod name
            return ["cid-1"], list(interfaces)

        mock_setup.side_effect = setup
        mock_sleep.side_effect = lambda *_: self.sleep_hook()
        self.module(**cfg).run(TARGET, queue_)

    def pod_chain(self, name="OUTPUT"):
        return self.node.chain(self.node.pod.ns_id, name)

    def assert_host_untouched(self):
        self.assertEqual(self.node.chain(HOST_NS, "OUTPUT"), [])
        self.assertEqual(self.node.chain(HOST_NS, "INPUT"), [])

    def assert_no_helper_left(self):
        self.assertEqual(self.node.pods, set())

    # ---- happy path / host namespace ---------------------------------------
    def test_rules_applied_in_pod_netns_only_and_removed(self, setup, sleep):
        seen = []
        self.sleep_hook = lambda: seen.append(list(self.pod_chain()))
        self.go(setup, sleep)
        self.assertEqual(seen, [[OUR_RULE]])  # applied during the window
        self.assertEqual(self.pod_chain(), [])
        self.assert_host_untouched()
        self.assert_no_helper_left()

    def test_host_netns_supervisor_never_receives_rules(self, setup, sleep):
        applied_in_host = []
        self.sleep_hook = lambda: applied_in_host.extend(
            self.node.chain(HOST_NS, "OUTPUT")
        )
        self.go(setup, sleep)
        self.assertEqual(applied_in_host, [])

    def test_hostnetwork_target_fails_closed_without_leaks(self, setup, sleep):
        # every candidate PID lives in the host netns (hostNetwork pod)
        self.node.pid_ns[self.node.target_pids[1]] = HOST_NS
        self.node.pod.podIP = "192.168.0.1"  # hostNetwork: pod IP is the node IP
        with self.assertRaisesRegex(Exception, "impossible to resolve"):
            self.go(setup, sleep)
        self.assert_host_untouched()
        self.assertEqual(self.node.inserts, 0)
        self.assert_no_helper_left()

    def test_ports_empty_never_reaches_host_netns(self, setup, sleep):
        self.go(setup, sleep, ports=[])
        self.assert_host_untouched()
        self.assertEqual(self.pod_chain(), [])

    # ---- failures before / during apply -----------------------------------
    def test_failed_baseline_inspection_deletes_helper(self, setup, sleep):
        self.node.broken_save = True
        with self.assertRaisesRegex(Exception, "impossible to inspect"):
            self.go(setup, sleep)
        self.assertEqual(self.node.inserts, 0)
        self.assert_no_helper_left()

    def test_unreadable_netns_identity_refuses_to_apply(self, setup, sleep):
        # a namespace whose identity cannot be recorded cannot be safely cleaned
        with patch.object(
            PodNetworkFilterModule, "_netns_ids", return_value=[""]
        ):
            with self.assertRaisesRegex(Exception, "identity"):
                self.go(setup, sleep)
        self.assertEqual(self.node.inserts, 0)
        self.assert_no_helper_left()

    def test_no_interface_found_deletes_helper(self, setup, sleep):
        self.go(setup, sleep, interfaces=())
        self.assertEqual(self.node.inserts, 0)
        self.assert_no_helper_left()

    def test_setup_failure_deletes_helper_that_was_deployed(self, setup, sleep):
        def failing_setup(*args, **kwargs):
            self.node.pods.add(args[2])
            raise Exception("interface detection failed")

        setup.side_effect = failing_setup
        with self.assertRaisesRegex(Exception, "interface detection failed"):
            self.module().run(TARGET)
        self.assert_no_helper_left()

    def test_setup_failure_before_deploy_does_not_error_on_delete(self, setup, sleep):
        setup.side_effect = Exception("deploy failed")
        with self.assertRaisesRegex(Exception, "deploy failed"):
            self.module().run(TARGET)
        self.node.kubernetes()  # untouched world
        self.kubecli.get_lib_kubernetes().delete_pod.assert_not_called()

    def test_partial_apply_removes_rules_already_inserted(self, setup, sleep):
        self.pod_chain("OUTPUT").append(OTHER_RULE)  # pre-existing, must survive
        self.node.fail_insert_at = 2
        with self.assertRaisesRegex(Exception, "exec failed"):
            self.go(setup, sleep, ports=[443, 80])
        self.assertEqual(self.pod_chain(), [OTHER_RULE])
        self.assert_no_helper_left()

    def test_apply_error_and_cleanup_error_are_both_reported(self, setup, sleep):
        self.node.fail_insert_at = 2
        self.node.ignore_deletes = True  # cleanup cannot remove rule 1
        with self.assertRaises(Exception) as ctx:
            self.go(setup, sleep, ports=[443, 80])
        self.assertIn("exec failed", str(ctx.exception))
        self.assertIn("survived cleanup", str(ctx.exception))
        self.assert_no_helper_left()

    def test_interrupt_during_window_still_cleans_up(self, setup, sleep):
        def interrupt():
            raise KeyboardInterrupt()

        self.sleep_hook = interrupt
        with self.assertRaises(KeyboardInterrupt):
            self.go(setup, sleep)
        self.assertEqual(self.pod_chain(), [])
        self.assert_no_helper_left()

    # ---- cleanup correctness ------------------------------------------------
    def test_cleanup_removes_our_rule_not_the_one_on_top(self, setup, sleep):
        def intruder():
            # a foreign rule lands above ours during the window
            self.pod_chain().insert(0, OTHER_RULE)

        self.sleep_hook = intruder
        with self.assertRaisesRegex(Exception, "survived cleanup") as ctx:
            self.go(setup, sleep)  # new foreign DROP rule is reported ...
        self.assertIn(OTHER_RULE, str(ctx.exception))
        self.assertNotIn(OUR_RULE, str(ctx.exception))
        self.assertEqual(self.pod_chain(), [OTHER_RULE])  # ... and left alone

    def test_preexisting_drop_rules_do_not_fail_the_run(self, setup, sleep):
        self.pod_chain("INPUT").append(OTHER_RULE)
        self.go(setup, sleep)
        self.assertEqual(self.pod_chain("INPUT"), [OTHER_RULE])

    def test_surviving_rules_fail_the_run_with_the_rules_listed(self, setup, sleep):
        self.node.ignore_deletes = True
        with self.assertRaises(Exception) as ctx:
            self.go(setup, sleep)
        self.assertIn(f"-A OUTPUT {OUR_RULE}", str(ctx.exception))
        self.assert_no_helper_left()

    def test_ingress_and_egress_rules_are_both_removed(self, setup, sleep):
        self.go(setup, sleep, ingress=True)
        self.assertEqual(self.pod_chain("INPUT"), [])
        self.assertEqual(self.pod_chain("OUTPUT"), [])

    # ---- the target changes during the window ------------------------------
    def test_container_restart_cleans_via_fresh_pid(self, setup, sleep):
        self.sleep_hook = self.node.restart_container
        self.go(setup, sleep)
        self.assertEqual(self.pod_chain(), [])
        self.assert_no_helper_left()

    def test_container_in_backoff_cleans_via_netns_path(self, setup, sleep):
        self.sleep_hook = self.node.container_in_backoff
        self.go(setup, sleep)
        self.assertEqual(self.pod_chain(), [])
        self.assert_no_helper_left()

    def test_ipv6_pod_in_backoff_cleans_via_netns_path(self, setup, sleep):
        self.node.pod.podIP = "fd01::5"
        self.node.netns[self.node.pod.ns_id]["ips"] = ["fd01::5"]
        self.sleep_hook = self.node.container_in_backoff
        self.go(setup, sleep)
        self.assertEqual(self.pod_chain(), [])

    def test_pod_deleted_during_window_is_a_clean_pass(self, setup, sleep):
        self.sleep_hook = self.node.delete_pod_instance
        self.go(setup, sleep)
        self.assert_no_helper_left()

    def test_recreated_same_name_same_node_pod_is_left_alone(self, setup, sleep):
        recreated = {}

        def recreate():
            self.node.delete_pod_instance()
            ns_id, _ = self.node.create_pod(
                node="node-1", existing_rules=[("OUTPUT", OTHER_RULE)]
            )
            recreated["ns"] = ns_id

        self.sleep_hook = recreate
        self.go(setup, sleep)  # original namespace is gone: nothing to clean
        self.assertEqual(self.node.chain(recreated["ns"], "OUTPUT"), [OTHER_RULE])
        self.assert_no_helper_left()

    def test_recreated_pod_on_another_node_is_a_pass_not_an_error(self, setup, sleep):
        def recreate():
            self.node.delete_pod_instance()
            self.node.create_pod(node="node-2")

        self.sleep_hook = recreate
        self.go(setup, sleep)
        self.assert_host_untouched()
        self.assert_no_helper_left()

    def test_same_pod_with_recreated_sandbox_is_left_alone(self, setup, sleep):
        # same pod object, but its network namespace was replaced (sandbox
        # restart): the namespace we filtered is gone, the new one is not ours
        fresh = {}

        def new_sandbox():
            ns_id, pid = self.node.create_pod(node="node-1")
            self.node.pod.creation_timestamp = "ts-1"  # same pod instance
            fresh["ns"] = ns_id

        info_ts = self.node.pod.creation_timestamp
        self.sleep_hook = lambda: (new_sandbox(), setattr(
            self.node.pod, "creation_timestamp", info_ts
        ))
        self.go(setup, sleep)
        self.assertEqual(self.node.chain(fresh["ns"], "OUTPUT"), [])
        self.assert_no_helper_left()

    def test_unresolvable_netns_of_existing_pod_fails_the_run(self, setup, sleep):
        def break_resolution():
            self.node.container_in_backoff()
            self.node.pod.podIP = "10.99.99.99"  # no netns matches this IP

        self.sleep_hook = break_resolution
        with self.assertRaisesRegex(Exception, "impossible to resolve"):
            self.go(setup, sleep)
        self.assert_no_helper_left()

    # ---- parallel mode -------------------------------------------------------
    def test_parallel_failure_goes_to_queue_and_helper_is_deleted(self, setup, sleep):
        self.node.ignore_deletes = True
        q = queue.Queue()
        self.go(setup, sleep, queue_=q)
        self.assertIn("survived cleanup", q.get_nowait())
        self.assert_no_helper_left()

    def test_missing_target_does_not_deploy_anything(self, setup, sleep):
        self.node.delete_pod_instance()
        with self.assertRaisesRegex(Exception, "impossible to retrieve infos"):
            self.go(setup, sleep)
        setup.assert_not_called()


class TestResolveTargetPids(unittest.TestCase):
    def setUp(self):
        self.node = FakeNode()
        self.kubecli = MagicMock()
        self.kubecli.get_lib_kubernetes.return_value = self.node.kubernetes()
        self.module = PodNetworkFilterModule(_make_config(), self.kubecli)

    def resolve(self, **kw):
        return self.module._resolve_target_pids(
            TARGET, "cid-1", "helper", "helper-ctr", False, **kw
        )

    def test_host_netns_pid_dropped(self):
        pod_pid = self.node.target_pids[1]
        self.assertEqual(self.resolve(), [pod_pid])

    def test_one_handle_per_distinct_netns(self):
        ns = self.node.pod.ns_id
        self.node.pid_ns.update({"6001": ns, "6002": ns})
        self.node.target_pids += ["6001", "6002"]
        self.assertEqual(len(self.resolve()), 1)

    def test_dead_pids_do_not_pass_the_filter(self):
        self.node.pid_ns.clear()
        with self.assertRaises(Exception):
            self.resolve(pod_ip=None)

    def test_pod_gone_returns_none(self):
        self.node.delete_pod_instance()
        self.assertIsNone(self.resolve())

    def test_pod_deleted_between_check_and_pids_returns_none(self):
        k = self.kubecli.get_lib_kubernetes()
        k.check_if_pod_exists.side_effect = [True, False]
        k.get_pod_pids.side_effect = Exception("target pod gone")
        self.assertIsNone(self.resolve())

    def test_get_pod_pids_error_with_pod_alive_propagates(self):
        self.kubecli.get_lib_kubernetes().get_pod_pids.side_effect = Exception(
            "exec failed"
        )
        with self.assertRaisesRegex(Exception, "exec failed"):
            self.resolve()

    def test_backoff_falls_back_to_netns_path(self):
        self.node.container_in_backoff()
        handles = self.resolve(pod_ip=self.node.pod.podIP)
        self.assertEqual(
            handles, [f"netnspath:{self.node.netns[self.node.pod.ns_id]['path']}"]
        )

    def test_existing_pod_without_resolvable_netns_raises(self):
        self.node.container_in_backoff()
        with self.assertRaises(Exception):
            self.resolve(pod_ip=None)
        with self.assertRaises(Exception):
            self.resolve(pod_ip="10.9.9.9")

    def test_host_netns_is_never_matched_by_ip(self):
        # hostNetwork pod: its IP is the node IP, owned by the host netns,
        # which is bind-mounted in the netns directory
        self.node.container_in_backoff()
        with self.assertRaises(Exception):
            self.resolve(pod_ip="192.168.0.1")


class TestVerifyRulesRemoved(unittest.TestCase):
    def setUp(self):
        self.node = FakeNode()
        self.kubecli = MagicMock()
        self.kubecli.get_lib_kubernetes.return_value = self.node.kubernetes()
        self.module = PodNetworkFilterModule(_make_config(), self.kubecli)
        self.pid = self.node.target_pids[1]
        self.chain = self.node.chain(self.node.pod.ns_id, "OUTPUT")

    def verify(self, handles=None, baseline=None):
        self.module._verify_rules_removed(
            TARGET, handles or [self.pid], "helper", "helper-ctr", False, baseline
        )

    def test_clean_namespace_passes(self):
        self.verify()

    def test_surviving_rules_raise_with_details(self):
        self.chain.append(OUR_RULE)
        with self.assertRaisesRegex(Exception, "survived cleanup") as ctx:
            self.verify()
        self.assertIn(f"-A OUTPUT {OUR_RULE}", str(ctx.exception))

    def test_preexisting_rules_are_ignored(self):
        self.chain.append(OTHER_RULE)
        self.verify(baseline=[f"-A OUTPUT {OTHER_RULE}"])

    def test_extra_copy_of_preexisting_rule_is_flagged(self):
        self.chain.extend([OTHER_RULE, OTHER_RULE])
        with self.assertRaises(Exception):
            self.verify(baseline=[f"-A OUTPUT {OTHER_RULE}"])

    def test_failed_inspection_is_not_a_pass(self):
        self.node.broken_save = True
        with self.assertRaisesRegex(Exception, "impossible to inspect"):
            self.verify()

    def test_empty_output_is_not_a_pass(self):
        self.kubecli.get_lib_kubernetes().exec_cmd_in_pod.side_effect = None
        self.kubecli.get_lib_kubernetes().exec_cmd_in_pod.return_value = ""
        with self.assertRaisesRegex(Exception, "impossible to inspect"):
            self.verify()

    def test_skipped_when_target_gone(self):
        self.module._verify_rules_removed(TARGET, None, "helper", "ctr", False)
        self.kubecli.get_lib_kubernetes().exec_cmd_in_pod.assert_not_called()

    def test_netns_path_handle_is_inspected(self):
        self.chain.append(OUR_RULE)
        path = self.node.netns[self.node.pod.ns_id]["path"]
        with self.assertRaisesRegex(Exception, "survived cleanup"):
            self.verify(handles=[f"netnspath:{path}"])


class TestRuleHelpers(unittest.TestCase):
    def test_insert_becomes_exact_delete(self):
        self.assertEqual(
            insert_to_delete_rule(
                "iptables -I INPUT 1 -i eth0 -p udp --dport 53 -j DROP"
            ),
            "iptables -D INPUT -i eth0 -p udp --dport 53 -j DROP",
        )

    def test_non_insert_rule_is_rejected(self):
        for bad in ("iptables -A OUTPUT -j DROP", "iptables -I OUTPUT 2 -j DROP", ""):
            with self.assertRaises(ValueError):
                insert_to_delete_rule(bad)

    def test_parse_netns_id(self):
        self.assertEqual(parse_netns_id("net:[4026532]\n"), "net:[4026532]")
        self.assertEqual(parse_netns_id("net:[]"), "")
        self.assertEqual(parse_netns_id(None), "")
        self.assertEqual(parse_netns_id("readlink: No such file"), "")

    def test_netns_id_cmd_distinguishes_pid_and_path(self):
        self.assertIn("/proc/42/ns/net", netns_id_cmd("42"))
        self.assertIn("/x/y", netns_id_cmd("netnspath:/x/y"))


if __name__ == "__main__":
    unittest.main()
