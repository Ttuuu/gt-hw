# Checkpoint Recovery Record

- Run ID: `run-f151eff768c1`
- Paused status: `waiting_approval`
- Approval ID: `appr-8533dda683db`
- Resumed status: `completed`
- Final output: fixed after approval
- State: `artifacts/project3-checkpoint-recovery/run/run-f151eff768c1/state.json`
- Audit: `artifacts/project3-checkpoint-recovery/run/run-f151eff768c1/audit.jsonl`
- Checkpoints: `step-0001.json`, `step-0002.json`, `step-0003.json`

The run paused before the write, saved a pending approval and checkpoint in one process.
The approval was recorded in a separate CLI process. `resume` verified the checkpoint,
approval and workspace version, executed the pending write without calling the model again,
then continued to `final_answer`.
