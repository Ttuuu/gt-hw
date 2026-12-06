# Checkpoint Recovery Record

- Run ID: `run-9fcb987f83aa`
- Paused status: `waiting_approval`
- Approval ID: `appr-23329930aa71`
- Final status: `completed`
- Checkpoints: `step-0000.json`, `step-0001.json`, `step-0002.json`, `step-0003.json`, `step-0004.json`, `step-0005.json`, `step-0006.json`, `step-0007.json`, `step-0008.json`

The run paused for approval, persisted the pending Tool Call and Checkpoint,
then resumed after approval. The resume path verified the Checkpoint, approval
and workspace version before executing the pending write.

Pauses: `pauses.json`
Approvals: `approvals.json`
Audit: `run/audit.jsonl`
