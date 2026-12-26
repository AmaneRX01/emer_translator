---
name: {{skill_name}}
description: {{title}}：用 {{command}} 读取改写稿、提交切分后的消息。
---

# {{title}}

入口：`{{command}}`（工作目录就是本 harness 目录）。

| 命令 | 用途 |
|---|---|
| `brief [块] [--edition 版本]` | 省略版本只看通用指导，任务包自动按版本选取 |
| `status` | 分配给本目录的各任务（可跨多个版本）及其状态 |
| `packet <任务>` | 一个任务的完整输入 |
| `submit <任务> <文件> --expected-inputs <摘要>` | 提交整理结果；摘要见 packet 末尾的交稿命令 |
