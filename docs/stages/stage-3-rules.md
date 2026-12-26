# 第三阶段：一致性与风格（stage-3-rules）

第三阶段让每个 harness 延续一个阅读 harness 的成果，独立提出三类东西：

1. **一致性约束 consistency**：翻译应保持的关系与信息边界，分四类。
2. **翻译风格**（style，`kind: translation`）：整体语体、句式节奏、标点、停顿、重复等。
3. **说话风格**（style，`kind: voice`）：各说话对象的自称、称谓、语气、用词。

分工要分清：world 回答“故事是什么”，consistency 规定“翻译要保持什么关系、不能提前说什么”，style 约定“怎么表达”。三者分开维护。本阶段不试译，规则里的暂定中文不是译文。

## 前提

- 要延续的阅读 harness 已完成第二阶段（梗概齐全、有 world）。
- 用户的基础资料已就绪；与之冲突时，记为未决并说明出处，不擅自覆盖。

## 使用

```powershell
python cli/emt.py harness create <项目> rules --from <阅读 harness id> [--id <id>]
```

- `--from` 必填，且必须是 reading 阶段的 harness；缺省 `--id` 时取项目内下一个序号（惯例是 `<阅读 id>-rules`，便于对应）。
- 目录：`harnesses/<项目>/stage-3-rules/harness-<id>/`；启动器：`./rules.py`。
- `summaries`、`my-world` 只读所延续的那个阅读 harness 的提交，读不到别人的。

harness 命令：

| 命令 | 用途 |
|---|---|
| `meta`、`brief [块]` | 基础资料；适用于本阶段的翻译指导 |
| `blocks`、`block`、`speakers`、`chapters`、`choices`、`graph` | 读原文及结构；`blocks` 只列原作块，`speakers` 的使用次数只计原作块的消息，不含第八阶段改写出的版本块 |
| `search <文字> [--at 块] [--type 类型] [--speaker 说话人ID] [--regex] [--page N] [--limit N] [--save 证据名]` | 默认每页 20 行。按筛选后的命中分页。`--save` 保存完整查询并显示所有命中，忽略条数参数，不能指定第 2 页及以后 |
| `evidence` | 列出本 harness 已保存的搜索证据 |
| `summaries`、`my-world [主题]` | 所延续的阅读成果（只提供线索） |
| `submit consistency\|style <文件>` | 校验并提交 |
| `finish-block <块> --ticket <编号> --note <结论>` | 登记追加块的规则复核结论，完成 `status` 中对应的 `check-block` 待办；`--note` 不能为空，来源阅读 harness 须已提交该块梗概（块在其范围外时除外），待办编号已变化时拒绝 |
| `status` | 四类约束、两类风格的交付情况与缺项 |

任务说明见 [prompts/stage-3-rules/task.md](../../prompts/stage-3-rules/task.md)，通用规则见 [prompts/shared/rules.md](../../prompts/shared/rules.md)。

## 先检索，再提规则

不能凭印象、梗概或 world 直接提规则。流程是：先检索关键词、别名和变体，再逐处读命中块的上下文，核对关系与反例，然后才提出规则。

```powershell
python ./rules.py search "<词>" --save <证据名>
python ./rules.py block <命中块>
```

- **证据只存查询条件**：保存的是 `{text, at, type, speaker, regex, total}`，不复制原文行。提交时按当前原文重放；命中数与保存时不同，说明原文已变，须重新检索核对。
- **证据要小而准**：单份最多 300 行；零命中不能保存；会匹配空串的正则（如 `.*`）被拒。命中太多就换更具体的词，或用 `--type`、`--speaker`、`--at` 缩小后分别保存。证据是逐处读过的原文，不是全作导出。
- **每条规则带 `evidence`**：`{"searches": [证据名…], "review": "…"}`。规则的 `refs`（以及 `members` 里的行）必须全部被所引证据覆盖；`review` 要写实际怎样确认关系、有无反例、适用范围，不能只写“已检查”。
- `proposed`、`unresolved` 的规则同样要先检索、带证据。

## 提交与校验

**`consistency`**：一个文件一种类型，按主题拆分，键为 `topic`。

```json
{"topic": "<主题>", "title": "……", "type": "exact_repetition",
 "rules": [{"id": "r-1", "status": "proposed", "scope": "适用范围与例外", "note": "要保留的关系及依据",
            "refs": ["<消息 id>"], "members": [{"id": "<消息 id>", "quote": "原文片段"}, {"id": "<消息 id>", "quote": "原文片段"}],
            "evidence": {"searches": ["<证据名>"], "review": "……"}}]}
```

通用字段：`id`、`status`、`scope`、`note`、`refs`（非空）、`evidence` 必填。

- `id`：字母、数字、`.`、`_`、`-`；在**本 harness 的 consistency 与 style 中共同唯一**，修改内容时不改 id。
- `status`：`proposed`、`confirmed`、`unresolved`。`confirmed` 只表示本 harness 已核实，不表示他人认可。

四类的附加字段：

| `type` | 管什么 | 附加字段与校验 |
|---|---|---|
| `exact_repetition` 逐字复现 | 暗号、原句回收、规定的回声 | `members: [{id, quote}]` 至少 2 项，且来自至少 2 个不同原文行（同一行内的片段不构成复现）；`quote` 须是该行原文片段；可选 `target: {status: provisional\|binding, text}`，只有 `confirmed` 的规则才能 `binding` |
| `concept_consistency` 概念一致 | 道具、身份、术语等概念 | `concept`（含义）、`variants`（允许的表达，字符串数组，未定可为空并在 `note` 说明）；多义词用 `scope` 区分语境 |
| `difference_protection` 差异保护 | 必须保留的称名、异形、分支差异 | `members` 同上，且 `quote` 至少 2 种不同写法（同一写法出现在多行不是差异）；`note` 说明差异的叙事作用 |
| `information_reveal` 信息揭示 | 不得提前补出的身份、动机、结论 | `reveal: {routes, characters, after, condition}`：前两项为描述数组（无限制可为空）；`after` 为已有块 id 或 `null`；`condition` 必须写明揭示条件及未知情况 |

某一类核实后确实没有，交空 `rules`，写具体的 `empty_reason`，并在文件顶层附 `evidence`，说明实际搜索范围。不得为凑齐四类而杜撰；仍待查的写成 `unresolved`。

**`style`**：键为 `topic`，`{topic, title, kind, subject, entries}`，`kind` 为 `translation` 或 `voice`，`subject` 说明对象（整作、语域、某说话对象）。

- 每条 entry：`{id, status, scope, note, refs, evidence?, basis?}`，`id` 规则同上并共用 id 空间。
- `translation`：`entries` 必须非空。只来自基础资料的约定可 `refs: []`，但必须带 `basis: [{doc, quote}]`（资料文档名与其中原句，只记录不比对）；其余有原文依据的条目与 consistency 一样要有 `refs` 和 `evidence`。
- `voice`：每条 `refs` 必须引原文并带 `evidence`，写明面对不同对象、场景、叙事层的变化；不凭名牌或语气推断确定身份。确无可整理的内容时，可交空 `entries`，须有 `empty_reason` 与顶层 `evidence`。

## 质量要求

- **先确认关系，后绑定措辞**：原文同串本身不证明必须同译；中文可以暂定，`binding` 要等关系 `confirmed`、措辞定稿后才有意义。
- **约束是译文边界，不改写故事事实**：信息揭示不把译者已知的真相当作角色或读者此时已知。互斥路线分别说明。
- **覆盖靠自查**：主要说话对象、特殊语域有没有漏，由 harness 自己核对；不适用或证据不足的写理由或记 `unresolved`，不要给所有人物同一种口吻。
- **与基础资料的关系**：以基础资料为底，冲突记为未决，不擅自覆盖；私有风格不写回基础资料。
- **交付前自查**：规则之间有无冲突、范围是否清楚、与基础资料是否冲突、未决项有哪些，写进交付报告。
- 校验只证明结构、引用、类别齐全和证据可重放，**不证明语义判断正确**。

## 与前后阶段的衔接

- 上游：第二阶段的梗概与 world（仅作线索，需回原文核实）。
- 下游：第四阶段统筹用 `gather consistency|style` 实时查询各规则 harness 的提交，使用已保存的准入结果与阶段完成情况，再合成共享的 `rule` 条目与翻译指导（`guide:<文件>`），分歧交用户裁定；共享规则按当前内容及可见性提供给后续阶段。本阶段不合并各 harness 的提议。

## 退出

追加原文后，原规则 harness 的 `status` 会列出范围内各受影响块的 `check-block` 待办。看过来源阅读者的新梗概、核对原文并按需修订规则后，用 `finish-block <块> --ticket <待办编号> --note <处理结论>` 登记。现有规则已经覆盖时写明理由即可。统筹单独退回的规则或风格主题由同一 harness 按原键补交。两类待办都计入完成条件。

`status` 显示交付齐全：

- 四类 consistency 各至少有一份合法提交（空 `rules` 加 `empty_reason` 和证据也算）；
- translation 与 voice 两类 style 各至少有一份；
- translation 至少有一条带原文 `refs` 的条目（只复述基础资料不算建立了风格）；
- 没有未完成的待办（追加块的 `check-block`、统筹退回的主题）。

证据在提交时按当前原文重放；`status` 只读取已保存的提交，不重新重放证据。
