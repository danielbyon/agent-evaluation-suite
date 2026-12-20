# Compare configurations in distinct experimental tracks

Status: Accepted (discovery decisions Q4–Q5)

Compare complete Model Configurations, not bare model names. Maintain separate Controlled and Production Tracks so a comparison can distinguish relative capability under common conditions from effectiveness in the intended engineering environment.

## Considered options

- A single model-only leaderboard: rejected because model identity does not account for differences in inference route, reasoning, harness, instructions, tools or permissions.
- A single production-fidelity experiment: rejected because it obscures causal attribution when configurations differ.
- Controlled and production comparisons: accepted because each answers a different question; production evidence has greater relevance to actual role-selection recommendations.

## Invariants and failure modes

Do not combine the tracks into a single ranking or attribute a configuration-level effect to the model alone. Material configuration changes identify different subjects. Neither track establishes an intrinsic harness-independent capability score. The selected primary architecture is unchanged (Harbor + Tart, subject to M1 qualification). Exact configurations, controls, resource envelopes and pinned framework versions still require campaign or qualification decisions.

## Independent-review clarification (F06–F07)

Use a consistent task version and valid grading basis for every configuration in a comparison. When independently verified novel evidence contradicts ground truth, suspend affected comparisons and reconcile all affected grades under Q89 against unchanged requirements; distinguish the original known-defect inventory from validated novel discoveries. Material tuning informed by task-specific outcomes, diagnostics, answers or materially equivalent variants invalidates held-out status for the affected comparison even without hidden-answer access. Such tasks remain useful for calibration/regression. Aggregate pilot evidence may inform predeclared eligibility criteria; establish eligibility with fresh unaffected held-out workloads.
