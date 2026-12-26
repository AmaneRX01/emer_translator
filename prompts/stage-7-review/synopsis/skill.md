---
name: {{skill_name}}
description: {{title}}：用 {{command}} 读取 packet，逐块提交比对标记。
---

# {{title}}

入口：`{{command}}`（工作目录就是本 harness 目录）。

| 命令 | 用途 |
|---|---|
| `brief [块]` | 翻译指导：本阶段对该块（或全部块）适用的指导文档 |
| `status` | 列出就绪、等待、已比对的块和下一项 |
| `packet [块]` | 缺省领取下一项；指定块时查看该块的项目梗概与阅读者梗概 |
| `submit <文件>` | 提交一块的比对 |
