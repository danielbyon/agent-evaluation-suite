# Keep candidate execution separate from verification

Status: Accepted (Q12, Q29–Q31)

Use separate agent and verifier environments with controlled candidate artifact transfer, independent evaluator-owned evidence and automated verifier qualification. Production-fidelity tools use task-scoped instances rather than actual privileged production services.

A shared mutable environment, agent-reported success, or access to hidden tests creates opportunities to alter the measurement and expose expected answers. Separate guests are necessary but not sufficient: executing untrusted candidate code in the verifier must not grant access to scoring controls or the ability to forge rewards. Qualify relevant positive, negative and manipulation controls; do not enforce a single historical implementation where alternative solutions satisfy the contract. Exact isolation, transfer and privilege mechanisms remain to be approved.

## Round 5 clarification (Q40, Q44)

Transfer declared candidate outputs only, reconstruct them against a trusted baseline, and protect verifier scoring controls even while executing candidate code. Keep execution status distinct from correctness disposition. A voluntarily completed attempt missing mandatory output fails; interrupted or unscorable attempts remain undetermined, not inferred passes or correctness failures. Exact transfer, execution isolation, reward integrity and stopping mechanisms remain unqualified.

## Independent-review clarification (F03, F05)

Scoring requires independently validated capture and reconstruction of the actual authorized candidate, with completeness and integrity checked across collection, filtering and transfer. Harbor's conventional artifact directory has no implicit authorization; constrain or disable it. Verified voluntary omission fails, failed/unverifiable required capture is undetermined and recovered under the approved infrastructure policy, and unauthorized transfer is rejected with independently established violations classified correctly. Do not infer an agent violation from backend behavior alone. Historical assertions require independently observed actions and adequate coverage; final state and agent-owned trajectories alone cannot establish compliance. Redesign unobservable assertions before admission and reject tasks whose mandatory gates cannot be independently established. Lost observation leaves affected assertions undetermined unless independently established evidence proves a disposition. No general audit subsystem.
