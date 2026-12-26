---
name: {{skill_name}}
description: {{title}}：用 {{command}} 读取 packet，提交逐条标记。
---

# {{title}}

入口：`{{command}}`（工作目录就是本 harness 目录）。

| 命令 | 用途 |
|---|---|
| `brief [块]` | 翻译指导：本阶段对该块（或全部块）适用的指导文档 |
| `status` | 各块已审与未审的行数 |
| `packet <块> [--part N] [--row <行>]…` | 一块（每页 80 行）的原文、受审译文与逐行换行数 |
| `submit <文件>` | 提交一页或一块的审计 |
