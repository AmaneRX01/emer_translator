# 第二阶段：阅读与理解（stage-2-reading）

第二阶段让每个 harness 独立把全作按块读完，分两步产出：

1. **逐块梗概**：每个原作剧情块一份短梗概，供自己以后回顾，也是下游阶段的线索。
2. **私有 world**：读完后，基于基础资料和自己的全部梗概，按主题整理人物、设定、时间层、伏笔与疑问。

梗概和 world 是 harness 自己的理解，**不是原文证据**，也不是共享知识。各 harness 的理解互相独立，到第四阶段才由统筹汇总并由用户裁定。

## 前提

- 第一阶段发现的原文问题，已在作品侧处理并重新导入。
- 用户已在项目 `meta/` 下放好基础资料（Markdown 背景材料）。harness 以它为起点，不替用户改它。

## 使用

```powershell
python cli/emt.py harness create <项目> reading [--id <id>]
```

- 目录：`harnesses/<项目>/stage-2-reading/harness-<id>/`；`--id` 缺省为项目内下一个序号。
- 一个 harness 内的各条路径共用目录和 `reading` 提交。主 Agent 可以为不同路径创建有独立上下文的子 Agent。已有多个独立阅读 harness 时，各自仍有自己的梗概和 world。

harness 命令：

| 命令 | 用途 |
|---|---|
| `meta`、`brief [块]` | 用户的基础资料；适用于本阶段的翻译指导 |
| `plan [--all]` | 查看路径、下一待交块和等待的可见前文，长列表用 `--all` 展开 |
| `read [块] [--path 路径ID]` | 阅读路径中下一块待交梗概的原文，已交的块直接回传梗概 |
| `blocks`、`block <块>` | 原作块列表（不含第八阶段改写出的版本块）；读一个块的全部原文 |
| `speakers`、`chapters`、`choices`、`graph` | 说话人（只计原作块的消息）、章节卡、选择肢、跳转图 |
| `context <块> [--path 路径ID] [--since 已读块 \| --all]` | 默认取沿剧情视野图最近的 3 块已交梗概，按阅读顺序输出 |
| `summaries [--page N] [--limit N]` | 首页汇总自己的全部梗概。阅读发现按剧情顺序每页 20 条，列出类型、判断、引用与可选引文。可用 `--all` 展开。缺块时列出缺项并以退出码 1 拒绝 |
| `submit <种类> <文件> [--path 路径ID]` | 校验并提交本目录内的 JSON 文件；路径子会话只提交 `reading` |
| `status [--all]` | 梗概覆盖、批次待办与 world 篇目。长列表用 `--all` 展开 |

任务说明见 [prompts/stage-2-reading/task.md](../../prompts/stage-2-reading/task.md)，人类可以直接修改。

## 提交与校验

提交只能读本 harness 目录内的文件；校验不通过时整份不入库，按报告逐条修正后重交。同一键重复提交生成新版本。

**`reading`**（键为块 id，每块一份）

```json
{"block": "<块 id>", "summary": "……", "refs": ["<消息 id>"],
 "findings": [{"kind": "question", "status": "unknown", "note": "……", "refs": ["<消息 id>"], "quote": "原文片段"}]}
```

- `block` 必须是已有的剧情块。
- `summary` 非空，不超过 300 个非空白字符（含标点），不设下限。
- `refs` 非空，至少一条属于本块，其余必须在本块**视野**内（已读过的块）；引用不存在或越出视野都会被拒。
- `findings` 可以为空数组。每条必填 `kind`（`question`、`term`、`voice`、`foreshadowing`、`reveal`、`other`）、`status`（`observed`、`inferred`、`unknown`）、`note`、`refs`（同样受视野限制）；`quote` 可选，必须是所引某一行原文的片段。

**`world`**（键为主题 `topic`，由 harness 自己拆分）

```json
{"topic": "people", "title": "人物与关系",
 "entries": [{"status": "inferred", "note": "当前理解与不确定处", "refs": ["<消息 id>"]}]}
```

- `topic` 不能为空，不能含空白或 `/ \ : #`。
- `entries` 非空；每条 `status`（同上三值）、`note`、`refs` 必填，`refs` 非空，可引用全作任何一行（不受视野限制）。

## 阅读要点

- **按 `visible` 分派**。主 Agent 用 `plan` 领取就绪路径，共同前文只分派一次。子 Agent 带同一个 `--path` 读原文和交梗概，可以用 `context` 沿用已交的可见前文。梗概只写读到本块为止已经知道的事。
- **梗概写什么**：发生了什么、谁参与、关键变化。它是短回顾，不求替代原文细节；不逐句推测文学类型或心理。
- **按需回顾前情**。同一会话直接连续 `read`。新会话、切换分支或恢复时加 `--all` 取得全部可见梗概。跳过已交块后用 `--since 已读块` 排除该块及其可见前文，保留汇合时新看见的其他分支。已读块必须是本块可见且已交梗概的前文。工具不保存共享阅读游标。
- **findings 记线索，不下结论**：疑问、术语、说话方式、伏笔、揭示，各以 `observed / inferred / unknown` 标明把握程度。不确定就写 `unknown`。
- **world 先梗概、后成篇**。全部梗概提交、`summaries` 通过后再写 world，主题自定（人物与关系、设定、时间层、伏笔与呼应、未解疑问等）。需要核实时，从 `summaries` 找到相关块 ID，再用 `block <块>` 回查原文。
- **区分三种状态**：观察到的事实、推断、未知，分别标注；不同路线的经历分别说明；不把人物的自述当成事实，不把译者已知的后文写成前面角色已经知道的。
- **别借别人的答案**：不读其他 harness 的目录或成果。
- 中断后可在自己目录里记录进度（如 `progress.md`）再继续；这类草稿不入库。

## 与前后阶段的衔接

- 上游：第一阶段的核对报告；用户的基础资料。
- 下游：第三阶段用 `harness create <项目> rules --from <本 harness>` 延续本阶段成果，`summaries`、`my-world` 只读该 harness 的提交；第四阶段统筹按需汇总各阅读 harness 的梗概与 world。
- 校验只证明格式、引用与长度合规，**不证明理解准确**。梗概是否准确、world 是否有用，由用户或独立审阅者判断。

## 退出

`status` 显示任务范围内的梗概覆盖数、缺块、world 主题和逐项待办。梗概覆盖只计原作块；第八阶段改写出的新块（带 `edition` 与 `derived_from`）由原作块派生，不需要阅读梗概，提交 `reading` 会被拒绝；其项目梗概由第四阶段统筹据新原文自写。全作阅读者会收到以后追加的块；使用 `--block` 创建的阅读者按指定范围工作。追加到已有块的消息只重开该块。统筹退回的梗概或 world 主题附有原因，须按原键补交。范围内梗概齐全、至少有一篇 world 且待办清空时，阶段完成。
