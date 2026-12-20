# Promptfoo assessment

Status: Read-only research complete. The Owner resolved the architectural direction in Q70 and Q81. No installation, execution or dependency adoption.

## Sources and findings

- Public repository and README: https://github.com/promptfoo/promptfoo (MIT; active development; local CLI/library, model comparisons, evaluations and red teaming). GitHub metadata inspected 2026-12-20.
- Coding agents: https://www.promptfoo.dev/docs/guides/evaluate-coding-agents/ — Codex SDK and app-server, Claude Agent SDK, OpenCode SDK, structured outputs, working directories and trajectory checks.
- Codex SDK: https://www.promptfoo.dev/docs/providers/openai-codex-sdk/ — custom executable and base URL, provider configuration, CLI environment, MCP/feature overrides. SDK version preflight and event compatibility constrain divergent custom binaries; OpenCodex/Ergo compatibility unqualified.
- Codex app-server: https://www.promptfoo.dev/docs/providers/openai-codex-app-server/ — experimental protocol, local subprocess, ephemeral threads, approval request policy and rich event evidence. Does not attach to a running Desktop UI. Server reuse and thread policies must be controlled.
- Skills: https://www.promptfoo.dev/docs/guides/test-agent-skills/ — compare Skill versions and routing with named/trajectory assertions; a Skill-read signal alone is not proof of correct application.
- Deterministic assertions: https://www.promptfoo.dev/docs/configuration/expected-outputs/deterministic/ and https://www.promptfoo.dev/docs/configuration/expected-outputs/ — JSON schema, custom Python/JS assertions, trace checks, named/derived metrics. Weighted aggregation and test thresholds can override individual failures; do not use that behavior for our mandatory gates. Cost can be recorded as a diagnostic instead of a correctness threshold.
- Runtime options: https://www.promptfoo.dev/docs/configuration/reference/ — repeats, concurrency, timeout settings, hooks and metadata. No default eval-level timeout does not establish absence of provider-level or harness limits.
- Cache: https://www.promptfoo.dev/docs/configuration/caching/ — response caching enabled by default, including per-repeat cache namespaces; disable replay for fresh attempts.
- Retries: https://www.promptfoo.dev/docs/usage/command-line/ — retry-errors can remove original error rows after success; preserve original evidence externally if ever adopted.
- Sandboxed code: https://www.promptfoo.dev/docs/guides/sandboxed-code-evals/ — example uses an external Docker/Epicbox Python assertion. It is not an out-of-box native macOS two-VM lifecycle.
- Privacy: https://www.promptfoo.dev/docs/configuration/telemetry/ and https://www.promptfoo.dev/docs/red-team/troubleshooting/data-handling/ — disable unnecessary telemetry/update checks; remote red-team generation/grading can send data to additional services; disabling remote generation is not a network boundary. No authorization for additional external grading or public uploads.
- Harbor comparison: https://docs.harborframework.com/tasks/overview and https://docs.harborframework.com/tasks/verifier — native task packages, executable verifiers, independent verification environments and declared artifact handoff. Native local macOS/Tart integration still requires qualification.

## Fit to approved requirements

Promptfoo is a credible evaluation framework, especially for structured planning/review/readiness outputs, Skills, MCP traces, tool-policy behavior and comparing prompt or model configurations. Its deterministic assertion library and rich Codex app-server integration are meaningful advantages. It is not limited to single-turn prompts.

The decisive architecture criterion is safe execution of representative repository-changing workloads on macOS with a fresh agent guest, separate verifier guest, controlled artifact transfer and independently protected scoring. Harbor already owns the general two-environment trial lifecycle; Promptfoo documentation inspected does not establish an equivalent first-class Tart or isolated verifier lifecycle. Promptfoo can be extended through custom providers, hooks and external scorers, but replacing Harbor with it could require implementing that lifecycle ourselves. Neither framework's Tart compatibility has been demonstrated. Do not conflate support for running on macOS with native isolated macOS workload support.

## Original recommendation

Keep Harbor + Tart as the primary architecture. Do not add Promptfoo as a mandatory second evaluation engine or create a duplicate corpus. Retain Promptfoo as a serious alternative during the first integration milestone, particularly if it provides a simpler secure macOS integration, or as an optional narrowly justified tool for Skill/app-server protocol evaluation if an actual Harbor gap emerges. Inspect AI remains another fallback. Evaluate the same synthetic acceptance contract before any framework substitution. Use native Harbor rewards and qualified domain-specific verifiers first; do not introduce routine model judging, arbitrary cost/latency gates, replayed responses, or automatic removal of failed attempts.

No claims of runtime qualification, exact release compatibility, provider billing accuracy or secure Tart integration are made.

## Owner disposition (Q70, Q81)

Harbor + Tart remains the primary architecture, subject to M1 qualification. Codex CLI is the initial harness. Consider Promptfoo during integration qualification as a fallback if the primary integration does not meet the acceptance contract, or as a narrowly scoped additional framework for a demonstrated unmet requirement. Inspect AI remains another fallback. Qualify alternatives against the same acceptance contract before adoption.

Keep framework-specific code local from the start. If a second backend is justified, hide the actual dependencies behind a suite-owned interface based on demonstrated common requirements. Until then, defer generalized abstraction and do not duplicate the semantic corpus. Q20 and Q28 still rule out speculative universal infrastructure. No integration has been experimentally qualified.
