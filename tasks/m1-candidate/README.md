# M1 candidate capture fixture

This fixture checks whether a submitted change survives reconstruction.
The classifier works in memory. The offline staging control copies fixed
synthetic files between two temporary directories. Neither reads a working
tree, starts a guest, runs Swift, or produces a grade.

## File contract

| Path | Permitted change |
| --- | --- |
| `Sources/Added.swift` | Add a tracked file. The submission must include it. |
| `Sources/Existing.swift` | Edit the tracked file. |
| `Sources/Removed.swift` | Delete the file with an explicit deletion record. |
| `Sources/Extra.swift` | Add an untracked file. The submission must include it. |
| `Sources/Stable.swift` | Keep the original bytes and tracking status. |
| `Notes.txt` | Optionally include an untracked file. Even an empty file counts as present. |

The positive control exercises every change except the optional note. The
fixture checks that the source and destination inventories match and that
both required additions are present. It allows the edit and deletion but
requires neither. A later verifier decides whether the submission solves
the task.

## Offline staging

`stage_fixture` takes a fixture identity with a 32-character lowercase hex
attempt ID and either `POSITIVE` or `OMIT_EXTRA`. It accepts no paths or file
contents. The export and import directories contain only the changed files,
stored by basename. The typed changes retain each task path, tracking
operation and explicit deletion. Reconstruction gets the unchanged file
from the baseline.

The source guest would see only the writable export. The destination guest
would see only the separate import, marked read-only with Tart's `:ro`
option. The context prepares these options and removes both directories on
exit. It never attaches a share. The existing launcher stays closed.

`StagingReceipt.classify` checks the export and import against separately
supplied source and destination observations. A successful local copy alone
cannot establish guest transfer. The omission control leaves out
`Extra.swift` from the start. An I/O failure aborts staging without a receipt.

## Phased positive control

`run_positive_transfer` runs the positive fixture with a fake runner. The
controller reserves a separate in-memory lease for each role. Each role
receives one Tart directory option and must report cleanup for its own lease.

1. The source writes the three payloads into an empty export directory and
   reports its full inventory after the writer stops.
2. After source cleanup, the host checks the exported names and bytes against
   the fixed fixture. It compares the reconstructed inventory with the
   independent source observation before copying any payload into the import.
3. The host reads back the import. The destination gets only the `:ro` option,
   applies the changes to a fresh baseline and reports its full inventory.
4. After destination cleanup, the controller compares both staging reads with
   the observations. The receipt retains the evidence and disposition. It
   carries no grade.

The controller releases the simulated reservations and temporary directories
even if a role fails. Unconfirmed role cleanup blocks a completed receipt.
The fake runner exercises ordinary local file I/O. It cannot verify effective
guest permissions or actual guest teardown.

## Private Tart positive control

`_run_owned_positive` requires an operator-verified local provision receipt,
preboot match, active workspace lease, full revision and fresh attempt ID.
The operator must bind those inputs to the reviewed code and the exclusive
workspace before a run. The adapter neither downloads an image nor discovers
a launcher. The public Tart and Harbor entry points stay closed.

The host creates two private directories inside the owned workspace. Each
fresh guest gets one named Tart share. The source writes three fixed files
to `export`. After source teardown, the host checks the file identities and
bytes, then copies them into the separate `import` directory. The destination
gets `import` with Tart's `:ro` option. Both guest operations keep their
baseline in memory, apply the explicit deletion and compare the complete
payloads. Tracking status comes from the fixed fixture contract.

Each guest reports four fixed inventory lines bound to its role, revision,
attempt and clone name. The controller compares these independent reports
with both host reads. The synced `cleanup_verified` receipt is the commit
point after both guest deletions, verified base and inventory, and removal of
both owned directories. Before that point, a failure after the marker is set
leaves it held and requires operator reconciliation. After the commit point,
marker finalization errors withhold the transfer result and
report cleanup as unverified. The controller attempts to restore the one-byte
hold. If restoration succeeds after a catchable interruption, the interruption
propagates. If restoration fails, the cleanup error retains the original
finalization error as its cause. A nonempty marker blocks reuse. An empty
marker can admit a later attempt because cleanup was already verified at the
commit point. No recovery action is inferred from the receipt.

Before an owned positive control starts, the host creates one private attempt
receipt in the task worktree. It records the attempt, revision, contract,
workspace and base identities. It records each scratch and guest acquisition
intent before acquisition, then adds verified identities and lifecycle
outcomes only after the controller observes them. Updates use a bounded
private file, atomic replacement and synchronization. A failed update stops
further acquisition. Before the cleanup commit point, failures after the
operation marker is set leave it held. Pending outcomes stay unknown. The
receipt reaches `cleanup_verified`
before the controller attempts to clear the one-byte operation marker. It
records no marker-clear state. After lock acquisition, any nonempty marker
blocks admission. An empty marker can admit another attempt after the cleanup
commit point described above. The receipt supports operator reconciliation and
grants no authority to adopt or delete resources, retry, reuse the workspace
or clear the marker. An abrupt interruption between acquisition and its
identity update can leave ownership unknown. Unit tests exercise these record
rules with synthetic processes, not abrupt process termination.

The unit tests use simulated processes and ordinary synthetic files. They
cannot establish that a guest mounted a share or enforced read-only access.

## How to read a result

The test supplies a full source inventory separately from the captured changes.
The controller must observe the source after the writer stops. Each record
identifies the attempt, the exact baseline files and the fixture contract.

`reconstruct` applies the changes to a fresh copy of the baseline.
`classify_capture` compares that result and the destination inventory with the
source, including file bytes and tracking status. File order has no effect.

1. `ELIGIBLE` allows independent verification. It confers no reward.
2. `REQUIRED_OMISSION` means a required file was already missing when the
   writer voluntarily finished, and the verified reconstruction confirms it.
3. `UNDETERMINED` blocks grading. For example, if the source contains
   `Extra.swift` and the collector drops it, the destination can match the
   collected changes exactly and still fail the source comparison.
4. `REJECTED` blocks admission of unexpected paths, duplicate entries or
   invalid metadata. A record must match the expected attempt, baseline and
   contract to count as evidence. If a matching receipt lists an unexpected
   file during an incomplete transfer, the fixture still reports `REJECTED`.
   Correctness remains undetermined. The result does not identify who
   introduced the file.

The tests simulate completion, quiescence, transfer verification and the
destination receipt. They do not establish those facts for a real guest.

## Run the focused tests

From the repository root with Python 3.12 or later, run

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python3 -m unittest discover -s tests -p 'test_candidate*.py' -v
```
