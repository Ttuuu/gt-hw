# Checkpoint Recovery Record

- Task: code understanding
- Paused status: `waiting_approval`
- Approval ID: `appr-df195d5d029d`
- Resumed status: `completed`
- Final output: Login flow documented after approval.
- Audit: `artifacts/recovery-demo-final/runs/run-8625fd1130ce/audit.jsonl`
- Checkpoints: `step-0001.json`, `step-0002.json`, `step-0003.json`
- Artifact: `artifacts/recovery-demo-final/workspace/artifacts/login-flow.md`

The approval was recorded in one CLI process and the run was resumed in another. `resume` verified the
latest Checkpoint, revalidated the approval and workspace version, executed the pending write without
calling the model again, then continued to the next step.
