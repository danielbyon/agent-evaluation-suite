# Isolate additional evaluation framework backends

Status: Accepted architectural constraint (Q70); interface design open.

Retain Harbor as the primary evaluation framework and consider Promptfoo or another backend only for an established requirement. If a second backend is introduced, the suite must abstract that dependency rather than expose framework-specific behavior throughout the evaluation methodology.

## Considered options

- Harbor-only architecture with native task packages: current preferred baseline; avoids duplicating maintained functionality.
- Two independent framework-specific suites: rejected because they would duplicate workloads, scoring rules and analysis and risk inconsistent measurement.
- A speculative universal execution framework or task format: rejected under Q20/Q28. The owner requires insulation from a second actual dependency, not an unconditional new framework.

## Consequences and invariants

Preserve common task requirements, mandatory gates, independent verification, outcome semantics and comparable evidence across supported backends. Backend-specific native execution features remain usable. Introducing another backend must not silently change the meaning of a task or score. Cross-backend performance comparisons require explicit experimental configuration and qualification. The precise interface and task representation boundary are not yet approved; no second framework implementation is authorized.

## Round 9 clarification (Q81)

Localize Harbor-specific integration code now, without building a speculative generalized framework interface. Extract a common backend interface only when a second actual backend is justified; the owner explicitly directs avoiding v1 over-engineering. Suite-owned semantics, gates, experiment identity and analysis remain distinct from the backend's native task configuration, lifecycle, verifier invocation, telemetry and recovery. No second backend or framework rewrite is authorized.

## Independent-review clarification (F03–F05)

Suite-owned semantics include evidence acceptance, reward/outcome validity, recovery eligibility, and preservation of actual attempt facts. The backend supplies native operations and executes authorized recovery rather than deciding what evidence or retry is acceptable. Disable destructive automatic retries by default; prevent destructive native resume/replay before reconciliation and preservation of compact attempt facts and any trustworthy candidate. Bind recovery to exact task/slot/attempt/candidate identity; prefer verifier-only recovery where sufficient and never replace a valid model failure. Native reward flags and agent trajectories do not establish independent correctness or historical compliance. Reconcile copied usage on native regrade so it is not double-counted, and overwrite invalid grades under Q89. Prefer existing options/hooks/regrade facilities; no new scheduler, recovery database, audit platform or generalized multi-backend interface in v1.
