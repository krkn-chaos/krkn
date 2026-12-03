# Review Project Moving Level Evaluation
[x] I have reviewed the TOC's [moving level readiness triage guide](https://github.com/cncf/toc/blob/main/operations/dd-toc-guide.md#initial-triageevaluation-prior-to-assignment), ensured the criteria for my project are met before opening this issue, and understand that unmet criteria will result in the project's application being closed.

# Krkn Incubation Application
v1.6
This application follows the [current CNCF incubation template](https://github.com/cncf/toc/blob/main/.github/ISSUE_TEMPLATE/template-incubation-application.md).

Project Repo(s): https://github.com/krkn-chaos/krkn
Project Site: https://www.krkn-chaos.dev
Sub-Projects:
- https://github.com/krkn-chaos/krknctl
- https://github.com/krkn-chaos/krkn-hub
- https://github.com/krkn-chaos/krkn-ai
- https://github.com/krkn-chaos/krkn-operator
- https://github.com/krkn-chaos/krkn-operator-acm
- https://github.com/krkn-chaos/krkn-operator-console
- https://github.com/krkn-chaos/krkn-lib

Related Projects: N/A
Communication: [#krkn on Kubernetes Slack](https://kubernetes.slack.com/archives/C05SFMHRWK1)

Project points of contact:
- [Naga Ravi Elluri](mailto:nelluri@redhat.com)
- [Paige Patton](mailto:ppatton@redhat.com)
- [Tullio Sebastiani](mailto:tsebasti@redhat.com)

- [ ] (Post Incubation only) [Book a meeting with CNCF staff](http://project-meetings.cncf.io) to understand project benefits and event resources.

## Incubation Criteria Summary for Krkn

### Application Level Assertion

- [x] This project is currently Sandbox, accepted on 2023/12/19, and applying to Incubation.
- [ ] This project is applying to join the CNCF at the Incubation level. (Krkn is already a CNCF Sandbox project; this assertion applies to a direct Incubation application.)

### Adoption Assertion

_The project has been adopted by the following organizations in a testing and integration or production capacity:_

| Organization | Since | Website | Use-Case |
|:-|:-|:-|:-|
| MarketAxess | 2024 | https://www.marketaxess.com/ | Kraken enables us to achieve our goal of increasing the reliability of our cloud products on Kubernetes. The tool allows us to automatically run various chaos scenarios, identify resilience and performance bottlenecks, and seamlessly restore the system to its original state once scenarios finish. These chaos scenarios include pod disruptions, node (EC2) outages, simulating availability zone (AZ) outages, and filling up storage spaces like EBS and EFS. The community is highly responsive to requests and works on expanding the tool's capabilities. MarketAxess actively contributes to the project, adding features such as the ability to leverage existing network ACLs and proposing several feature improvements to enhance test coverage. |
| Red Hat Openshift | 2020 | https://www.redhat.com/ | Kraken is a highly reliable chaos testing tool used to ensure the quality and resiliency of Red Hat Openshift. The engineering team runs all the test scenarios under Kraken on different cloud platforms on both self-managed and cloud services environments prior to the release of a new version of the product. The team also contributes to the Kraken project consistently which helps the test scenarios to keep up with the new features introduced to the product. Inclusion of this test coverage has contributed to gaining the trust of new and existing customers of the product.   |
| IBM | 2023 | https://www.ibm.com/ | While working on AI for Chaos Testing at IBM Research, we closely collaborated with the Kraken (Krkn) team to advance intelligent chaos engineering. Our contributions included developing AI-enabled chaos injection strategies and integrating reinforcement learning (RL)-based fault search techniques into the Krkn tool, enabling it to identify and explore system vulnerabilities more efficiently. Kraken stands out as one of the most user-friendly and effective tools for chaos engineering, and the Kraken team's deep technical involvement played a crucial role in the success of this collaboration—helping bridge cutting-edge AI research with practical, real-world system reliability testing.   |
| DXC Technology | 2026 | https://www.dxc.com/ | DXC Technology is evaluating Krkn through a pilot to strengthen the resilience of Kubernetes and OpenShift clusters operated for its internal platforms and managed customer environments. The initiative is also building a competence center around chaos engineering and Krkn, with the goal of developing repeatable practices for integrating resilience testing into platform verification and application validation. |

**Adopter Interviews:** The current [CNCF questionnaire](https://docs.google.com/forms/d/1n1oLC6IKj5-7S_xeEjIdEjbtS9SWniuAo7IIOyLFuK8/edit) requests submissions from 5–7 adopter contacts before due-diligence assignment. The application lists four organizations; questionnaire submissions are not yet recorded here. See the [definition of an adopter](https://github.com/cncf/toc/blob/main/FAQ.md#what-is-the-definition-of-an-adopter).

## Application Process Principles

### Suggested

- [x] **Engage with domain-specific TAG(s) to present the technical architecture of the project.**

Krkn engaged with TAG Operational Resilience on 1 July 2026; see the [meeting notes from the TAG Operational Resilience session](https://notes.cncf.io/archive/PCPgM-CMR0aBLhSQlQjD0w#TAG-Operational-Resilience-July-1st-2026-AMER). No recording is available for that session.

### Required

- [ ] **Complete a [General Technical Review (GTR)](https://github.com/cncf/toc/blob/main/operations/project-reviews/general-technical-questions.md).**

A completed GTR and its review link have not yet been recorded in the previous application.

- [ ] **Complete a [Governance Review](https://github.com/cncf/toc/blob/main/operations/project-reviews/governance-review-template.md).**

A completed Governance Review and its review link have not yet been recorded in the previous application.

- [x] **All project metadata and resources are [vendor-neutral](https://contribute.cncf.io/maintainers/community/vendor-neutrality/).**

The Krkn project is governed under vendor-neutral principles as documented in [GOVERNANCE.md](https://github.com/krkn-chaos/krkn/blob/main/GOVERNANCE.md). The project is hosted under the `krkn-chaos` GitHub organization (not owned by any single vendor), uses community mailing lists ([krkn.maintainers@gmail.com](mailto:krkn.maintainers@gmail.com) and [cncf-krkn-maintainers@lists.cncf.io](mailto:cncf-krkn-maintainers@lists.cncf.io)), and project direction is determined by the Maintainer Council via consensus rather than by any single company.

- [x] **Review and acknowledgement of expectations for [Sandbox](https://sandbox.cncf.io) projects and requirements for moving forward through the CNCF Maturity levels.**		

- Met during Project's application on 19-Dec-2023.

- [ ] **Due Diligence Review.**

Completion of this due diligence document, resolution of concerns raised, and presented for public comment satisfies the Due Diligence Review criteria.

- [x] **Additional documentation as appropriate for project type, e.g.: installation documentation, end user documentation, reference implementation and/or code samples.**

The project maintains comprehensive documentation at [krkn-chaos.dev/docs](https://krkn-chaos.dev/docs/), including:
- Installation and getting started guides
- [Contribution guidelines](https://krkn-chaos.dev/docs/contribution-guidelines/)
- [Developer testing guide](https://krkn-chaos.dev/docs/developers-guide/testing-changes/)
- Scenario-specific documentation for each chaos engineering use case
- Code samples and reference implementations via [krkn-hub](https://github.com/krkn-chaos/krkn-hub)

## Governance and Maintainers

Note: this section may be augmented by the completion of a Governance Review if completed as a suggested item prior to application.

### Suggested

- [ ] **Complete a Governance Review**

See the required Governance Review item above; no completed review link has been recorded.

- [ ] **Governance has continuously been iterated upon by the project as a result of their experience applying it, with the governance history demonstrating evolution of maturity alongside the project's maturity evolution.**

The governance charter has changed over time: in September 2025 the project added maintainer-role definitions, and in March 2026 it adopted a fuller CNCF-style charter covering the four contributor roles, Maintainer Council, meetings, voting, maintainer lifecycle, and security response. The [2025 role update](https://github.com/krkn-chaos/krkn/commit/d77e6dc) and [2026 charter update](https://github.com/krkn-chaos/krkn/commit/6da7c9d) are visible in Git history. The commits do not explain how these changes resulted from the project's experience or maturity, so that rationale remains to be documented.

- [ ] **If the project has subprojects: subproject leadership, contribution, maturity status documented, including add/remove process.**

The project has seven active subprojects:
- [krknctl](https://github.com/krkn-chaos/krknctl) — CLI client for krkn
- [krkn-hub](https://github.com/krkn-chaos/krkn-hub) — Hub of pre-built chaos scenarios
- [krkn-ai](https://github.com/krkn-chaos/krkn-ai) — AI-driven chaos experiment discovery and recommendation
- [krkn-operator](https://github.com/krkn-chaos/krkn-operator) — Multi-cluster chaos orchestration for Kubernetes and OpenShift
- [krkn-operator-acm](https://github.com/krkn-chaos/krkn-operator-acm) — OCM/ACM integration operator for krkn-operator
- [krkn-operator-console](https://github.com/krkn-chaos/krkn-operator-console) — Web console and Chaos Studio for the Krkn Operator
- [krkn-lib](https://github.com/krkn-chaos/krkn-lib) — Foundation library shared across krkn and its subprojects

All seven subprojects follow the project-wide maintainer lifecycle and Maintainer Council. Their individual leads, maturity status, and contribution practices are not yet documented repository by repository, so this criterion remains open.

### Required

- [x] **Clear and discoverable project governance documentation.**

The contributor ladder has five roles: Contributor, Dedicated Contributor, Member, Maintainer, and Owner. The [governance charter](https://github.com/krkn-chaos/krkn/blob/main/GOVERNANCE.md) and [maintainer roster](https://github.com/krkn-chaos/krkn/blob/main/MAINTAINERS.md) define the roles; [CONTRIBUTING.md](https://github.com/krkn-chaos/krkn/blob/main/CONTRIBUTING.md) describes role expectations and application steps. Maintainers collectively form the Maintainer Council, which sets technical direction, manages releases and project priorities, and resolves disputes. Owners administer the project and set its overall strategy.

- [x] **Governance is up to date with actual project activities, including any meetings, elections, leadership, or approval processes.**

Maintainers meet monthly in a public developer meeting on Zoom; the meeting link, agenda, and notes are posted in the #krkn Slack channel. The roster names two Owners, four Maintainers, one Member, and one Dedicated Contributor. Maintainer nominations are approved by a simple majority; removal requires a two-thirds vote. Closed meetings are used for security reports and Code of Conduct cases, with the involved maintainer excluded from a case concerning them. The [governance charter](https://github.com/krkn-chaos/krkn/blob/main/GOVERNANCE.md) and [current roster](https://github.com/krkn-chaos/krkn/blob/main/MAINTAINERS.md) record these practices.

- [x] **Governance clearly documents [vendor-neutrality](https://contribute.cncf.io/maintainers/community/vendor-neutrality/) of project direction.**

The project commits to openness, fairness, and “Community over Product or Company”; contributors participate as individuals, and maintainer nominations are evaluated without prejudice to employer. Maintainers collectively direct the project through lazy consensus and documented votes. No employer is assigned decision-making authority by the governance process. The project is hosted in the `krkn-chaos` organization, and the [governance charter](https://github.com/krkn-chaos/krkn/blob/main/GOVERNANCE.md) states these principles.

- [x] **Document how the project makes decisions on leadership, contribution acceptance, requests to the CNCF, and changes to governance or project goals.**

Day-to-day decisions use lazy consensus; any Maintainer may call a vote. Most decisions require a simple majority of Maintainers. A new Maintainer is nominated by an existing Maintainer and approved by simple majority; changes to the governance charter and Maintainer removal require a two-thirds vote. Any Maintainer may propose a CNCF resource request on the mailing list or at a monthly meeting, where Maintainers approve it by simple majority. Maintainers may also delegate CNCF work to community members. Members review contributions, and Maintainers have repository write access and merge patches. These processes are set out in the [governance charter](https://github.com/krkn-chaos/krkn/blob/main/GOVERNANCE.md) and [contribution guidance](https://krkn-chaos.dev/docs/contribution-guidelines/).

- [x] **Document how role, function-based members, or sub-teams are assigned, onboarded, and removed for specific teams (example: Security Response Committee).**

The Maintainers appoint the Security Response Team. It may be the Maintainer Council itself or a delegated group of at least two contributors; the Maintainers review its membership at least annually. The team handles vulnerability reports under the process in [SECURITY.md](https://github.com/krkn-chaos/krkn/blob/main/SECURITY.md). Maintainer onboarding requirements and approval are described below.

- [x] **Document a complete maintainer lifecycle process (including roles, onboarding, offboarding, and emeritus status).**

The contributor path is Contributor → Dedicated Contributor → Member → Maintainer → Owner. To qualify as a Maintainer, a contributor must participate for at least three months, review five non-trivial PRs, and contribute three non-trivial merged PRs, as well as demonstrate collaboration and project knowledge. An existing Maintainer nominates a candidate on the maintainer mailing list; a simple majority approves. Maintainers may resign, or be removed for inactivity, failure to meet responsibilities, or Code of Conduct violations by a two-thirds vote. A departing Maintainer may become Emeritus, remain available for consultation, and return to Maintainer status if their availability changes. These steps are in the [governance charter](https://github.com/krkn-chaos/krkn/blob/main/GOVERNANCE.md).

- [x] **Demonstrate usage of the maintainer lifecycle with outcomes, either through the addition or replacement of maintainers as project events have required.**

The project has demonstrated its contributor lifecycle through the Dedicated Contributor application of Ayush Kumar ([@StrikerEureka34](https://github.com/StrikerEureka34)). The public [application issue #1732](https://github.com/krkn-chaos/krkn/issues/1732) records the eligibility evidence and Maintainer approval; [PR #1733](https://github.com/krkn-chaos/krkn/pull/1733) added the approved role to the roster and was merged on 2 December 2026.

- [ ] **Maintainer affiliations are current and a policy is in place requiring updates within 30 days of employment changes.** _(If affiliations have lapsed, document how the project identified and corrected them.)_

The roster lists names, GitHub IDs, email addresses, and roles, but does not provide an affiliation field or state a policy requiring affiliation updates within 30 days of employment changes. Both items remain to be documented.

- [ ] **Document complete list of current maintainers, including names, contact information, domain of responsibility, and affiliation.**

The current roster lists the following eight people and contact addresses:

| Role | Name | Email |
|---|---|---|
| Owner | Ravi Elluri | nelluri@redhat.com |
| Owner | Pradeep Surisetty | psuriset@redhat.com |
| Maintainer | Paige Patton | prubenda@redhat.com |
| Maintainer | Tullio Sebastiani | tsebasti@redhat.com |
| Maintainer | Yogananth Subramanian | ysubrama@redhat.com |
| Maintainer | Darshan Jain | nnd.darshan@gmail.com |
| Member | Sahil Shah | sahshah@redhat.com |
| Dedicated Contributor | Ayush Kumar ([@StrikerEureka34](https://github.com/StrikerEureka34)) | nayush2001@gmail.com |

The roster does not identify each person's domain of responsibility or explicitly record affiliations, so this criterion remains open. See [MAINTAINERS.md](https://github.com/krkn-chaos/krkn/blob/main/MAINTAINERS.md).

- [x] **A number of active maintainers which is appropriate to the size and scope of the project.**

The project has eight people in its current contributor roster: two Owners, four Maintainers, one Member, and one Dedicated Contributor. This provides a Maintainer Council of four alongside two project Owners, one Member, and one Dedicated Contributor; contributor activity is visible in the [GitHub activity graph](https://github.com/krkn-chaos/krkn/graphs/contributors).

- [ ] **Code and Doc ownership in Github and elsewhere matches documented governance roles.**

The repository-wide `*` rule in [CODEOWNERS](https://github.com/krkn-chaos/krkn/blob/main/.github/CODEOWNERS) requests review from Paige Patton, Tullio Sebastiani, Ravi Elluri, and Darshan Jain. It does not map ownership by code or documentation area, and the four listed reviewers are not the full eight-person roster. The project still needs to document how this reviewer set corresponds to governance roles and who owns documentation areas.

- [x] **Document adoption and adherence to the CNCF Code of Conduct or the project's CoC which is based off the CNCF CoC and not in conflict with it.**

Krkn follows the [CNCF Code of Conduct](https://github.com/cncf/foundation/blob/master/code-of-conduct.md). Community reports are handled through the private maintainer mailing list. If a Maintainer is involved in a report, two other Maintainers are designated to work with the CNCF Code of Conduct Committee. The project also provides contact routes to the [CNCF CoC Committee](https://www.cncf.io/conduct/committee/) and [Kubernetes CoC Committee](https://git.k8s.io/community/committee-code-of-conduct); the policy is linked from the [governance charter](https://github.com/krkn-chaos/krkn/blob/main/GOVERNANCE.md) and [maintainer roster](https://github.com/krkn-chaos/krkn/blob/main/MAINTAINERS.md).

- [x] **CNCF Code of Conduct is cross-linked from other governance documents.**

The [governance charter](https://github.com/krkn-chaos/krkn/blob/main/GOVERNANCE.md) links to the CNCF Code of Conduct. The [maintainer roster](https://github.com/krkn-chaos/krkn/blob/main/MAINTAINERS.md) links to the repository's Code of Conduct, and states that it applies to all community members.

- [x] **All subprojects, if any, are listed.**

The application lists all seven subprojects:
- [krknctl](https://github.com/krkn-chaos/krknctl) — CLI client for interacting with krkn
- [krkn-hub](https://github.com/krkn-chaos/krkn-hub) — Hub of pre-built, containerized chaos scenarios
- [krkn-ai](https://github.com/krkn-chaos/krkn-ai) — AI-driven chaos experiment discovery and recommendation engine
- [krkn-operator](https://github.com/krkn-chaos/krkn-operator) — Multi-cluster chaos orchestration for Kubernetes and OpenShift
- [krkn-operator-acm](https://github.com/krkn-chaos/krkn-operator-acm) — OCM/ACM integration operator for krkn-operator
- [krkn-operator-console](https://github.com/krkn-chaos/krkn-operator-console) — Web console and Chaos Studio for the Krkn Operator
- [krkn-lib](https://github.com/krkn-chaos/krkn-lib) — Foundation library shared across krkn and its subprojects

All seven follow the main Krkn project's governance and Maintainer Council; the organization-wide maintainer list is centralized in [krkn-chaos/community](https://github.com/krkn-chaos/community).

## Contributors and Community

Note: this section may be augmented by the completion of a Governance Review.

### Required

- [x] **Contributor ladder with multiple roles for contributors.**

The contributor ladder in [GOVERNANCE.md](https://github.com/krkn-chaos/krkn/blob/main/GOVERNANCE.md) and [MAINTAINERS.md](https://github.com/krkn-chaos/krkn/blob/main/MAINTAINERS.md) has five roles: Contributor, Dedicated Contributor, Member, Maintainer, and Owner.

- [x] **Clearly defined and discoverable process to submit issues or changes.**

The contribution process is documented at [krkn-chaos.dev/docs/contribution-guidelines/](https://krkn-chaos.dev/docs/contribution-guidelines/) and enforced via the [GitHub Pull Request Template](https://github.com/krkn-chaos/krkn/blob/main/.github/PULL_REQUEST_TEMPLATE.md) (requiring self-review, 80%+ unit test coverage, and a documentation PR where applicable). Issues are submitted via [GitHub Issues](https://github.com/krkn-chaos/krkn/issues).

- [x] **Project must have, and document, at least one public communications channel for users and/or contributors.**

The primary communication channel is the [#krkn channel on Kubernetes Slack](https://kubernetes.slack.com/archives/C05SFMHRWK1), publicly listed in the README and [GOVERNANCE.md](https://github.com/krkn-chaos/krkn/blob/main/GOVERNANCE.md).

- [x] **List and document all project communication channels, including subprojects (mail list/slack/etc.).  List any non-public communications channels and what their special purpose is.**

Public channels:
- [#krkn on Kubernetes Slack](https://kubernetes.slack.com/archives/C05SFMHRWK1) — primary user and contributor discussion
- [GitHub Issues](https://github.com/krkn-chaos/krkn/issues) — bug reports and feature requests
- [GitHub Discussions](https://github.com/krkn-chaos/krkn/discussions) — community Q&A

Private channels (restricted by purpose):
- [krkn.maintainers@gmail.com](mailto:krkn.maintainers@gmail.com) — maintainer coordination
- [cncf-krkn-maintainers@lists.cncf.io](mailto:cncf-krkn-maintainers@lists.cncf.io) — responsible disclosure of security vulnerabilities

- [ ] **Up-to-date public meeting schedulers and/or integration with CNCF calendar.**

Monthly community meetings are described in [GOVERNANCE.md](https://github.com/krkn-chaos/krkn/blob/main/GOVERNANCE.md), with details posted to [#krkn on Kubernetes Slack](https://kubernetes.slack.com/archives/C05SFMHRWK1). A persistent public scheduler or CNCF calendar entry remains to be linked.

- [x] **Documentation of how to contribute, with increasing detail as the project matures.**

Contribution documentation is available at multiple levels of depth:
- [Contribution guidelines](https://krkn-chaos.dev/docs/contribution-guidelines/) on the project website
- [Developer testing guide](https://krkn-chaos.dev/docs/developers-guide/testing-changes/)
- [Test contributing guide](https://github.com/krkn-chaos/krkn/blob/main/CI/tests_v2/CONTRIBUTING_TESTS.md) for scenario test authors
- [PR Template](https://github.com/krkn-chaos/krkn/blob/main/.github/PULL_REQUEST_TEMPLATE.md) with explicit review requirements

- [x] **Demonstrate contributor activity and recruitment.**

Contributor activity is visible via [GitHub Insights](https://github.com/krkn-chaos/krkn/graphs/contributors), and the current team is listed in [MAINTAINERS.md](https://github.com/krkn-chaos/krkn/blob/main/MAINTAINERS.md). Krkn participates in the [LFX Mentorship Program](https://lfx.linuxfoundation.org/tools/mentorship/), hosting mentees in 2025 (Terms 2 and 3) and 2026 (Terms 1 and 2). The project has also hosted kiosks at KubeCon + CloudNativeCon North America 2024, Europe 2025, and North America 2026.

## Engineering Principles

### Suggested

- [x] **Roadmap change process is documented.**

Krkn's public [ROADMAP.md](https://github.com/krkn-chaos/krkn/blob/main/ROADMAP.md) tracks planned work; feature priorities are decided by Maintainer consensus, with a vote available when requested. Krkn Operator publishes release-scoped plans in its [repository roadmap](https://github.com/krkn-chaos/krkn-operator/blob/main/ROADMAP.md), with linked issues for tracking. A public feature-prioritization process and public roadmap meetings have been prepared and are expected to begin shortly; dates and recordings will be added as meetings are scheduled and held.

- [x] **History of regular, quality releases.**

The project follows an event-driven release process documented in [RELEASE.md](https://github.com/krkn-chaos/krkn/blob/main/RELEASE.md), adhering to [Semantic Versioning 2.0.0](https://semver.org/). Full release history is available at [GitHub Releases](https://github.com/krkn-chaos/krkn/releases).

### Required 

- [x] **Document project goals and objectives that illustrate the project’s differentiation in the Cloud Native landscape as well as outlines how this project fulfills an outstanding need and/or solves a problem differently. _This can also be satisfied by completing a General Technical Review._**

Project goals and differentiation are documented in the [README](https://github.com/krkn-chaos/krkn/blob/main/README.md) and [project website](https://krkn-chaos.dev/docs/). Krkn differentiates itself by providing a pluggable, scenario-driven chaos engineering framework purpose-built for Kubernetes/OpenShift with multi-cloud support (AWS, Azure, GCP, IBM Cloud, VMware, Alibaba Cloud, OpenStack) and an AI-assisted chaos recommendation engine.

- [x] **Document what the project does, and why it does it - including viable cloud native use cases. This can also be satisfied by completing a General Technical Review.**

Krkn is a chaos and resiliency testing tool for Kubernetes environments, documented in the [README](https://github.com/krkn-chaos/krkn/blob/main/README.md) and [project website](https://krkn-chaos.dev/docs/). Cloud native use cases include:
- Pod disruption and node failure simulation
- Network chaos (DNS outages, latency injection, traffic shaping)
- Storage failure testing (PVC filling, EBS/EFS outages)
- Availability zone and region outage simulation
- AI-enabled chaos scenario recommendations via [krkn-chaos-ai](https://github.com/krkn-chaos/krkn-chaos-ai)

- [x] **Document and maintain a public roadmap or other forward looking planning document or tracking mechanism.**

Krkn maintains a public [project roadmap](https://github.com/krkn-chaos/krkn/blob/main/ROADMAP.md) of ongoing and planned work. Krkn Operator has a fixed nine-week release cadence and publishes the scope for current and previous releases in its [repository roadmap](https://github.com/krkn-chaos/krkn-operator/blob/main/ROADMAP.md) and [release documentation](https://krkn-chaos.dev/docs/krkn-operator/versions/v1.1.0/releases/). These release plans provide a forward-looking schedule and feature-level tracking for the subproject. A public feature-prioritization process and roadmap meetings have been prepared; their dates and recordings will be added as the schedule is set and the meetings take place.

- [x] **Document overview of project architecture and software design that demonstrates viable cloud native use cases, as part of the project's documentation. _This can also be satisfied by completing a General Technical Review and capturing the output in the project's documentation._**

Architecture documentation is available in the [scenario architecture guide](https://krkn-chaos.dev/docs/developers-guide/scenario-architecture/) and [repository ecosystem overview](https://krkn-chaos.dev/docs/overview/); use cases and target users are described in the [Krkn documentation](https://krkn-chaos.dev/docs/krkn/#use-case-and-target-personas). Krkn uses a plugin-based architecture, with [krkn-lib](https://github.com/krkn-chaos/krkn-lib) providing Kubernetes/OpenShift client abstractions for scenarios across cloud providers.

Krkn Operator adds a Kubernetes-native control plane: leader-elected controllers reconcile custom resources, while its stateless REST API can serve requests from every replica. Run, workflow, target, and user state is represented by CRDs; ConfigMaps hold configuration and file payloads, and Secrets hold sensitive credentials. Core operation does not require an external database. The optional [krkn-operator-acm integration](https://github.com/krkn-chaos/krkn-operator-acm) discovers and configures access to ACM/OCM-managed clusters. Elasticsearch/OpenSearch telemetry queries and environment-provided shared-PVC workspaces are optional integrations, not prerequisites for the core control plane. See the existing [API/controller architecture note](https://github.com/krkn-chaos/krkn-operator/blob/main/docs/architecture/leader-election-api-separation.md), [file API specification](https://github.com/krkn-chaos/krkn-operator/blob/main/docs/api-files-spec.md), and the [new architecture overview proposed in krkn-operator PR #197](https://github.com/krkn-chaos/krkn-operator/pull/197/files).

- [x] **Document the project's release process.**

The release process is documented in [RELEASE.md](https://github.com/krkn-chaos/krkn/blob/main/RELEASE.md), covering release readiness criteria, [Semantic Versioning](https://semver.org/) adherence, role responsibilities (Members review, Maintainers/Owners merge and tag releases), and the community-first, event-driven release philosophy.

## Security

Note: this section may be augmented by a joint-assessment performed by TAG Security and Compliance if completed as a suggested item prior to application.

### Suggested

- [ ] **Complete a joint security assessment with TAG Security and Compliance**

A joint assessment has not yet been completed. The [project self-assessment](SECURITY_SELF_ASSESSMENT.md) is available as input.

### Required

- [x] **Clearly defined and discoverable process to report security issues.**

Security vulnerabilities are reported via:
- Email: [cncf-krkn-maintainers@lists.cncf.io](mailto:cncf-krkn-maintainers@lists.cncf.io)
- [GitHub private vulnerability reporting](https://github.com/krkn-chaos/krkn/security/advisories)

Full details in [SECURITY.md](https://github.com/krkn-chaos/krkn/blob/main/SECURITY.md).

- [ ] **Enforcing Access Control Rules to secure the code base against attacks (Example: two factor authentication enforcement, and/or use of ACL tools.)**

[CODEOWNERS](https://github.com/krkn-chaos/krkn/blob/main/.github/CODEOWNERS) names default reviewers and the repository uses pull-request checks. GitHub branch-protection and organization access settings should be verified and linked before this criterion is marked complete.

- [x] **Document assignment of security response roles and how reports are handled.** _(This is distinct from the security reporting process above — document who is responsible for triaging and responding to reports, not just where to send them. For reference, see the [Kubernetes Security Response Committee](https://github.com/kubernetes/committee-security-response) as a model for named membership, documented responsibilities, and a clear escalation path.)_

The maintainers are the security response team. [SECURITY.md](https://github.com/krkn-chaos/krkn/blob/main/SECURITY.md) describes private reporting, review by at least two maintainers, critical-issue escalation, severity-based response targets, and release communication.

- [x] **Document [Security Self-Assessment](https://security-assessments.openssf.org/self-assessment/getting-started-self-assessment/).**

The project's [Security Self-Assessment](SECURITY_SELF_ASSESSMENT.md) follows the CNCF TAG Security outline and records the assessed scope, trust boundaries, development practices, and known risks. It is a project self-assessment; any TAG Security joint assessment is a separate process.

- [ ] **Achieve the [Open Source Security Foundation (OpenSSF) Best Practices passing badge](https://www.bestpractices.dev/).** _(Link to your bestpractices.dev project page below.)_

The [Krkn Best Practices project](https://www.bestpractices.dev/en/projects/10548/passing) reports 91% progress toward the Passing badge as of 3 December 2026; the badge has not yet been achieved.

## Ecosystem

### Suggested

N/A

### Required

- [x] **Publicly documented list of adopters, which may indicate their adoption level (dev/trialing, prod, etc.)**

[ADOPTERS.md](https://github.com/krkn-chaos/krkn/blob/main/ADOPTERS.md) documents organizations using Krkn in production or testing capacity, with instructions for adding new adopters via PR.

- [x] **Used in appropriate capacity by at least 3 independent + indirect/direct adopters, (these are not required to be in the publicly documented list of adopters)**

The project is used by at least 3 independent organizations at the dev/test level appropriate for incubation (see [ADOPTERS.md](https://github.com/krkn-chaos/krkn/blob/main/ADOPTERS.md)):
1. **MarketAxess** (since 2024) — production use for Kubernetes reliability on AWS
2. **Red Hat OpenShift** (since 2020) — pre-release quality testing across cloud platforms
3. **IBM** (since 2023) — AI-enhanced chaos testing research integration
4. **DXC Technology** (since 2026) — pilot evaluation for internal and managed customer Kubernetes/OpenShift environments, alongside a developing chaos engineering and Krkn competence center

The project provided the TOC with a list of adopters for verification of use of the project at the level expected, i.e. production use for graduation, dev/test for incubation.

- [ ] **TOC verification of adopters.**

Refer to the Adoption portion of this document.

- [x] **Clearly documented integrations and/or compatibility with other CNCF projects as well as non-CNCF projects.**

CNCF project integrations (documented in Krkn's own documentation):
- **[Kubernetes](https://kubernetes.io/)** (CNCF graduated) — Krkn is built natively on the Kubernetes API; see the [project overview](https://krkn-chaos.dev/docs/overview/) and [scenario architecture](https://krkn-chaos.dev/docs/developers-guide/scenario-architecture/).
- **[Prometheus](https://prometheus.io/)** (CNCF graduated) — used for metrics collection and monitoring; see the [metrics validation user journey](https://krkn-chaos.dev/docs/getting-started/user-journeys/metrics-validation/) and [Prometheus health checks](https://krkn-chaos.dev/docs/krkn/health-checks/prometheus-alerts/).
- **[KubeVirt](https://kubevirt.io/)** (CNCF graduated) — dedicated KubeVirt/VMI scenarios documented in the [KubeVirt outage](https://krkn-chaos.dev/docs/scenarios/kubevirt-outage/) and [VMI outage](https://krkn-chaos.dev/docs/scenarios/vmi-outage/) guides.
- **[OCM](https://open-cluster-management.io/)** (CNCF incubating) — krkn-operator's integration supports authentication to managed clusters; see the [multi-cluster user journey](https://krkn-chaos.dev/docs/getting-started/user-journeys/multi-cluster/) and [OCM/ACM integration](https://krkn-chaos.dev/docs/krkn/#ocm--acm-integration).

Non-CNCF integrations:
- **Red Hat OpenShift** — primary enterprise Kubernetes distribution for production use cases
- **Elasticsearch** — log aggregation and indexing during chaos runs
- **Cloud providers** — AWS, Azure, GCP, IBM Cloud, VMware, Alibaba Cloud, OpenStack (native SDK integrations)
- **[Scarf](https://scarf.sh/)** — package distribution gateway (`krkn-chaos.gateway.scarf.sh`) used for release artifact distribution and download analytics
- **[krknctl](https://github.com/krkn-chaos/krknctl)** — CLI client providing a UX layer over the krkn API

## Additional Information
