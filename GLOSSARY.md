# Agent Evaluation Suite

A measurement instrument for comparing agent configurations on representative engineering capabilities.

## Language

**Capability**:
A discrete engineering responsibility evaluated against its own requirements and evidence.
_Avoid_: Overall model intelligence

**Model Configuration**:
The complete subject of a comparison, including the model identity, inference route, reasoning settings, harness, instructions, tools, permissions, and other material execution settings.
_Avoid_: Model (when referring to an entire evaluated configuration)

**Controlled Track**:
An experimental comparison using common tasks, instructions, harness and equivalent tools, with optional production transformations minimized.
_Avoid_: Intrinsic model benchmark

**Production Track**:
An experimental comparison of configurations as intended for actual engineering use.

**Deterministic Score**:
A result derived from executable verification or predefined structured assertions without discretionary judgment.

**Adjudicated Score**:
A result derived from a predefined semantic rubric when discretionary assessment is required.
_Avoid_: Executable ground truth

**Role Selection**:
An evidence-based recommendation about which configuration is suitable for a particular engineering responsibility.
_Avoid_: Universal model ranking

**Evaluation Framework**:
The reusable software responsible for executing evaluation experiments, collecting evidence, invoking verifiers and recording results.
_Avoid_: Agent harness

**Agent Harness**:
The execution system through which a model receives engineering instructions, invokes tools and produces a candidate output.
_Avoid_: Evaluation framework

**Protected Evaluation Assets**:
Evaluation material whose disclosure would violate confidentiality, expose expected answers, or undermine the validity of future comparisons.

**Cost per Successful Attempt**:
Total actual cost of all attempts in the declared comparison divided by the number of successful attempts; undefined if no attempt succeeds.

**Cost per Successful Planned Slot**:
Total actual campaign expenditure divided by the number of successful planned slots; undefined if no planned slot succeeds. This is the primary campaign monetary metric (Q77). Include all known charges, such as shared infrastructure, recovery, failed or interrupted attempts, and retries, whether or not they can be attributed to an attempt. Report unknown costs as unknown, not zero, and do not double-count provider and proxy telemetry.

**Experiment Manifest**:
The versioned identity and declared conditions of an experiment, including its corpus, configurations, environment, applicable policy and scoring protocol.

**Protected Corpus**:
The versioned collection of nonpublic representative tasks and evaluator-owned assets used for protected comparisons.

**Operational Interruption**:
Termination of an attempt for an execution safeguard or external limitation, distinct from a completed determination of candidate correctness.

**Task**:
A versioned engineering exercise with declared inputs, expected outcomes and verification criteria.

**Attempt**:
One execution of a Model Configuration against a Task under a declared experiment protocol.

**Candidate**:
The untrusted task output produced by an evaluated agent.

**Verifier**:
The independent mechanism that establishes whether a Candidate satisfies declared evaluation criteria.

**Verifier Qualification**:
Evidence that a Verifier accepts valid candidates, rejects relevant invalid candidates and reliably produces the intended evaluation results.

**Development Partition**:
Tasks used to build and debug evaluation infrastructure.

**Calibration Partition**:
Tasks used to qualify evaluators and refine experimental methodology.

**Held-out Partition**:
Tasks reserved for comparisons without material tuning feedback from their answers, task-specific outcomes, diagnostics or materially equivalent variants; status is relative to the comparison and exposure history.

**Task Contract**:
The declared inputs, authorized actions, required outputs and evaluation criteria of a Task.

**Mandatory Gate**:
A non-compensable task requirement whose failure prevents a correctness pass.

**Diagnostic Score**:
A measure of a Candidate's performance on declared criteria that cannot override a Mandatory Gate.

**Execution Status**:
The observed lifecycle outcome of an Attempt, distinct from its correctness.

**Correctness Disposition**:
The independently established pass, fail, pending adjudication or undetermined outcome of evaluating a Candidate.

**Evaluation Assertion**:
A declared criterion whose satisfaction is determined using qualified verification evidence.

**Capability Profile**:
The separate correctness, gate and diagnostic outcomes for an engineering Capability, accompanied by efficiency and reliability observations.

**Known Defect**:
A distinct defect established independently in a Task's declared defect inventory before the comparison, distinct from Novel Findings validated during that comparison.

**Novel Finding**:
A reported defect not already established in the task's expected findings; its validity requires independent verification.

**Planned Trial Slot**:
One declared task, configuration and repetition combination in an Experiment Manifest; linked infrastructure retries do not create additional planned observations.

**Infrastructure Error**:
An independently established execution failure attributable to the evaluation environment rather than the evaluated agent's behavior or a task-required recovery response.

**Corpus Provenance**:
The origin and exposure classification of a Task, distinguishing public historical, protected historical and novel variant workloads.

**Evaluation Backend**:
An evaluation framework integration that executes tasks and produces evidence under the suite's declared evaluation semantics.
_Avoid_: Agent Harness

**Role Eligibility**:
A configuration's evidence-supported satisfaction of predeclared capability and mandatory gate requirements for a specific engineering responsibility.

**Campaign**:
A declared collection of planned trial slots executed under one versioned experiment manifest and protocol.

**Retained Evidence**:
The material artifacts and records preserved to substantiate evaluation outcomes, provenance, diagnostics and any supported regrading.

**Campaign Completion Coverage**:
The proportion of planned trial slots with resolved correctness dispositions, reported separately from success among scored slots.

**Grade Correction**:
Replacement of a demonstrably invalid grade with a valid disposition against unchanged task requirements, or an undetermined disposition when evidence is insufficient.
_Avoid_: Grade history, new model attempt
