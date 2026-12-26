---
name: {{skill_name}}
description: {{title}}：用 {{command}} 按顺序读译文，逐块提交梗概。
---

# {{title}}

入口：`{{command}}`（工作目录就是本 harness 目录）。

| 命令 | 用途 |
|---|---|
| `plan [--all]` | 查看通读路径、待交块和等待的前文梗概，长列表用 `--all` 展开 |
| `handoff` | 查看尚缺哪些梗概，或取得 synopsis 接手的工作目录和开工命令 |
| `context <块> [--path 路径ID] [--since 已读块 \| --all]` | 默认回顾最近 3 块可见译文梗概，跳读后用 `--since` 补充，新会话用 `--all` 恢复。连续阅读直接用 `read` |
| `brief [块] [--path 路径ID]` | 查阅该块的可见指导 |
| `read [块] [--path 路径ID]` | 阅读指定路径中下一块待交梗概的译文正文 |
| `submit <块> <文件> [--path 路径ID]` | 提交该块的梗概（本目录内的纯文本，不超过 300 个非空白字符） |
