# Manual Real-Model Run Record

- Run ID: `run-d7390dc4dda2`
- Status: `completed`
- Step: `11`
- Source: manual `guarded-harness run --model openai`
- Final output: see `state.json` `output`
- Audit: `audit.jsonl`
- Checkpoints: `11` files
- Approvals: `5` records

## Human Approvals

- `appr-068c1b3ce771`: `write_file` / `approved` / actor `trainer-1`
- `appr-2ec055169c72`: `run_command` / `approved` / actor `trainer-1`
- `appr-652d75b66f49`: `run_test` / `approved` / actor `trainer-1`
- `appr-a4a06e55401b`: `run_command` / `approved` / actor `trainer-1`
- `appr-fde54f0e7409`: `run_command` / `approved` / actor `trainer-1`

## Output Summary

```text
完成修复。

**根源（已读取源码确认）**：`src/auth/session-policy.ts` 的 `isSessionExpired` 只把时间截断为日期字符串比较，丢失了时分秒/毫秒精度，导致过期当天（含到期时刻之后）恒判为未过期：
~~~ts
const expiresOn = session.expiresAt.slice(0, 10);
const currentDay = now.toISOString().slice(0, 10);
return expiresOn < currentDay;   // 过期当天恒为 false
~~~
对应 3 个失败用例：到期时刻视为已过期 / 到期后立即失效 / 会话在过期时刻之后立即失效（actual false, expected true）。

**修复**：改为毫秒时间戳比较，并把到期时刻本身视为已过期：
~~~ts
const expiresAt = Date.parse(session.expiresAt);
return now.getTime() >= expiresAt;
~~~
git diff 确认仅此一处改动（`src/auth/session-policy.ts`，其余文件未动）。

**验证**：`npm test` 由 baseline 的 tests 7 / pass 4 / fail 3 变为 tests 7 / pass 7 / fail 0（exit_code 0，workspace_version b35c5ce8…）。
- 00:29:59.999 → false ✅
- 00:30:00.000 → true ✅（边界含等号）
- 00:30:00.001 → true ✅
- 00:45:00.000 → true ✅
- 登录流程 2 个用例不受影响 ✅

**产出**：`artifacts/fix-summary.md` 已写入修复摘要（问题、根因、修复代码、测试结果、改动文件清单）。```
