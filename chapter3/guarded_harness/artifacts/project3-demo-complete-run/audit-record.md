# Audit Record

- Source: `artifacts/project3-demo-complete-run/run/audit.jsonl`
- Events: 24

| Event | Count |
|---|---:|
| `completion_check` | 1 |
| `execution` | 7 |
| `execution_started` | 7 |
| `gate` | 7 |
| `run_completed` | 1 |
| `run_started` | 1 |

The append-only audit links each Gate decision, execution start/result, test evidence,
write evidence, git diff evidence, completion check and final completion under one `run_id`.
