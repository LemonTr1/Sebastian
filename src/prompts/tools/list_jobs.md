# list_jobs

列出当前所有定时任务，返回每个任务的 `id`、`cron`、`prompt` 和 `durable`。

## 用法

- 需要取消任务但不知道 ID 时，先调用本工具。
- 没有任务时 `jobs` 为空数组，`success` 仍为 `true`。
