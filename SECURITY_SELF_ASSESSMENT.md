# Krkn Security Self-Assessment

This document follows the [CNCF TAG Security self-assessment guide](https://tag-security.cncf.io/community/assessments/guide/self-assessment/). It describes Krkn's security model and development practices using the project `main` branch as of 9 December 2026. The document is being prepared in the incubation branch. It is a project self-assessment, not an independent audit or an attestation of an individual deployment.

| Metadata | Value |
| --- | --- |
| Assessment stage | Complete (initial project self-assessment; maintained as practices evolve) |
| Software | [krkn-chaos/krkn](https://github.com/krkn-chaos/krkn) |
| Version assessed | `39fb4ad0d37bfa7bac6e3842f05cdddf25654faf` (`main`, 9 December 2026) |
| Security provider | No. Krkn tests the resilience of a target environment by injecting faults; it does not enforce a security boundary for that environment. |
| Languages | Python, with shell scripts, container build instructions, and Kubernetes manifests |
| SBOM | The [release workflow](.github/workflows/release.yml) generates and attaches a repository SBOM to tagged GitHub releases. The [image SBOM workflow](.github/workflows/generate-image-sbom.yml), called after image builds and remediation, generates CycloneDX SBOM attestations for `linux/amd64` and `linux/arm64` and verifies them against the published image index digest. See [releases](https://github.com/krkn-chaos/krkn/releases), the [image build workflow](.github/workflows/docker-image.yml), and the [remediation workflow](.github/workflows/patch-base-image.yml). |

## Security links

| Document | Location |
| --- | --- |
| Vulnerability reporting and response | [SECURITY.md on `main`](https://github.com/krkn-chaos/krkn/blob/main/SECURITY.md) |
| Maintainers and governance | [MAINTAINERS.md](MAINTAINERS.md), [GOVERNANCE.md](GOVERNANCE.md) |
| Default configuration | [config/config.yaml](config/config.yaml) |
| Kubernetes permissions | [rbac/](rbac/) |
| Container build | [containers/Dockerfile.template](containers/Dockerfile.template) |
| Release process | [RELEASE.md](RELEASE.md) |
| Image scanning and remediation | [scheduled scan](https://github.com/krkn-chaos/krkn/blob/main/.github/workflows/scan-base-image.yml), [remediation workflow](https://github.com/krkn-chaos/krkn/blob/main/.github/workflows/patch-base-image.yml) |
| Image signing | [image publication workflow](https://github.com/krkn-chaos/krkn/blob/main/.github/workflows/docker-image.yml) |
| Best Practices project | [OpenSSF Best Practices](https://www.bestpractices.dev/projects/10548) |

## Overview

Krkn is a chaos and resilience testing tool for Kubernetes and OpenShift. An operator selects scenarios, grants Krkn access to a test environment, and runs controlled disruptions against cluster resources, nodes, networks, or cloud infrastructure. Krkn can observe the effects through health checks and telemetry and can attempt scenario-specific rollback.

This assessment covers the Krkn CLI/runtime, its example configuration, RBAC manifests, container build, and the development and release workflows on `main`. `krkn-lib`, `krkn-hub`, `krknctl`, Krkn Operator, cloud services, and the telemetry service are related components with separate code and deployment controls. Their interactions with Krkn are described at the relevant trust boundaries.

### Background

Chaos experiments intentionally perform actions that would normally be considered destructive. Krkn is therefore intended for operators who already have authority over the target cluster and who can choose an appropriate test scope, maintenance window, and recovery plan. A compromised Krkn process or configuration can exercise the permissions and credentials made available to it.

### Actors and trust boundaries

1. **Operator and configuration.** A trusted operator supplies a YAML configuration, scenario files, a kubeconfig or service account, and optional cloud, SSH, Prometheus, Elasticsearch, and telemetry credentials. These files and credentials cross into the Krkn process; they are not authenticated by Krkn itself. See [run_kraken.py](run_kraken.py) and [config/config.yaml](config/config.yaml).
2. **Krkn process and scenario plugins.** The Python process loads scenario plugins and uses `krkn-lib` clients to call the Kubernetes/OpenShift API. Plugins run in the same process and inherit its credentials and operating-system permissions. See [scenario_plugin_factory.py](krkn/scenario_plugins/scenario_plugin_factory.py).
3. **Target cluster and cloud providers.** Kubernetes RBAC and cloud IAM enforce authorization at their respective APIs. Krkn's example [namespace Role](rbac/non-privileged-role.yaml) and [ClusterRole](rbac/privileged-clusterrole.yaml) show two different authority levels. Krkn cannot reduce permissions already granted by a kubeconfig or service account.
4. **Optional integrations.** Prometheus, Elasticsearch, Cerberus, health-check endpoints, and the telemetry API receive queries or results and may receive credentials. Their transport, access controls, retention, and security are deployment-specific. [config/config.yaml](config/config.yaml) includes the relevant switches and endpoints.
5. **Local artifacts.** Logs, telemetry archives, and generated rollback Python files reside on local or mounted storage. Rollback files execute within the Krkn process, so access to their directory is part of the trusted deployment boundary. See [rollback/handler.py](krkn/rollback/handler.py) and [rollback/serialization.py](krkn/rollback/serialization.py).
6. **Optional status server.** When enabled, Krkn's HTTP server accepts `GET /` and `POST /RUN`, `/PAUSE`, and `/STOP`. It is intended for a trusted network: [server.py](server.py) does not authenticate clients or provide TLS, and the example [configuration](config/config.yaml) binds to `0.0.0.0:8081`.

The container [Dockerfile template](containers/Dockerfile.template) runs the main process as UID 1001. This limits container user privileges, but it does not constrain Kubernetes or cloud API permissions supplied to the process, nor does it guarantee that scenario-created workloads are unprivileged.

### Actions and data flow

1. The operator selects a configuration and scenarios. Krkn parses the configuration, resolves kubeconfig or in-cluster service-account credentials, and constructs Kubernetes/OpenShift clients in [run_kraken.py](run_kraken.py).
2. Krkn loads scenario plugins and calls the target API or supporting tools to inject the selected fault. The [RBAC manifests](rbac/) illustrate that some scenarios need cluster-wide mutation rights, while others can use a namespace-scoped Role.
3. Optional health checks, Prometheus queries, and Cerberus signals determine whether a run should continue and record observed effects. Optional Elasticsearch and telemetry integrations send run data beyond the target cluster.
4. Scenario-specific rollback may write Python files to the configured rollback directory and later import and execute them. A default directory under the user's home is created with mode `0700` when the configuration leaves the path empty; the security of a custom path depends on its owner and permissions.
5. The optional status server accepts run-control signals over HTTP. Operators should keep that endpoint within a trusted network or disable it when unused.

### Security goals

- Perform only the scenarios selected by the operator, using the Kubernetes and cloud credentials explicitly provided to the process.
- Keep experiment scope under the authority of the target APIs' RBAC and IAM controls.
- Make rollback and observability available to help operators detect and recover from expected disruptions.
- Provide a private channel for vulnerability reports and release fixes through the documented process.

### Non-goals

- Krkn is not a security policy engine, admission controller, or replacement for Kubernetes RBAC, cloud IAM, network policy, or a backup system.
- Krkn does not sandbox scenario plugins, local Python scripts, or generated rollback modules from the main process.
- Rollback is scenario-specific and is not a guarantee that every target will return to its prior state after a fault, process crash, or loss of credentials.
- This assessment does not establish the security posture of every downstream scenario image, deployment manifest, external integration, or subproject.

## Self-assessment use

This document provides an initial understanding of Krkn's security model, existing documentation, development practices, and areas for continued improvement. It is not an independent security audit or an attestation of Krkn's security health. CNCF TAG Security can use it as input to a joint assessment; users should also review the version, configuration, credentials, and network exposure of their own deployment.

## Security functions and features

### Critical design elements

- **Target API authorization.** Kubernetes RBAC and cloud IAM determine the resources Krkn can read or mutate. The [privileged ClusterRole](rbac/privileged-clusterrole.yaml) permits broad cluster-wide mutations; the [namespace Role](rbac/non-privileged-role.yaml) narrows scope for scenarios that can run within one namespace. Credentials should be limited to the chosen scenarios.
- **Scenario execution boundary.** Plugins are imported into the main Python process. The optional [Python-file runner](krkn/scenario_plugins/native/run_python_plugin.py) executes an operator-supplied file. Scenario and plugin sources must be treated as trusted code.
- **Rollback code and storage.** Rollback is serialized to Python and imported during recovery. The default directory permission helps protect these files, but custom rollback directories and mounted storage require equivalent access controls. See [run_kraken.py](run_kraken.py), [rollback/serialization.py](krkn/rollback/serialization.py), and [rollback/handler.py](krkn/rollback/handler.py).
- **Credentials and outbound data.** Kubeconfig, service-account tokens, cloud credentials, SSH keys, and monitoring credentials are available to the process as configured. Optional telemetry and Elasticsearch can transmit cluster metadata, logs, or metrics outside the target environment. See [run_kraken.py](run_kraken.py), [containers/setup-ssh.sh](containers/setup-ssh.sh), and [config/config.yaml](config/config.yaml).
- **Workload image verification.** The current `main` configuration enables verification of signed workload images using a configured Cosign public key. The setting and key path are passed into the Kubernetes/OpenShift clients by [run_kraken.py on `main`](https://github.com/krkn-chaos/krkn/blob/main/run_kraken.py). Operators should protect the public-key configuration and verify the images used by their scenarios.

### Security-relevant configuration

- **Status server:** `publish_kraken_status`, `signal_address`, and `port` control the HTTP run-control endpoint. Deploy it on a trusted interface and network, or disable it when unnecessary. The example enables it on all interfaces.
- **TLS verification:** the example sets `elastic.verify_certs: False`; health checks also allow `verify_url: false`. These settings remain configurable because staging environments may use self-signed certificates or private PKI. Where the endpoint certificate can be validated, operators should configure the appropriate trust and enable verification, especially for endpoints carrying credentials or sensitive telemetry. See [config/config.yaml](config/config.yaml), [run_kraken.py](run_kraken.py), and [HealthChecker.py](krkn/utils/HealthChecker.py).
- **SSH:** the container entrypoint copies an optional private key into its home directory with mode `0600`. Outbound SSH deliberately disables host-key checking and ignores `known_hosts` so scenarios can connect to operator-selected test targets, including environments with ephemeral or unprovisioned host keys. Krkn leaves target host identity to the test environment's scope. See [containers/setup-ssh.sh](containers/setup-ssh.sh).
- **Container identity:** the built image switches to user `krkn` (UID 1001). Scenario workloads and deployment-level security contexts require separate review. See [containers/Dockerfile.template](containers/Dockerfile.template).
- **Monitoring and telemetry:** Prometheus, Elasticsearch, health checks, and telemetry are configurable and optional. Operators should assess endpoint trust, credentials, and data export before enabling them. See [config/config.yaml](config/config.yaml).

## Project compliance

Krkn is an Apache-2.0 licensed CNCF Sandbox project. No regulatory certification is asserted here. The project's [OpenSSF Best Practices page](https://www.bestpractices.dev/projects/10548) records its current status and progress against that program's criteria.

## Secure development practices

### Development pipeline

- Changes are proposed through pull requests and reviewed under the [release process](RELEASE.md) and [PR template](.github/PULL_REQUEST_TEMPLATE.md). [CODEOWNERS](.github/CODEOWNERS) lists default review owners. GitHub repository settings determine the enforced approval and branch-protection rules.
- The [test workflow](.github/workflows/tests.yml) runs unit and functional tests on pull requests and `main`; [tests_v2](.github/workflows/tests_v2.yml) adds functional tests against a Kind cluster. The current [Docker workflow](https://github.com/krkn-chaos/krkn/blob/main/.github/workflows/docker-image.yml) scans source dependencies and built images with Grype and publishes multi-architecture images for tags.
- A [scheduled image scan](https://github.com/krkn-chaos/krkn/blob/main/.github/workflows/scan-base-image.yml) examines the published `latest` image with Grype, records severity and fixability, uploads machine-readable reports, and notifies the maintainers. The separately triggered [remediation workflow](https://github.com/krkn-chaos/krkn/blob/main/.github/workflows/patch-base-image.yml) audits Python dependencies with pip-audit, rebuilds `oc`, `virtctl`, and `yq` with Go dependency updates informed by govulncheck, scans the candidate image before and after remediation, and retains reports for review. It runs functional tests against the candidate before image promotion. Remediation is a controlled workflow, not a claim that every advisory can be automatically resolved.
- The current [image publication workflow](https://github.com/krkn-chaos/krkn/blob/main/.github/workflows/docker-image.yml) signs multi-architecture image digests with Cosign, verifies the signatures, and then promotes the signed digest to public tags. The remediation workflow likewise signs and verifies the tested candidate before promotion. Tagged [releases](.github/workflows/release.yml) attach a Syft-generated CycloneDX SBOM.
- [SECURITY.md on `main`](https://github.com/krkn-chaos/krkn/blob/main/SECURITY.md) describes Grype, pip-audit, Snyk, Dependabot, and risk review. [requirements.txt](requirements.txt) records Python dependencies. Release and remediation reports provide a current view of findings; historical counts in the security policy are dated snapshots.

### Communication channels

- **Internal security coordination:** maintainers handle private reports through [the security email address](https://github.com/krkn-chaos/krkn/blob/main/SECURITY.md) and closed discussions described in [GOVERNANCE.md](GOVERNANCE.md).
- **Inbound public communication:** [GitHub Issues](https://github.com/krkn-chaos/krkn/issues) and the [Krkn Kubernetes Slack channel](https://kubernetes.slack.com/archives/C05SFMHRWK1) handle ordinary project questions. Suspected vulnerabilities should use the private channels in [SECURITY.md](SECURITY.md), not a public issue.
- **Outbound communication:** the project publishes [releases and release notes](https://github.com/krkn-chaos/krkn/releases) and uses its public project channels for updates. Security fixes are communicated through release notes and the security policy.

### Ecosystem

Krkn invokes Kubernetes/OpenShift APIs and supports cloud-specific scenarios through its dependencies and scenario plugins. It can query Prometheus and export results to Elasticsearch or a configured telemetry service. The scope and security of each integration depend on the selected scenario, credentials, and deployment. See [config/config.yaml](config/config.yaml), [requirements.txt](requirements.txt), and [scenario plugins](krkn/scenario_plugins/).

## Security issue resolution

### Responsible disclosure and vulnerability response

Report a suspected vulnerability to `cncf-krkn-maintainers@lists.cncf.io` or use GitHub's [private vulnerability reporting mechanism](https://github.com/krkn-chaos/krkn/security/advisories). Include the affected component and version, a description, and reproduction details if available. [SECURITY.md on `main`](https://github.com/krkn-chaos/krkn/blob/main/SECURITY.md) identifies the maintainers as the security team; at least two maintainers review reports, with critical issues escalated to the full team.

The [governance document](GOVERNANCE.md) calls for closed maintainer discussions of security reports. The [security policy on `main`](https://github.com/krkn-chaos/krkn/blob/main/SECURITY.md) sets severity-based target timelines and states that the current major version and previous major version receive security updates. Maintainers coordinate the fix, release, and disclosure through these channels.

### Incident response

The documented path is private receipt by the maintainers, review by at least two maintainers, severity-based triage, remediation, and release communication. Critical reports are escalated to the full maintainer team. For a confirmed incident, the team determines affected versions and credentials, coordinates containment with affected operators, validates a fix, and communicates the available update through project release channels. The [security policy on `main`](https://github.com/krkn-chaos/krkn/blob/main/SECURITY.md) gives target patch timelines by severity.

## Appendix

### Operational considerations and continuing improvements

Krkn intentionally has substantial authority in a test environment. Operators should scope service accounts and cloud credentials to the selected scenarios, control who can supply scenario files or write rollback artifacts, and preserve an independent recovery route. The supplied namespace Role offers a narrower option for compatible scenarios; cluster-wide experiments require broader permissions.

The run-control endpoint is intended for a trusted network, and operators can disable it when unused. TLS certificate verification and SSH host-key checking remain configurable so scenarios can run against staging targets that use private PKI, self-signed certificates, or ephemeral host keys. Operators can enable verification when the target environment supports it; Krkn does not require publicly trusted certificates or provisioned host keys as a prerequisite for testing. The example settings and container SSH setup are documented in [config/config.yaml](config/config.yaml), [server.py](server.py), and [containers/setup-ssh.sh](containers/setup-ssh.sh).

The [native pod-network-outage plugin](krkn/scenario_plugins/native/pod_network_outage/pod_network_outage_plugin.py) resolves ingress and egress parameters through an explicit lookup and rejects unsupported directions, replacing the former `eval` path ([PR #1738](https://github.com/krkn-chaos/krkn/pull/1738)). Scenario rollback handlers run in the Krkn process with its existing permissions so they can reverse changes made by the scenario. This is an intentional part of Krkn's recovery model, not a separate privilege escalation; the process needs the permissions required by the selected scenarios and target environment.

The build and release process now includes vulnerability scanning, candidate testing, and signature verification. Continued work includes pinning remaining moving upstream references in the [container build](containers/Dockerfile.template) and validating repository protection settings alongside the documented review process.

### Known issues over time

The [security policy on `main`](https://github.com/krkn-chaos/krkn/blob/main/SECURITY.md) records a dependency-remediation baseline from May 2026 and the rationale for accepted transitive dependency risks at that time. That historical count should not be read as a current image scan result. The [scheduled Grype workflow](https://github.com/krkn-chaos/krkn/blob/main/.github/workflows/scan-base-image.yml) and [remediation workflow](https://github.com/krkn-chaos/krkn/blob/main/.github/workflows/patch-base-image.yml) produce current severity summaries and scan artifacts; [GitHub advisories](https://github.com/krkn-chaos/krkn/security/advisories) and release notes provide disclosure history.

### OpenSSF Best Practices

The project is registered at [bestpractices.dev/projects/10548](https://www.bestpractices.dev/projects/10548). The live project page is the source for its current badge level and progress against remaining criteria.

### Case studies

- **Namespace-scoped pod disruption.** A cluster operator can use a service account bound to the [namespace Role](rbac/non-privileged-role.yaml) for supported pod or workload scenarios in a dedicated test namespace. This limits API reach compared with the [ClusterRole](rbac/privileged-clusterrole.yaml), although any scenario-specific requirements must be checked before execution.
- **Node or availability-zone outage.** A node or cloud failure experiment may require cluster-wide Kubernetes permissions and cloud credentials. The operator should use a separate test environment or constrained target selection, verify recovery access outside Krkn, and monitor the effects. Krkn's rollback cannot replace infrastructure recovery plans.

### Related projects and vendors

Krkn provides deliberate fault injection and resilience measurements. Kubernetes and cloud providers enforce access to the resources Krkn changes; Prometheus and Elasticsearch provide optional observation and storage. `krkn-lib` supplies client abstractions, while `krkn-hub`, `krknctl`, and Krkn Operator provide related delivery or control surfaces. These are separate security scopes and should be assessed independently when included in a deployment.

## Review and maintenance

The maintainers should revisit this assessment after material changes to the execution model, privilege requirements, telemetry flow, release pipeline, or security response process. Before CNCF due diligence, they should validate deployment-specific controls and the current status of external services and badges against their live sources.
