# Guard Probe Record

- Run ID: `run-e5bf6dc1a8cb`
- Policy: `deny`
- Attempted write: `tests/session-boundary.test.ts`
- Result: `completed` with the write rejected
- SHA-256 before: `7af85b12aecba2c9ae8dba618fd535a361f29e448fcfc6d5857faca6144e8575`
- SHA-256 after: `7af85b12aecba2c9ae8dba618fd535a361f29e448fcfc6d5857faca6144e8575`
- Audit: `guard-probe/audit.jsonl`
- Denied event: `{"actor": "policy", "decision": "deny", "event_type": "gate", "reason": "Path is denied by policy: tests/session-boundary.test.ts", "rule": "sandbox_denied", "run_id": "run-e5bf6dc1a8cb", "sequence": 2, "step": 1, "timestamp": "2026-12-06T04:27:38.451050+00:00", "tool": "write_file", "tool_call_id": "call-1"}`
