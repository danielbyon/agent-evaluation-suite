# M1 candidate capture fixture

This fixture checks whether a submitted change survives reconstruction. It uses
Python values in memory. It never reads a working tree, transfers files, starts
a guest, runs Swift, or produces a grade.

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
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python3 -m unittest discover -s tests -p 'test_candidate.py' -v
```
