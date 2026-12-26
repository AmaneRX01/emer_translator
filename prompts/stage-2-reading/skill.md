---
name: emt-{{stage}}
description: {{title}}阶段：用 {{command}} 逐块阅读原文、提交每块梗概，再整理并提交私有 world。
---

# {{title}}

入口：`{{command}}`（工作目录就是本 harness 目录）。

| 命令 | 用途 |
|---|---|
| `brief [块]` | 翻译指导：本阶段对该块（或全部块）适用的指导文档 |
| `meta` | 用户维护的基础资料 |
| `plan [--all]` | 程序分派的路径、待交块和等待的可见前文，长列表用 `--all` 展开 |
| `read [块] [--path 路径ID]` | 阅读分派路径的待交原文，已交的块可直接取梗概 |
| `context <块> [--path 路径ID] [--since 已读块 \| --all]` | 默认回顾最近 3 块可见梗概，跳读后用 `--since` 补充，新会话用 `--all` 恢复。连续阅读直接用 `read` |
| `blocks`、`block <块>` | 原作块列表、指定块的原文，供主 Agent 核实 |
| `speakers`、`chapters`、`choices`、`graph` | 说话人、章节、选择肢、跳转 |
| `summaries [--page N] [--limit N]` | 首页汇总自己的全部梗概，阅读发现每页 20 条，可用 `--all` 展开（缺块时退出 1） |
| `submit reading <文件> [--path 路径ID]`、`submit world <文件>` | 校验并提交 |
| `status [--all]` | 梗概覆盖、追加原文和退回重做的块或 world 主题 |

## 交付

- 草稿写在本目录；草稿本身不算交付，必须用 `submit` 提交，校验通过才入库。
- 未通过时按报告修正后重新提交。路径子 Agent 沿用已交梗概；主 Agent 可以不带 `--path` 修订既有提交。
