---
name: {{skill_name}}
description: {{title}}：用 {{command}} 读取任务输入、提交结果。
---

# {{title}}

入口：`{{command}}`（工作目录就是本 harness 目录）。

| 命令 | 用途 |
|---|---|
| `brief [块]` | 翻译指导：本阶段对该块（或全部块）适用的指导文档 |
| `world <任务>` | 按需查阅该任务剧情视野内的共享设定 |
| `status` | 本重写项目各任务的状态 |
| `packet <任务>` | 读取文本任务包，末尾列出交稿文件和输入摘要 |
| `submit <任务> <文件> --expected-inputs <摘要>` | 提交 UTF-8 重写稿，回传任务包末尾的输入摘要 |
