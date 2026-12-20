# Adopt Harbor and Tart for macOS-only workload execution

Status: Accepted architectural direction (Q26–Q28, Q32 and owner macOS-only amendment); integration unqualified.

Use Harbor's native task format, execution lifecycle, verification, results and local viewer, with Tart as the intended native macOS environment. The owner only requires macOS workload execution; remove the earlier Linux-first backend proposal. Prefer maintained integrations and limit custom code to demonstrated gaps.

## Considered options

- New general-purpose evaluation runtime or framework-independent task abstraction: rejected as duplication.
- Harbor plus a separate Inspect AI pipeline: not adopted by default; Inspect AI remains a fallback for an unmet requirement.
- Linux/container-first execution: superseded by macOS-only scope.
- Direct execution on the primary Mac: rejected as the default because candidate execution would lack the intended isolation.

## Invariants and failure modes

- Do not substitute Linux execution for required macOS evidence.
- Verify agent and verifier environment lifecycles, native toolchain support, candidate transfer, network and credential boundaries, and compatibility with the initial Codex harness.
- Harbor's current upstream TaskOS schema lacks macOS (https://github.com/harbor-framework/harbor/issues/3386); macOS paths and adapter assumptions need qualification against the selected version. Existing macOS cloud environments are not proof of local Tart integration.
- GitHub-hosted arm64 macOS runners do not support nested virtualization; do not claim hosted synthetic checks qualify the real guest lifecycle.
- No paid/privately hosted CI dependency; actual integration qualification must have a viable local path.
- Report capability and evidence limitations explicitly. A material framework or scope change requires owner adjudication.

## Round 5 clarification (Q35–Q39)

macOS is the execution OS; portable tasks and qualified iOS Simulator tasks remain in scope. First qualify Harbor/Tart using synthetic workloads. Hosted public CI uses simulated lifecycle checks; actual integration qualification runs automatically on the local Mac. Use fresh guest clones from maintained upstream Tart macOS/Xcode images, not self-built or self-hosted base images. The owner identified `ghcr.io/cirruslabs/macos-tahoe-xcode:latest` as an example. Pin the actual environment; precise digest/update/availability semantics require confirmation. Provision additional dependencies reproducibly and avoid persistent agent or credential state. Restrict guest networking and qualify the actual host/inference boundaries.

## Round 6 clarification (Q45)

Resolve maintained upstream image tags to immutable OCI digests before qualification and experiment execution; retain the actual environment identity and tool versions, and reuse Tart's local cache. A changed digest is a new environment revision requiring affected qualification. An unavailable pinned image is a reported reproducibility limitation, not authorization to substitute a newer image. No self-hosted image registry or custom base image pipeline. Actual digest retrieval and guest lifecycle support remain unqualified.

## Independent-review clarification (F01–F02)

Tart's inspected default clipboard channel is independent of guest networking; disable it in both agent and verifier guests, prohibit undeclared host integrations/directory shares and qualify actual bidirectional isolation with synthetic sentinels. Disable external framework analytics and optional result publication for protected runs and verify host-side enforcement. M1 must also establish actual guest privileges, candidate/test integrity, capture and recovery under the selected native integration. The research identities and specific upstream findings are in the decision record. Historical Cirrus licensing descriptions do not establish the license of the selected Tart release; verify that release's terms at M1.
