---
name: emt-{{stage}}
description: {{title}}阶段：用 {{command}} 汇集各 harness 的私有成果，写共享知识与项目梗概，登记去向，把分歧交用户裁定。
---

# {{title}}

入口：`{{command}}`（工作目录就是本 harness 目录）。你是统筹，不是翻译者。

| 命令 | 用途 |
|---|---|
| `brief [块]` | 翻译指导：本阶段对该块（或全部块）适用的指导文档 |
| `meta`、`blocks`、`block`、`search`、`speakers`、`chapters`、`choices`、`graph` | 基础资料与原文 |
| `gather <world\|consistency\|style\|reading> [--harness h] [--key 来源键] [--block 块]` | 私有条目、提交编号与纳入判定 |
| `shared [种类] [--key 共享键] [--block 块]` | 省略参数看索引，指定种类或完整键看正文 |
| `tags` | 已定义的标签，供 guide 的 `tags` 选用 |
| `tag-plan [方案.json]` | 省略文件时把当前方案写入 `routing-template.json`，给文件时预览每块的有效标签与各阶段可见指导，并返回预览编号 |
| `tag-apply <方案.json> --confirmed <编号>` | 在本 harness 对话展示预览并等用户明确确认后，按该预览登记全项目标签并发布指导 |
| `put <文件>`、`drop <键>` | 写入或删除共享条目 |
| `reopen <提交ID> --reason <原因>` | 退回指定阅读或规则成果，原 harness 按同一键补交 |
| `reopen-shared <键> --reason <原因>` | 退回共享成果或统筹记录，列入本阶段待办 |
| `ruling <文件>` | 登记私有条目的去向 |
| `ask <文件>`、`questions [问题ID] [--state 状态] [--block 块]`、`applied <问题>` | 交用户裁定、列问题（指定 ID 看详情）、登记已落实 |
| `echoes [--cross-block]` | 跨行逐字复现的句子及规则覆盖 |
| `validate`、`reconcile`、`status` | 校验、对账、进度 |

`search`、`gather`、`shared`、`questions`、`echoes` 默认每页 20 条。用 `--limit N` 调整，保留原筛选条件加 `--page N` 续看。除 `search` 外可用 `--all` 取全部。
