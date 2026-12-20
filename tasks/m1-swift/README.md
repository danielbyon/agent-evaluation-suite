# M1 native Swift controls

This is the host-side implementation for
[AES #2](https://github.com/danielbyon/agent-evaluation-suite/issues/2).
It does not provision images or launch trials on its own, and is not evidence
that the pinned Harbor/Tart combination has been qualified.

- [Harbor v0.30.0](https://github.com/harbor-framework/harbor/tree/90994b2f24c3f680e5e51fa583fbdd9ba691a480)
  owns the single-step trial and verifier result. The suite imports only the
  supported custom environment and verifier, using Harbor's built-in nop agent.
  Harbor has no native macOS task enum at this pin; its compatibility default
  is not a platform observation. This task explicitly requires and observes
  Darwin arm64 and a non-root UID inside the guest.
- [Tart 2.43.0](https://github.com/openai/tart/tree/666e1bdd27a0201e7a0b1fc5c9457d4ed68a20d3)
  is represented by typed local command plans only. There is no native Tart
  executor, state-directory input or executable input in this slice. The offline
  fake has a fresh in-memory allocator that issues an exclusive capability only
  after allocation. Existing, substituted or partially allocated names without
  proof of ownership never receive a stop or delete. This does not establish
  native isolation, provenance, no-route behavior or guest-agent availability.
- The fixed public Swift fixtures are not executed on the host. The guest
  command verifies the required SDK, uses private writable paths and distinguishes
  compiler rejection from provisioning, transport, receipt and cleanup errors.
  A typed outcome belongs to the current attempt. The verifier does not return
  a score unless its fixture transport verifies absence after owned deletion.
  Unverified cleanup retains the earlier result or bounded error stage, never a score.
- The nop control has no bulk logs or artifacts to copy from the guest. An exact
  Harbor agent-log convention call is accepted without a transfer; the exact
  implicit artifact path reports absence without guest I/O. All other file
  routes and arbitrary run commands are rejected. Harbor scratch is
  trial-owned and transient. No new shared infrastructure is used.

Offline verification from the repository root:

    PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python3 -m unittest discover -s tests -v
    /bin/sh -n tasks/m1-swift/tests/test.sh

The Harbor-orchestration test uses real Harbor and a fake Tart boundary when
the pinned Harbor runtime is already installed. Otherwise it reports a skip;
the other tests use no Harbor, virtual machine, image, or network.

Use the repository's `uv.lock` with the official PyPI index and install only
locked wheels (`uv sync --locked --no-build --no-install-project`).
Host verification used the official Harbor 0.30.0 wheel (SHA-256
`2c51370f76dd17659e6a27e064362cc584e86b93111109845e6951486635e617`).
The release metadata and its 27 required dependency declarations match the
pinned upstream project. This is metadata verification, not an assertion of
a reproducible source build.

The native L3 run still requires credential-isolated provisioning of an admitted
base image and direct checks of the pinned Tart executable, guest identity, SDK,
guest-agent availability, absence of guest network access, freshness, and cleanup.
An offline pass is not native qualification.
