# M1 native Swift controls

This is the host-side implementation for
[AES #2](https://github.com/danielbyon/agent-evaluation-suite/issues/2).
The default native entry point remains closed. The private host adapter
requires an operator-verified, locally staged base and does not automatically
provision images or run trials.

- [Harbor v0.30.0](https://github.com/harbor-framework/harbor/tree/90994b2f24c3f680e5e51fa583fbdd9ba691a480)
  owns the single-step trial and verifier result. The suite imports only the
  supported custom environment and verifier, using Harbor's built-in nop agent.
  Harbor has no native macOS task enum at this pin; its compatibility default
  is not a platform observation. This task explicitly requires and observes
  Darwin arm64 and a non-root UID inside the guest.
- [Tart 2.43.0](https://github.com/openai/tart/tree/666e1bdd27a0201e7a0b1fc5c9457d4ed68a20d3)
  has a private host adapter behind a closed native admission entry point. The
  tests compose the adapter and Harbor with synthetic staging evidence and
  mocked processes. Names are reserved before cloning; stop or delete require
  positive ownership. Unverified cleanup blocks reuse of the workspace. The
  synthetic tests alone do not establish native provenance, isolation, or
  guest-agent availability.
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

## Native qualification

The two fixed controls passed on [commit `0ef1672c3d59a6abcc061b8f82cc6c110fdc18e445e4dd71f68c8e249aaf5468`](https://github.com/danielbyon/agent-evaluation-suite/commit/0ef1672c3d59a6abcc061b8f82cc6c110fdc18e445e4dd71f68c8e249aaf5468),
tree `600a4bd94d490d1c3f69086ad921e3e20972edc9fe8e16c5b4dbde523fbf9492`:

| Fixed control | Observed result | Reward | Cleanup |
| --- | --- | ---: | --- |
| Valid Swift | Compiled | 1 | Verified |
| Deliberate Swift type error | Compiler rejected | 0 | Verified |

Each control ran in a fresh isolated Tart guest cloned from the same stopped,
digest-pinned [Cirrus Labs Tahoe/Xcode image](https://github.com/cirruslabs/macos-image-templates/pkgs/container/macos-tahoe-xcode).
The second control ran only after cleanup of the first was verified.
Both guests reported Darwin arm64, a non-root UID, macOS 26.6.2 (25G83),
Xcode 27.2 (27B52), SDK 27.2, and Swift 6.4.2. The owned guest-agent control path
worked with the private discard-only network attachment, no host mounts, and
no credential forwarding. Neither trial booted or modified the staged base.
Only the staged base remained after the run.

An earlier invocation refused a macOS-added environment key before any guest
or control started. The corrected operator invocation validated and removed
only that key before enforcing the same strict environment. That preboot
refusal is not a failed guest trial. Separately, the same source passed 61
local tests with synthetic Tart operations; no hosted CI workflow was
configured. This qualifies the two fixed controls only, not broader Codex,
other workloads, or M2.

This documentation update does not change the implementation or fixtures. It
does change a file included in the exact operator input snapshot; the native
receipt is for the commit and tree above, not a byte-identical rerun after the
documentation edit.

## Upstream references

- Harbor: [official 0.30.0 wheel](https://pypi.org/project/harbor/0.30.0/),
  [pinned custom environment interface](https://github.com/harbor-framework/harbor/blob/90994b2f24c3f680e5e51fa583fbdd9ba691a480/src/harbor/environments/base.py),
  and [Apache-2.0 license at the tested revision](https://github.com/harbor-framework/harbor/blob/90994b2f24c3f680e5e51fa583fbdd9ba691a480/LICENSE).
- Tart: [official 2.43.0 release](https://github.com/openai/tart/releases/tag/2.43.0),
  [pinned guest-agent exec](https://github.com/openai/tart/blob/666e1bdd27a0201e7a0b1fc5c9457d4ed68a20d3/Sources/tart/Commands/Exec.swift),
  [file-descriptor network attachment](https://github.com/openai/tart/blob/666e1bdd27a0201e7a0b1fc5c9457d4ed68a20d3/Sources/tart/Network/NetworkFD.swift),
  and [FSL-1.1-ALv2 at the tested revision](https://github.com/openai/tart/blob/666e1bdd27a0201e7a0b1fc5c9457d4ed68a20d3/LICENSE).
- The public image was pinned by OCI digest
  `sha256:f8315a2f627daf64ab2c4e11d29a4d267953902a16151ee28fcdd7185927c317`.
  See Apple's [macOS Tahoe agreement](https://www.apple.com/legal/sla/docs/macOSTahoe.pdf)
  and [Xcode and Apple SDKs agreement](https://www.apple.com/legal/sla/docs/xcode.pdf)
  separately from Harbor and Tart. The two trials ran serially on one
  operator-owned Apple Mac. This repository does not distribute the image or
  make a license or redistribution determination.
