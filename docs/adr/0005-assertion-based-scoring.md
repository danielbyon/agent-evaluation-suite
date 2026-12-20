# Prefer objective assertion profiles to weighted quality scores

Status: Accepted (Q46–Q55)

Use capability-specific deterministic assertions and native checks; keep mandatory gates, diagnostic dimensions, semantic adjudication and efficiency independent. Prefer binary assertions, with explicitly specified and qualified graded criteria only when necessary. Do not require a single weighted quality score or an LLM-based judge pipeline.

## Considered options

- The handoff's proposed manually weighted planning rubric: not adopted because the percentages lack an established empirical basis and can obscure mandatory failures.
- Exact answer-text matching: rejected because legitimate alternative designs and findings can differ in wording and implementation.
- Routine model judging or manual adjudication of every attempt: rejected as a source of nondeterminism, grader bias, and operational cost.
- Assertion-based profiles with exceptional adjudication: accepted to maximize independently verifiable evidence while acknowledging genuinely semantic uncertainty.

## Invariants and consequences

Mandatory failures cannot be compensated by partial checks or high averages. Report assertion counts, applicability, unknowns, execution status and correctness separately. Do not score unresolved novel findings as false positives. Reference solutions qualify the verifier; they do not prescribe the only acceptable implementation. A structured claim must be supported by evidence, not merely echo the requirement. Capability-level results inform advisory role selection rather than a universal leaderboard. Statistical aggregation, evidence matching, denominator conventions and selection thresholds are separate decisions.

## Final clarification (Q89)

When a verified infrastructure or verifier defect produced an invalid grade against unchanged requirements, correct and requalify the verifier, then overwrite affected invalid grade records consistently using sufficient already-retained evidence. Regenerate affected aggregates. If evidence is insufficient, replace the invalid grade with undetermined and require a new authorized evaluation. Preserve actual execution facts, cost and the actual corrected verifier identity, not the invalid grade. An incorrect grade is not provenance. No grade-history ledger, supersession architecture, dedicated v1 regrading subsystem or speculative retention solely for future corrections. Changed requirements or policy use a new task version and evaluation; Q72 recovery of an initially unscored candidate is distinct.

## Independent-review clarification (F06)

Independently verify novel discoveries. A verified discovery that contradicts the task's established ground truth suspends affected scoring/comparisons pending consistent reassessment. Distinguish the original known-defect inventory from verified novel discoveries and report corrected-inventory metrics separately. Use the same corrected ground truth and applicable gates for all affected candidates; a supposed clean control containing a confirmed mandatory blocker cannot retain incompatible no-findings passes. Qualify the correction and overwrite invalid grades under Q89, or replace with undetermined when evidence is insufficient; refresh affected aggregates. Changed requirements use a new task revision. No extra history or retention architecture. Qualify synthetic clean-control invalidation and missing evidence.
