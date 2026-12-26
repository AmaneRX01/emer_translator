# 第七阶段：检查与定稿（stage-7-review）

第七阶段对计划内的块，以**一个核心轨道**对照**若干备选轨道**，由各检查角色给出线索，再由用户逐行定稿。用户可以挑选若干块，或只确认块中的若干消息；每次确认都写入这些行的当前终稿，后续批次沿用已经生效的裁定。计划可以用 `review add-blocks` 追加块。

检查角色只提供线索，不选译本、不改译文、不代替用户裁决：

| 线索 | 角色 | 看什么 |
|---|---|---|
| 定文落实 | binding | 每条带定文的规则，现选文字与备选在其成员行里是否写了定文 |
| 第一类 `cross` | cross | 现选文字与每个备选逐行比对，只看中文 |
| 第二类 `semantic` | semantic | 对照原文：意思有没有错、漏、添 |
| 第三类 `structure` | structure | 对照原文：行数、引号、版式、标记有没有走样 |
| 第四类 `synopsis` | reader + synopsis | 只读中文的读者逐块写梗概，再与项目梗概比对 |

裁定与定稿只由用户做。标记颜色只是参考：全绿不会自动定稿，红色也不会自动替换。

## 前提

- 第六阶段的重写与规范化已通过（`rewrite check`），或备选来源中的通道译文已完成。
- 当前规则、词表、梗概和定文已整理，相关依赖一致。
- 确定核心与备选的**轨道**：`rewrite:<项目>`（第六阶段规范化结果）或 `channel:<通道>`（第五阶段译文）。哪个当核心由用户定。

## 使用

用户：

```powershell
python cli/emt.py review init <项目> --plan <计划.json>
python cli/emt.py review add-blocks <项目> --block <块> [--block <块>]…
python cli/emt.py harness create <项目> review --role binding|cross|semantic|structure|reader|synopsis [--id <id>]
python cli/emt.py review status <项目>
python cli/emt.py review check <项目> [--block <块>]… [--row <行>]…
```

计划保存在 `config/purify/review.json`，字段：`blocks`（块数组，或 `"all"`）、`core`（核心轨道，如 `rewrite:<项目>`）、`alternatives`（备选轨道，至少一个）、`block_alternatives`（可选，块到备选轨道数组，替换该块的 `alternatives`）、`overrides`（可选，块到核心轨道的替换）、`checks.residual`（可选，用户改写时的残留正则）。`review init` 核对类型：`core` 是轨道名，`alternatives` 是非空轨道名数组，`block_alternatives` 的每个块须在计划内、值为非空轨道名数组，`overrides` 的每个块须在计划内、值为轨道名；不符即拒绝登记。`add-blocks` 沿用轨道、定文配置和已有裁定。计划中已不在当前原文里的块（被排除的块）不再参与检查、定稿和验收。

**受审文字（现选文字）**：某行依次取用户当前裁定、逐句接口直接提交的译文、块的 `overrides` 轨道、`core` 轨道的文字。用户定稿后现选就变了；标记记录它审的是哪一份文字，内容变化后不再计入当前标记。

## 角色与输入隔离

每个角色用 `harness create <项目> review --role <角色>` 建立，各有启动器和自己的 prompt（`prompts/stage-7-review/<角色>/`）。各角色命令只输出文本（不提供 `--json`），packet 末尾写明交稿格式和交稿命令；提交文件都须在本目录内。

| 角色 | 启动器 | 命令 | 输入 | 产出 |
|---|---|---|---|---|
| binding | `./rebind.py` | `brief`、`packet [--block <块> [--row <行>]…]`、`submit <文件> [同一范围]` | 带定文规则及其全部成员的中文 | `binding`（clear / suspect / conflict） |
| cross | `./crosscheck.py` | `brief`、`packet <块> [--row <行>]…`、`submit <文件> [--row <行>]…` | 现选文字与每个备选，只看中文，前后各一行语境 | 第一类 `cross` |
| semantic | `./audit-semantic.py` | `brief`、`status`、`packet <块> [--part N] [--row <行>]…`、`submit <文件>` | 原文、受审文字、说话人 | 第二类 `semantic` |
| structure | `./audit-structure.py` | 同 semantic | 原文、受审文字、规范化指南、逐行换行数 | 第三类 `structure` |
| reader | `./readthrough.py` | `plan`、`context <块>`、`brief`、`read [块]`、`submit <块> <文件>`、`handoff` | **只有中文**：当前块正文、按视野取可见前文梗概 | 每块一份共享梗概（≤300 字） |
| synopsis | `./synopsis-diff.py` | `brief`、`status`、`packet [块]`、`submit <文件>` | 项目梗概与 reader 的梗概 | 第四类 `synopsis`（挂在块上） |

`packet` 支持按块或按行取包，提交时沿用相同范围；未选行的已有标记保留。semantic、structure 的 `packet` 每页 80 行，`status` 显示各块已审与未审的行数。reader 的梗概仍按块提交。

隔离规则：

- **semantic 与 structure 互相看不到对方的结论**。分开是为了让两种问题各自被认真对待，不被一个笼统的“差不多”盖过。
- **reader 只读中文**，看不到原文、标记或其它审校结论。用 `python cli/emt.py review readers <项目>` 预览路径，追加 `--create` 会创建或沿用一个共用的通读目录。已登记多个完整通读目录时，用 `--reader <ID>` 选定共用目录。
- 主 Agent 用 `readthrough.py plan` 查看已就绪的路径，长列表可加 `--all` 展开。可以给不同路径分派具有独立上下文的子 Agent。分支、共同前文和多支汇合由 `visible` 计算。每个块只分派一次，各子 Agent 共用同一目录和梗概记录。
- 子 Agent 用相同的 `--path` 读正文和提交。只有可见前文交齐后，任务才开放。连续阅读直接 `read`。用 `context <块> --path <路径ID>` 回顾沿视野图最近的 3 块已交梗概。跳过已交块后加 `--since 已读块`，排除该块及其视野，保留新可见分支。接手路径或恢复会话时加 `--all` 取全部可见梗概。未确认的视野和缺失的审阅范围会在 `plan` 中列出。
- **synopsis 只比较梗概**，不读正文。它把 reader 的梗概与项目梗概的事实差异逐条列出。
- 路径子 Agent 交齐本路径后只向主 Agent 汇报；提交回复和 `plan` 不带交接信息。全部梗概交齐后，主 Agent 在 Reader 目录运行 `python ./readthrough.py handoff`，调度端按返回的比对目录和开工命令启动 synopsis 会话。比对角色用 `python ./synopsis-diff.py packet` 领取下一块，两份梗概都齐的块即可开工。按包末尾的交稿文件（`synopsis/<序号>.json`，领取时的输入记在服务端回执里）交稿后再取包；输入更新的块重新进入待比对清单。
- **cross 只看中文**：不同译本之间的差异本身就是信息。

**binding 角色**

- `packet` 列出每条定文规则在范围内的成员行：按规则分节，写出 `定文`，每个成员下列 `现选`（现选文字）与 `备选 <轨道>`（各备选）。`binding_policy` 为 `ignore` 的块不下发。
- 逐个成员给 `clear`（未发现破坏）、`suspect`（有疑点）、`conflict`（确信破坏），并写非空依据，不能因为没发现问题就省略。规则互相冲突或资料不足时如实说明。
- 提交文件：`{"rows": [{"rule", "id", "status", "reason"}]}`，必须恰好覆盖 packet 范围内的全部成员。
- 通过后写入 `binding` 标记，`refs` 记录规则、所依据的现选文字与各备选文字。

**cross 角色**

- `packet <块>` 按行 ID 分组，依次列 `现选` 与各 `备选 <轨道>`，每个备选仍各交一条。连续行共享相邻的现选文字，抽查时补列前后各一行的 `仅语境` 文字，重叠的行只列一次，省略号隔开不连续片段。
- 逐对核对重大语义差异：事实、行动主客体、肯否、数量、时间、因果、人物关系。表达与文风不同不算差异。
- 每对交一条：`green`（未发现重大偏差）、`yellow`（可疑）、`red`（确信有重大偏差），附非空理由。红色只表示两句差异大，不证明哪句符合原文。不得默认填绿、漏行，或用整体印象代替逐条比对。
- 提交文件：`{"block", "rows": [{"id", "alternative", "color", "reason"}]}`，覆盖所选范围的全部配对。

**审计与梗概**

语义和结构审计在混合原文内看到分段声口，续接消息标出所接的消息 ID。行数仍按未标注的原文计算。通读角色只看译文，不向其透露分段信息。

通读主 Agent 在自己的目录将用语和阅读疑点按路径、块整理到 `report.md`。文件存在时 `handoff` 提醒用户查阅。工作台「检查与定稿」页展开「通读报告」才读取启用中的通读角色报告，修改后可手动刷新。报告可能包含全作剧透，不进入梗概比对包。

- semantic、structure 提交 `{"block", "rows": [{"id", "color", "reason"}]}`：每个受审行最多一条，`reason` 不得为空；返回本块尚未审计的行数。“绿”是被明确判断过的结论，而不是没人看过。
- reader 提交梗概文本，超过 300 个非空白字符会被拒绝，要求压缩而不是截断。
- synopsis 提交 `{"block", "color", "reason", "diffs"?}`。

颜色含义：

| 颜色 | 含义 |
|---|---|
| green | 没有发现问题 |
| yellow | 有疑点，需要用户看一眼 |
| red | 确信有问题 |

## 用户裁定

| 命令 | 作用 |
|---|---|
| `review status <项目>` | 每块行数、已定稿数、cross 的绿黄红计数、`binding_pending` |
| `review add-blocks / remove-blocks <项目> --block <块>…` | 向定稿计划追加或移除块（保留审核标记与已有定稿） |
| `review inspect <项目> --block <块>… [--row <行>]…` | 检查所选范围能否定稿，不写入 |
| `review check <项目> [--block …] [--row …]` | 所选范围（缺省全部）都已定稿，否则退出 1 |
| `review rule <项目> <规则> --reason …` | 接受某条定文规则成员行的现状，该规则不再阻塞 |
| `review target <项目> <规则> --text … [--note …]` | 修改共享规则的定文与可选说明（追加知识修改） |
| `review set <项目> <行> --use <轨道>` / `--text … [--note …]` | 一行采用某轨道已有的文字，或用户改写 |
| `review confirm <项目> --block <块>… [--row <行>]… [--allow-stale]` | 未单独定稿的行采用现选文字；`--allow-stale` 允许人工复核后确认依据已变的现选译文 |
| `review accept <项目> [--block <块>]…` | 批量接受双绿行（缺省全部块） |
| `review speaker <项目> <说话人>` | 按人物视图 |

工作台的「检查与定稿」页提供同样的操作：侧栏按块选择，进入一个块后可勾选若干行、按「待裁定」筛选并跳转，同一行的各类标记集中显示。按人物筛选全作可使用「检索」页或管理命令 `review speaker`。

裁定规则：

- **先处理定文**：`review status` 看 `binding_pending`。规则尚未扫描、扫描依据已变化、扫描为 `suspect`/`conflict`、或现选文字不含定文时，该成员行的定文未就绪：
  - 定文本身要改：`review target`，追加共享规则修改，相关 binding 需要重新扫描；
  - 定文不改但接受这些行的现状：`review rule`，登记裁决。裁决记录成员的定文与原文；它们变化后需要重新裁决。
- **`confirm`**：所选范围整批检查（缺少现选文字、译文依据变化、定文未就绪），全部通过才写入；已有裁定的行保留。
- **双绿默认接受**：第二、三类都为 green、没有 yellow/red 的第一、二、三类标记、定文就绪且译文依据一致的行，`review accept` 直接采用受审文字。只有对应当前受审文字的标记才算数。命令回报 `accepted` 与 `left_for_user`。
- **其余行由用户裁定**：`set --use` 要求该轨道有这一行的文字；`set --text` 新增一条 `user` 轨道文字，经过与翻译相同的检查（覆盖、残留、定文；块的 `binding_policy` 为 `ignore` 时不查定文），不通过则拒绝。
- 裁定写入 `decision`，每行只有一条当前裁定，并记下裁定时看到的标记；同时成为该句的 `final` 阶段结果，即当前终稿。
- **按人物视图**：把同一说话人在计划范围内的台词连续排列，附受审文字、是否已裁定和当前标记。用来检查同一人物的口吻前后是否一致，视图里的行同样可以用 `set` 裁定；不必再对每个人物单独重跑审计。

## 用户操作顺序

1. 选核心与备选，写计划，`review init` 登记；创建需要的角色 harness。
2. **先 binding**：binding 角色提交扫描，用户用 `rule` 或 `target` 处理未就绪的定文。
3. cross、semantic、structure 逐块提交；reader 按程序分派的路径写梗概，synopsis 逐块比对。
4. 用户按块或按人物浏览：`accept` 批量接受双绿行，其余用 `set` 或 `confirm` 裁定。
5. `review check` 验收，再用 [END](end.md) 检查和导出当前终稿（缺省为原作，改写版本加 `--edition <版本>`；`end check` 在有句子缺少一致的终稿时退出 1）：

```powershell
python cli/emt.py review check <项目>
python cli/emt.py end check <项目>
python cli/emt.py end export <项目> --out output/current.json
```

## 校验规则

- binding 提交：字段恰好为 `{rule, id, status, reason}`；成员必须在本次范围内；status 只能是 `clear`/`suspect`/`conflict`；`reason` 不得为空；缺少或重复都拒绝。
- cross 提交：块必须在范围内；字段恰好为 `{id, alternative, color, reason}`；配对必须实际存在（现选与备选都有该行文字）；color 只能是 `green`/`yellow`/`red`；`reason` 不得为空；缺少或重复都拒绝。
- semantic、structure 提交：字段恰好为 `{id, color, reason}`，行必须是本块受审的行，不得重复。
- `review rule` 与 `review target` 只接受当前知识中 adopted 且带 binding 定文的规则；`target` 还会重新校验共享规则，通过后追加记录。
- 提交被拒时不写任何标记，按 `problems` 修订重交。

## 退出

`review check` 通过：计划内每个可译行都有有效裁定，且尚未裁定的行没有未解决的定文问题。当前终稿此后通过 [END](end.md) 增量维护和导出。第五阶段计划的 `confirmed` 可以引用已全部定稿的块。

## 常见陷阱

- 把 cross 的红色当成“这句错了”：它只表示两家中文有重大差异，哪边对要用户对照原文判断。
- 把“双绿”当作质量保证：它只表示两个独立审计没有发现问题；人物口吻、前后呼应仍可用按人物视图抽查。
- 先定稿后补 binding：`confirm` 会被未就绪的定文挡住，`accept` 会跳过这些行，应先扫描和裁决。
- 用 `rule` 裁决代替修改定文：`rule` 只是接受现状，共享规则不变；真要改定文用 `target`。
- 改了定文或文字后沿用旧标记：标记审的是旧内容，不再参与 `accept`，需要重新扫描或审计。
- 核心与备选来源缺行：缺行不会产生配对，也不是绿色；先补足来源。
- 让 reader 看到原文或标记，或让 cross 看原文、改稿：违背本阶段“各看各的、只给线索”的分工。
- 想在定稿之后再改动：用 `end set`，不要重跑本阶段。
