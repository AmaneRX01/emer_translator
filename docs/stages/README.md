# 阶段总览

数据如何保存见 [数据模型](../data-model.md)：原文为锚，译文和判断都以标记形式挂在原文位置上，每份内容只存一次。

第四阶段之后，工作台依次提供 **翻译 → 重写 → 检查与定稿**。第一批可以只选几个有代表性的块，也可以直接选全作。随后向同一翻译清单追加剧情块，继续使用已登记的通道。检查与定稿可以按块或按行分批完成，整部作品的导出进度独立累计。

这三个阶段各有一份计划，配置文件为 `config/loop/translate.json`、`config/rewrite/compose.json`、`config/purify/review.json`。可选的第八阶段改写把原作改写成同语言的新版本，计划在 `config/adapt/adapt.json`；新版本作为新剧情块，同样经翻译、重写、检查。

| 阶段 | 启动器 | 内容 |
|---|---|---|
| 第 0 步 | — | 输入准入（[INPUT.md](../../INPUT.md)） |
| [stage-1-inspection](stage-1-inspection.md) | `./inspect.py` | 原文核对 |
| [stage-2-reading](stage-2-reading.md) | `./read.py` | 阅读与理解 |
| [stage-3-rules](stage-3-rules.md) | `./rules.py` | 一致性与风格 |
| [stage-4-unification](stage-4-unification.md) | `./unify.py` | 统一共享知识，合成项目梗概 |
| [stage-5-translate](stage-5-translate.md) | `./translate.py` | 读取当前块材料并按行返回译文 |
| [stage-6-compose](stage-6-compose.md) | rewrite `./compose.py`、normalize `./normalize.py` | 文学重写、按消息 ID 规范化 |
| [stage-7-review](stage-7-review.md) | binding `./rebind.py`、cross `./crosscheck.py`、semantic `./audit-semantic.py`、structure `./audit-structure.py`、reader `./readthrough.py`、synopsis `./synopsis-diff.py` | 检查译文，用户按块或行定稿 |
| [stage-8-adapt](stage-8-adapt.md) | rewrite `./adapt.py`、normalize `./adapt-normalize.py` | 把原作改写成同语言的新版本，切回消息后作为新剧情块加入（可选，第四阶段之后） |
| [END](end.md) | — | 维护并导出当前一致的终稿 |

`python cli/emt.py stages` 列出已注册阶段、角色与命令。首批选块和后续追加使用相同的 CLI：

```powershell
python cli/emt.py harness create demo translate --id translator-a
python cli/emt.py loop add-blocks demo --block b1
python cli/emt.py loop channel demo translator-a
python cli/emt.py harness create demo compose --role rewrite --id writer
python cli/emt.py harness create demo compose --role normalize --id normalizer
python cli/emt.py rewrite init demo --plan rewrite.json
python cli/emt.py harness create demo review --role semantic --id auditor
python cli/emt.py review init demo --plan review.json
python cli/emt.py review confirm demo --block b1 --row r1
python cli/emt.py loop add-blocks demo --block b2
python cli/emt.py rewrite add-blocks demo --block b2
python cli/emt.py review add-blocks demo --block b2
```

追加块按通道的标签设置分派。各阶段的详细说明见各自文档（本页下方各节为摘要）。

目录：`harnesses/<项目>/stage-<编号>-<名称>/harness-<id>/`；prompt：`prompts/stage-<编号>-<名称>/`，多角色阶段为 `prompts/stage-<编号>-<名称>/<角色>/`。

---

## stage-1-inspection

> 已实现：启动器 `./inspect.py`，prompt 在 `prompts/stage-1-inspection/`。

- **目标**：翻译之前从结构上核对导入的原文：原文是否完整可信（1.1），从原文本身看有没有妨碍按消息 ID 写回引擎的隐患（1.2）。不跑往返验证，不修改原文。
- **harness 命令**：`brief`、`stats`、`blocks`、`block`、`speakers`、`chapters`、`choices`、`graph`、`search`，全部只读，不限视野；`blocks`、`stats`、`speakers` 不计入改写版本块，`graph` 不把它们列为孤立块。
- **提交**：没有提交命令；疑点写在 harness 目录的 `report.md`，由用户阅读。
- **退出**：用户读完报告，需要修正的地方已在作品侧处理并重新导入。不登记签认。

## stage-2-reading

> 已实现：启动器 `./read.py`，prompt 在 `prompts/stage-2-reading/`。

- **目标**：每个 harness 独立按块读完全作，每个原作块写一份梗概（改写版本块不需要）；读完后按主题整理私有 world。
- **harness 命令**：`brief`、`meta`、`plan`（分派的阅读路径）、`read`（按路径读待交原文）、`blocks`、`block`、`speakers`、`chapters`、`choices`、`graph`、`context`（自己的可见前文梗概）、`summaries`、`submit`、`status`。
- **提交**：
  - `reading`：`{block, summary, refs, findings[{kind, status, note, refs, quote?}]}`；
  - `world`：`{topic, title, entries[{status, note, refs}]}`。
- **退出**：每块都有合格的梗概，至少一篇 world。

## stage-3-rules

> 已实现：启动器 `./rules.py`，prompt 在 `prompts/stage-3-rules/`。创建时用 `--from <阅读 harness>` 指定延续哪个阅读成果，`summaries`、`my-world` 只读该 harness 的提交。

- **目标**：每个 harness 用自己的阅读成果，独立提出四类一致性约束与两类风格。四类约束是：
  - 逐字复现；
  - 概念一致；
  - 差异保护；
  - 信息揭示。
- **证据**：提出规则前必须先检索，`search … --save <名字>` 保存。证据**只保存检索条件**和命中数，提交时按当前原文重放；命中数变化即提示原文已变化，不复制原文行。单份证据最多 300 行。
- **提交**：`consistency`（四类各一个或多个主题）、`style`（translation / voice）。
- **退出**：四类约束与两类风格齐全，translation 风格有带原文 `refs` 的条目，没有未完成的待办。

## stage-4-unification

> 已实现：启动器 `./unify.py`，prompt 在 `prompts/stage-4-unification/`。

- **目标**：把各 harness 的私有产物合成项目共享知识，再合成逐块的项目梗概；用户裁定分歧；形成当前可用的共享知识。
- **统筹是一个 harness**：只用本阶段的命令，不能直接改项目文件。
  - `gather <world|consistency|style|reading>`：实时查询各阅读、规则 harness 的提交，并读取已保存的提交校验结果与阶段完成情况，判定是否纳入。不生成快照文件。
  - `put` / `drop`：写入或删除共享条目，种类为 `term`、`world`、`rule`、`guide`、`synopsis`。数据库条目每次修改新增一个修订；`guide:<文件>` 写成项目 `guides/` 下的指导正文，并在 `guides.yaml` 中写入适配。
  - `tags`：只读，列出已定义的标签，供翻译指导的 `tags` 选用。
  - `tag-plan` 预览全项目分块方案。统筹在本次 harness 对话中取得用户明确确认后，用 `tag-apply` 登记块标签并发布指导。
  - `ruling`：登记私有条目的去向，统筹只能登记 agreed / single_verified / dropped。
  - `ask`：把分歧、定文等交用户裁定；用户裁定后，统筹改好共享条目，再用 `applied` 登记已落实。
  - `echoes`：找出跨行逐字复现、但没有规则覆盖的句子。
  - `validate`、`reconcile`、`status`：校验共享条目，对账私有条目去向与规则决定，查看当前一致性。
- **用户**（管理命令与审阅界面「统一」页）：
  - `unify questions <项目>`：查看待裁决问题；
  - `unify answer <项目> <问题> --option <id> | --text <裁定> | --unresolved`：裁定；
  - `knowledge status | list | check <项目>`：查看当前知识与依赖一致性；check 用于主动完整审计。
- **记录**：知识、决定与问题追加记录；meta 与翻译指导保存在项目文件中。
- **退出**：校验与对账通过，问题都已裁定并落实，每块都有项目梗概，有指导时分块已确认并应用，当前输入一致。

## stage-5-translate

> 译者启动器 `./translate.py` 提供 `status`、`packet`、`world`、`synopsis`、`search`、`block` 和 `submit`。译者自己用 `ask` 提问、`board` 查看讨论与裁定、`reply` 回复、`ack` 对结论表态。
> 用户与统筹：`loop init|add-blocks|remove-blocks|channel|retranslate|status|check <项目>`；`tags define|set|edit-block|edit-guides|list`；翻译指导 `guide set|list|matrix|preview`（[../guides.md](../guides.md)）；
> 审核区 `board list|show|add|edit|reply|propose|decide|done`。

- **目标**：若干翻译通道（harness）各自译完块清单。问题和用户结论集中在审核区，按“用户处理审核区 → 新会话校验”反复循环，直到收敛。
- **外层通道命令**：`dispatch`、`packet`（现算到 stdout）、`brief`、`block`、`context`、`search`、`meta`、`glossary`、`world`、`rules`、`guides`、`board`、`ask`、`reply`、`ack`、`submit`、`status`。
- **视野**：原作与每个改写版本各是一条剧情线，块沿各自的线按任务顺序开放；资料只给已开放块视野内的部分。
- **提交**：逐块译文，每行写入 `text`（`track = channel:<id>`），附原文与有效输入摘要；同时写机械检查标记 `check`。
- **已定稿的块**：计划 `confirmed` 中、每行都已有裁定的块不再翻译，定稿作为语境出现。
- **收敛**：每块都有通道译完且检查通过，没有待复核的行，审核区没有未决条目，结论都已落实，各通道都已表态。

## stage-6-compose

> 两个角色分别使用 `./compose.py` 和 `./normalize.py`，两套命令均输出文本。prompt 在 `prompts/stage-6-compose/<角色>/`。
> 用户：`rewrite init|add-blocks|status|check <项目>`；文学参考与规范化指南是作用于 `compose.rewrite` / `compose.normalize` 的翻译指导。

- **目标**：用翻译通道的译文写文学化的小说稿，再规范化回一行一个消息 ID。
- **重写角色**：读各来源的中文（现算成小说格式）、遵照翻译指导（文学参考），草稿存为块文字（`draft:<项目>`）。
- **规范化角色**：对照日文，把草稿整理成一行一条，提交后写入 `text`（`track = rewrite:<项目>`）；`normalize` 标记记录它依据的重写稿，稿件或所用输入变化时任务过期。
- 小说格式与还原由工具现算，不保存缓存。
- **退出**：每个任务都规范化通过。

## stage-7-review

> 六个角色：binding `./rebind.py`、cross `./crosscheck.py`、semantic `./audit-semantic.py`、structure `./audit-structure.py`、
> reader `./readthrough.py`、synopsis `./synopsis-diff.py`；prompt 在 `prompts/stage-7-review/<角色>/`。
> 用户：`review init|add-blocks|status|check|inspect|rule|target|set|confirm|accept|speaker <项目>`；当前终稿通过 `end` 维护与导出。

- **目标**：以一个核心轨道对照若干备选，产生定文扫描与四类标记，由用户按块或按行一次裁定。
- **标记**：

  | 类 | 角色 | 输入 | 产生 |
  |---|---|---|---|
  | 定文 | binding | 带定文规则的成员行，现选与备选中文 | `binding` |
  | 一 | cross | 受审文字与每个其他译本（只看中文，前后各一行语境） | `cross` |
  | 二 | semantic | 日文、受审文字、说话人 | `semantic` |
  | 三 | structure | 日文、受审文字、规范化指南、逐行换行数 | `structure` |
  | 四 | reader + synopsis | reader 只读中文，按顺序逐块写梗概；synopsis 比对新梗概与项目梗概 | `synopsis`（挂在块上） |

  第二、三类各自独立，互相看不到对方的结论；reader 不看日文，也不看其他标记。
- **用户裁定**：双绿（第二、三类都是 green）且没有红黄的行可以批量接受；其余行选一个译本、直接改写或确认现选文字。裁定写入 `decision`，每行只有一条当前裁定，并成为该句的 `final` 结果。“按人物”视图把同一人物的台词连续排列，并显示同一批标记，也可以直接裁定。
- **退出**：计划内每个可译行都有有效裁定，没有未解决的定文问题。


## stage-8-adapt

> 两个角色——`--role rewrite`（`./adapt.py`）、`--role normalize`（`./adapt-normalize.py`）；prompt 在 `prompts/stage-8-adapt/<角色>/`。
> 用户：`adapt init|add-blocks|status|check|prune <项目>`；版本要改成什么样写在作用于 `adapt` 的翻译指导里。

- **目标**：把原作原文改写成同语言的新版本，切回消息后作为新剧情块（带 `edition`、`derived_from`）加入项目。
- **改写角色**：读原作原文（现算成小说格式），稿件存为块文字（`adapt:<版本>`，原文语言）。
- **整理角色**：把稿件切成一块或多块消息，可选标出对应的原作消息；提交后写成原文增量，块之间按原作的块关系相连。
- **沿用**：新块沿用原作块的标签与按范围限定的知识；只为第四阶段统筹列一项梗概待办，不产生阅读、规则待办。
- **退出**：每个任务都整理通过，没有孤立的新块（`adapt prune` 排除）；新块用各阶段的 `add-blocks` 加入翻译与检查，按版本导出。
## END

> `end show|check|set|export <项目>`。逐句维护当前终稿，`end export --out <文件>` 导出一致的 `[{id, target}]`；`show`、`check`、`export` 缺省只含原作，`--edition <版本>` 选一个改写版本。

- **界面**：「终稿」页按块浏览当前终稿及其一致性，可以修改任意一行，保存立即生效。
- **导出**：要求所需行都有一致的终稿；导出不改变句子状态。详见 [end.md](end.md)。
