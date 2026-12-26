---
name: emt-{{stage}}
description: {{title}}阶段：用 {{command}} 检索并保存证据，独立提交四类一致性约束与两类风格。
---

# {{title}}

入口：`{{command}}`（工作目录就是本 harness 目录）。本目录延续一个阅读 harness 的成果。

| 命令 | 用途 |
|---|---|
| `brief [块]` | 翻译指导：本阶段对该块（或全部块）适用的指导文档 |
| `meta` | 用户维护的基础资料 |
| `summaries`、`my-world [主题]` | 所延续的阅读成果：全部梗概（含引用行与发现）、私有 world |
| `blocks`、`block <块>` | 原文 |
| `search <文字> [--at 块] [--type T] [--speaker ID] [--regex] [--page N] [--limit N] [--save 证据名]` | 默认每页 20 行。`--save` 保存并显示全部命中，不分页 |
| `evidence` | 已保存的搜索证据 |
| `speakers`、`chapters`、`choices`、`graph` | 说话人、章节、选择肢、跳转 |
| `submit consistency <文件>`、`submit style <文件>` | 校验并提交 |
| `status` | 四类约束与两类风格的交付情况 |
| `finish-block <块> --ticket <编号> --note <结论>` | 完成追加原文的规则复核，编号见 status |

## 交付

- 草稿写在本目录；草稿本身不算交付，必须用 `submit` 提交，校验通过才入库。
- 未通过时按报告修正后重新提交；同一主题可以多次提交，最后一次为准。
