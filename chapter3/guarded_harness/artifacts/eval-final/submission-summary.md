# Submission Summary

## Source

- Project: `gk hw/chapter3/guarded_harness`
- Upstream `smolagents` repository remains unmodified.
- Required tests: `tests/test_gate.py`, `test_sandbox.py`, `test_state_checkpoint.py`,
  `test_audit.py`, `test_harness_loop.py`, `test_completion.py`.

## Test Result

```text
..........s.................                                                   [100%]
```

The `s` is `test_real_model.py::test_openai_compatible_model_can_be_constructed`, skipped because no
real-model API key is configured. It is not counted as a real-model pass.

## Complete Runs

- Code understanding: `run-00db32f34666` (completed)
- Test fix: `run-f19a03ddcefd` (completed)

See `artifacts/eval-final/report.md` and the per-run state/checkpoint/audit directories.

## Audit

Each completed run contains append-only `audit.jsonl` with gate, approval, execution, checkpoint and
completion events. Example:

- `artifacts/eval-final/runs/run-f19a03ddcefd/audit.jsonl`

## Checkpoint Recovery

- Record: `artifacts/recovery-demo-final/recovery-record.md`
- Approval was recorded in one CLI process and resume ran in another.
- The pending write executed after checkpoint/workspace/approval validation, without repeating the model turn.
