---
name: {{skill_name}}
description: {{title}}：用 {{command}} 读取 packet，提交逐条标记。
---

# {{title}}

入口：`{{command}}`（工作目录就是本 harness 目录）。

| 命令 | 用途 |
|---|---|
| `brief [块]` | 翻译指导：本阶段对该块（或全部块）适用的指导文档 |
| `packet [--block <块> [--row <行>]…]` | 定文成员；缺省为计划内全部块，`--block` 限定一块，再加 `--row` 限定其中的行 |
| `submit <文件> [--block <块> [--row <行>]…]` | 提交扫描；范围参数须与取 packet 时相同 |
