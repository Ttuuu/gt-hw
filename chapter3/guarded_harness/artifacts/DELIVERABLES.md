# Guarded Harness Deliverables

## 1. Source and Tests

- Source: `src/guarded_harness/`
- Tests: `tests/`
- Test config: `config/`
- Demo runner: `examples/run_project3_demo_app.py`
- User request examples: `examples/requests/`

## 2. Canonical Script-Generated Evidence

- Directory: `artifacts/generated-evidence/`
- Summary: `artifacts/generated-evidence/summary.json`
- Complete run: `artifacts/generated-evidence/run-record.md`
- Audit: `artifacts/generated-evidence/audit-record.md`
- Recovery: `artifacts/generated-evidence/recovery-record.md`
- Guard probe: `artifacts/generated-evidence/guard-probe-record.md`
- Guard probe audit: `artifacts/generated-evidence/guard-probe/audit.jsonl`
- Script: `scripts/generate_project3_evidence.py`

The script really executed baseline `npm test --`, the Harness tool loop, approvals, resume,
post-fix `npm test --`, Checkpoint writes and audit writes. The deterministic fake model only
controls which tool calls are proposed; all side effects and evidence are real.

## 2.5 Real-Model Manual Approval Run

- Directory: `artifacts/manual-approval-runs-20261206-123308/run-d7390dc4dda2/`
- Complete run record: `.../run-record.md`
- Audit summary: `.../audit-record.md`
- Audit JSONL: `.../audit.jsonl`
- State: `.../state.json`
- Checkpoints: `.../checkpoints/`
- Status: `completed`
- Human approvals: 5
- Audit events: 76

## 2.6 Real-Model Auto-Approved Evidence

- Directory: `artifacts/generated-evidence-real/`
- Summary: `artifacts/generated-evidence-real/summary.json`
- Complete run: `artifacts/generated-evidence-real/run-record.md`
- Audit: `artifacts/generated-evidence-real/audit-record.jsonl`
- Recovery: `artifacts/generated-evidence-real/recovery-record.md`
- Model: `openai`
- Status: `completed`

## 3. pytest Result

- Actual output: `artifacts/test-results.txt`
- Result: `...........s.................. [100%]`
- The skipped test is `test_real_model.py` without an API key.

## 4. Manual Complete Run

- Record: `artifacts/project3-demo-complete-run/run-record.md`
- State: `artifacts/project3-demo-complete-run/run/state.json`
- Baseline: `artifacts/project3-demo-complete-run/baseline.log`
- Post-fix: `artifacts/project3-demo-complete-run/post-fix.log`
- Run ID: `run-26751ffde400`
- Status: `completed`
- Target: `project3/samples/2_bug_fix/demo-app`

## 5. Manual Audit Record

- Summary: `artifacts/project3-demo-complete-run/audit-record.md`
- JSONL: `artifacts/project3-demo-complete-run/audit-record.jsonl`
- Original run audit: `artifacts/project3-demo-complete-run/run/audit.jsonl`

## 6. Manual Checkpoint Recovery Record

- Record: `artifacts/project3-checkpoint-recovery/recovery-record.md`
- Run: `artifacts/project3-checkpoint-recovery/run/run-f151eff768c1/`
- State: `artifacts/project3-checkpoint-recovery/run/run-f151eff768c1/state.json`
- Audit: `artifacts/project3-checkpoint-recovery/run/run-f151eff768c1/audit.jsonl`
- Checkpoints: `artifacts/project3-checkpoint-recovery/run/run-f151eff768c1/checkpoints/`
