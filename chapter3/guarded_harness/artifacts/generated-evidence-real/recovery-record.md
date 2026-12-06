# Checkpoint Recovery Record

- Run ID: `run-791c3d5706a7`
- Paused status: `waiting_approval`
- Approval ID: `appr-dbf85020fe08`
- Final status: `completed`
- Checkpoints: `step-0001.json`, `step-0002.json`, `step-0003.json`, `step-0004.json`, `step-0005.json`, `step-0006.json`, `step-0007.json`, `step-0008.json`, `step-0009.json`, `step-0010.json`, `step-0011.json`

The run paused for approval, persisted the pending Tool Call and Checkpoint,
then resumed after approval. The resume path verified the Checkpoint, approval
and workspace version before executing the pending write.

Pauses: `pauses.json`
Approvals: `approvals.json`
Audit: `run/audit.jsonl`
