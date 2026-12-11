# Copyright 2025 The Krkn Authors
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
import re
from dataclasses import dataclass
from enum import Enum
from typing import TypeVar, Optional


class NetworkChaosScenarioType(Enum):
    Node = 1
    Pod = 2
    VMI = 3


@dataclass
class BaseNetworkChaosConfig:
    id: str
    image: str
    wait_duration: int
    test_duration: int
    label_selector: str
    service_account: str
    taints: list[str]
    namespace: str
    instance_count: int
    execution: str
    supported_execution = ["serial", "parallel"]
    interfaces: list[str]
    target: str
    ingress: bool
    egress: bool

    # ids whose target resolution requires an explicit target or a
    # label_selector; VMI scenarios accept an empty target (regex ".*")
    ids_requiring_target = {
        "node_network_filter",
        "node_network_chaos",
        "node_interface_down",
        "pod_network_filter",
        "pod_network_chaos",
    }

    def validate(self) -> list[str]:
        errors = []
        if self.execution is None:
            errors.append(
                f"execution cannot be None, supported values are: {','.join(self.supported_execution)}"
            )
        if self.execution not in self.supported_execution:
            errors.append(
                f"{self.execution} is not in supported execution mod: {','.join(self.supported_execution)}"
            )
        if self.id in self.ids_requiring_target:
            if not self.target and not self.label_selector:
                target_kind = (
                    "node name"
                    if self.id.startswith("node_")
                    else "pod name"
                )
                errors.append(
                    f"{self.id}: no target specified: set 'target' to a {target_kind} "
                    f"or set 'label_selector' to select target(s) by label, aborting"
                )
            if not self.id.startswith("node_") and not self.namespace:
                errors.append(
                    f"{self.id}: namespace not specified, aborting"
                )
        if not isinstance(self.wait_duration, int):
            errors.append("wait_duration must be an int")
        if not isinstance(self.test_duration, int):
            errors.append("test_duration must be an int")
        if not isinstance(self.instance_count, int):
            errors.append("instance_count must be an int")
        elif self.instance_count < 0:
            errors.append("instance_count must be >= 0")
        return errors


@dataclass
class NetworkFilterConfig(BaseNetworkChaosConfig):
    ports: list[int] = None
    protocols: list[str] = None

    def __post_init__(self):
        if self.ports is None:
            self.ports = []
        if self.protocols is None:
            self.protocols = ["tcp", "udp"]

    def validate(self) -> list[str]:
        errors = super().validate()
        # here further validations
        allowed_protocols = {"tcp", "udp"}
        if not set(self.protocols).issubset(allowed_protocols):
            errors.append(
                f"{self.protocols} contains not allowed protocols only tcp and udp is allowed"
            )
        return errors


@dataclass
class InterfaceDownConfig(BaseNetworkChaosConfig):
    ingress: bool = True
    egress: bool = True
    recovery_time: int = 0

    def validate(self) -> list[str]:
        errors = super().validate()
        if not isinstance(self.recovery_time, int) or self.recovery_time < 0:
            errors.append("recovery_time must be a non-negative integer (seconds)")
        return errors


@dataclass
class NetworkChaosConfig(BaseNetworkChaosConfig):
    latency: Optional[str] = None
    loss: Optional[str] = None
    bandwidth: Optional[str] = None
    force: Optional[bool] = None

    def __post_init__(self):
        # YAML loads `loss: 10` as an int; keep it a string like `loss: "10"`
        if isinstance(self.loss, int):
            self.loss = str(self.loss)

    def validate(self) -> list[str]:
        errors = super().validate()
        latency_regex = re.compile(r"^(\d+)(us|ms|s)$")
        bandwidth_regex = re.compile(r"^(\d+)(bit|kbit|mbit|gbit|tbit)$")
        if self.latency:
            if not (latency_regex.match(self.latency)):
                errors.append(
                    "latency must be a number followed by `us` (microseconds) or `ms` (milliseconds), or `s` (seconds)"
                )
        if self.bandwidth:
            if not (bandwidth_regex.match(self.bandwidth)):
                errors.append(
                    "bandwidth must be a number followed by `bit` `kbit` or `mbit` or `tbit`"
                )
        if self.loss is not None and self.loss != "":
            if (
                not isinstance(self.loss, str)
                or not self.loss.isascii()
                or not self.loss.isdigit()
            ):
                errors.append("loss must be a number followed without the `%` symbol")
            elif int(self.loss) > 100:
                errors.append("loss must be between 0 and 100")
        return errors
