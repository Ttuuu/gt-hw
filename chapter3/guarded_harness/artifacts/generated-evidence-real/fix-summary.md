# 修复摘要：会话过期只比较日期

## 问题
`src/auth/session-policy.ts` 的 `isSessionExpired` 把 `expiresAt` 和当前时间都截断成日期字符串（`slice(0, 10)`）后用字典序比较：

```ts
const expiresOn = session.expiresAt.slice(0, 10);
const currentDay = now.toISOString().slice(0, 10);
return expiresOn < currentDay;
```

导致同一天内的时间被完全忽略：
- 到期时刻（`00:30:00.000Z`）本身与 45 分钟后都被判为「未过期」；
- 只有跨到下一个日期才会过期，粒度错误。

## 复现
`npm test --` → exit_code=1，7 个测试中 3 个失败（`false !== true`）：
- tests/session-boundary.test.ts「到期时刻视为已过期」
- tests/session-boundary.test.ts「到期后立即失效」
- tests/session-policy.test.ts「会话在过期时刻之后立即失效」

## 修复
改为按毫秒级时间戳比较，并把到期时刻视为已过期（`>=`）：

```ts
export function isSessionExpired(session: ExpiringSession, now: Date): boolean {
  const expiresAt = Date.parse(session.expiresAt);
  if (Number.isNaN(expiresAt)) {
    return false;
  }
  return now.getTime() >= expiresAt;
}
```

- 使用 `Date.parse` 保留完整时分秒毫秒信息，并正确处理时区偏移；
- 无效日期（`NaN`）返回 `false`，避免把解析失败误判为过期（可视为安全默认值，行为与之前「无法比较即不过期」一致）。

## 验证
`npm test --` → exit_code=0：7 passed / 0 failed（原 3 个失败全部通过，其余 4 个仍通过）。

## 变更文件
- `src/auth/session-policy.ts`
