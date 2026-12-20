# Keep the suite repository public

Status: Accepted (discovery decision Q1)

The owner chose to retain a public repository to use free GitHub CI instead of the originally proposed private repository. The repository's visibility does not imply permission to publish private source, evaluator-only materials, credentials, or sensitive results; the data and execution boundary remains an explicit design decision.

## Considered options

- Private repository: reduces accidental public disclosure and benchmark contamination but rejects the owner's desired public CI arrangement.
- Public repository: accepted to enable the desired CI arrangement; requires an explicit treatment of confidential and evaluator-only assets.

## Consequences

Public commits, history, CI inputs, logs and artifacts may disclose benchmark information. A public test or fixture cannot be assumed to be held out. The architecture records the public/protected boundary below. Assess disclosure and execution controls before admitting individual workloads. This decision alone does not authorize data publication or live evaluation.

## Round 2 clarification (Q10–Q12)

Accepted: the public suite contains infrastructure, documentation, schemas and synthetic demonstration fixtures; protected evaluation assets reside outside it. Public CI uses automated synthetic qualification, not live model inference. Manual infrastructure qualification is minimal and pre-release only. Treat the evaluated agent as untrusted relative to controller and verifier. Exact storage, access controls, and execution boundaries remain to be approved.

## Round 3 clarification (Q22)

Accepted: the protected corpus is a separate local Git repository, optionally backed up to a private remote. It must not require private or paid CI. Qualify protected workloads locally using automated verification; public CI exercises only the public infrastructure and synthetic inputs. Keep bulky raw execution artifacts outside Git by default. No remote or corpus has been created by this decision.

## Independent-review clarification (F02)

Protected execution must disable external framework analytics and optional result publication on the trusted host as well as applicable guest components. Harbor's inspected default usage telemetry includes evaluation metadata and can bypass guest isolation; use qualified supported controls such as `HARBOR_TELEMETRY=off` for the applicable version and verify effective host-side behavior. Authorization for admitted inference inputs is not authorization for external analytics, additional graders or publication. Local diagnostic telemetry remains permitted.
