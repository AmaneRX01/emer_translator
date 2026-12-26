---
name: {{skill_name}}
description: {{title}}：用 {{command}} 读取 packet，提交逐条标记。
---

# {{title}}

入口：`{{command}}`（工作目录就是本 harness 目录）。

| 命令 | 用途 |
|---|---|
| `brief [块]` | 翻译指导：本阶段对该块（或全部块）适用的指导文档 |
| `packet <块> [--row <行>]…` | 本块（或指定行）的比对配对与前后语境 |
| `submit <文件> [--row <行>]…` | 提交一块的比对；`--row` 须与取 packet 时相同 |
