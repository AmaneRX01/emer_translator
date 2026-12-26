# 第四阶段：统一与共识（stage-4-unification）

前两个阶段里，各阅读 harness 与规则 harness 互不看答案，各写各的私有产物。第四阶段由一个**统筹 harness** 把它们合成项目共享知识，分两件事：

1. **统一共识**：把纳入的各家 world、consistency、style 合成共享的译名、世界观、规则和翻译指导；各家冲突、定文等交用户裁定。
2. **梗概协调**：把各家逐块梗概合成项目梗概，沿用统一后的译名，并以回查原文后的事实为准。

共享知识以增量维护，翻译阶段读取当前实际适用的内容，并记录所用输入摘要。

## 前提

- 阶段 2（reading）、阶段 3（rules）已有若干 harness 提交了成果。不要求所有 harness 都完成：本阶段会逐个判定是否**纳入**，未纳入的只供参考。
- 统筹只用本阶段的命令，不能直接改项目文件，也不翻译、不代写任何 harness 的交付。

## 角色分工

| 谁 | 做什么 |
|---|---|
| 统筹 harness | 汇集、核对原文、写共享条目、登记私有条目去向、提出问题、在用户裁定后落实 |
| 用户 | 裁定统筹提出的问题；准备 `meta` 背景资料，编辑指导正文；维护当前共享知识 |

统筹不能替用户裁定。单家来源的结论必须回查原文后才能采纳；不能只因多数一致就跳过已知争议点的核对。统筹自己的偏向是主要风险。

## 追加和返工

通过 `source append <项目> <增量文件>` 只追加原文（文件格式同 `source apply`，每项均为 `add`）。原阅读 harness 的 `status` 会列出新块或有新增消息的块。规则 harness 的 `status` 列出相应的 `check-block`，检查并按需提交规则后，用 `finish-block <块> --ticket <待办编号> --note <结论>` 完成。统筹的 `status` 列出要补交的项目梗概。显式用 `--block` 指定范围的 harness 只负责范围内的块。

统筹可用 `reopen <gather列出的提交ID> --reason <原因>` 退回一份梗概、私有 world、规则或风格主题。用 `reopen-shared <键> --reason <原因>` 退回第 4 阶段的共享条目或统筹记录。退回按提交或主题定位，旧成果退出当前可用列表，历史保留，由负责方补交同一键。退回的翻译指导 `guide:<文件>` 在重新写入（统筹 `put` 或用户 `guide set`）或删除之前不下发给任何 harness，见 [guides.md](../guides.md)。此前已经完整交付的 harness 的其余成果继续可用。

## 使用

```powershell
python cli/emt.py harness create <项目> unification [--id <id>]
```

启动器 `./unify.py`。基础资料命令：`brief`、`meta`、`blocks`、`block`、`search`、`speakers`、`chapters`、`choices`、`graph`。本阶段的命令：

| 命令 | 用途 |
|---|---|
| `gather <world\|consistency\|style\|reading> [--harness h] [--key 来源键] [--block 块]` | 查询私有提交及纳入判定。来源键旁的 `#编号` 用于退回对应的提交，风格条目标明适用对象 |
| `shared [种类] [--key 共享键] [--block 块]` | 无参数列索引，指定种类或键取正文。例如 `shared guide` 或 `shared --key rule:pw-1` |
| `tags` | 只读，列出已定义的标签，供 `guide:` 的 `tags` 选用 |
| `binding-plan [文件]` | 生成定文模板，或预览审议结果和覆盖范围 |
| `binding-apply 文件 --confirmed 编号` | 应用用户确认的定文方案 |
| `tag-plan [文件]` | 读取当前完整方案，或校验并预览指定方案在每个块、每个阶段的指导 |
| `tag-apply <文件> --confirmed <预览编号>` | 用户在本 harness 对话明确同意该预览后，登记标签并发布指导 |
| `put <文件>` | 写入共享条目，文件为 `{"key": "<种类>:<名称>", "data": {...}}`，校验不过则拒绝 |
| `drop <键>` | 删除共享条目，或统筹自己登记的 ruling / question；用户的裁定不能删 |
| `reopen <记录ID> --reason <原因>` | 退回阅读或规则 harness 的提交记录，令其重交 |
| `reopen-shared <键> --reason <原因>` | 退回共享条目、指导或统筹记录，记入待办（不能退回用户裁定或已裁定的问题） |
| `ruling <文件>` | 登记私有条目的去向 |
| `ask <文件>` | 提出待用户裁定的问题 |
| `questions [问题ID] [--block 块] [--state 状态]` | 按 `pending`（待裁定）、`ruled`（待落实）、`applied`（已落实）筛选。指定问题 ID 查看选项和全部裁定 |
| `applied <问题>` | 登记某问题的用户裁定已落实到共享条目 |
| `echoes [--min-chars N] [--max-rows N] [--cross-block]` | 找出跨行逐字复现的句子，并标出被哪些规则覆盖；只看原作，不含改写新块的行 |
| `validate`、`reconcile`、`status` | 校验全部共享条目、对账去向、查看当前一致性与待处理问题 |

`search`、`gather`、`shared`、`questions`、`echoes` 默认每页 20 条，筛选后再分页。从第 1 页开始，保留筛选条件用 `--page N` 续看，`--limit N` 调整每页条数。除 `search` 外可用 `--all` 取完整结果。分页是实时查询，纳入、对账和提交校验始终覆盖全部相关条目。

`gather reading --block s0001` 并列各阅读者对同一块的梗概。`gather style --key ca:s1` 只取一个来源键。`--block` 对梗概按块号匹配，对其他条目按直接引用、规则成员、明确指定的块或行、问题选项引用或关联梗概筛选。

用户使用的管理命令：

```powershell
python cli/emt.py unify questions <项目>
python cli/emt.py unify answer <项目> <问题> --option <选项id> | --text <裁定> | --unresolved [--note <说明>]
python cli/emt.py knowledge status|list|check <项目>
```

## 共享条目

条目按键存修订，每次 `put` 新增一个修订，不覆盖旧修订。

| 键 | 内容 | 归属 |
|---|---|---|
| `term:<原文>` | `{source, target, note?, literal?, aliases?, avoid?}`，键必须等于 `source`；落选译名写进 `avoid`，不得等于 `target` | 数据库 |
| `world:<名称>` | `{title, body, visibility?}`，Markdown 正文 | 数据库 |
| `rule:<id>` | 阶段 3 的规则字段，加 `status`（`adopted` / `unresolved`）、`scope`、`note`、`refs`、`sources`、`visibility`；可选 `supersedes`、`guard`、`topic`、`target`、`applies_to` | 数据库 |
| `synopsis:<块>` | `{summary, refs, sources}` | 数据库 |
| `guide:<文件>` | `{body, stages, tags?, reveal_after?, title?}`：`body` 写成项目 `guides/<文件>.md`，其余写入 `guides.yaml` 的适配（字段见 [guides.md](../guides.md)）；已有适配时可只给 `body`，data 也可以直接是 markdown 正文字符串。给了 `tags`、`reveal_after` 或 `title` 而没有 `stages` 时拒绝（改适配须同时写明 `stages`）。之后由用户直接编辑正文 | 外部 Markdown 与 `guides.yaml` |
| `meta` | 用户的基础资料，只读 | 外部 Markdown |

可见性 `visibility` 只能是 `{"spoiler_free": true}` 或 `{"reveal_after": "<块>"}`：

- `rule` 必须写；`world` 不写时只在全作视角的阶段可见。
- `guide:` 不用 `visibility`，在 data 中直接写 `reveal_after`，不写时始终可见。
- `reveal_after` 必须是存在的剧情块。

规则的适用范围 `applies_to` 决定规则进入哪些句子的翻译输入，与可见性分开（见 [data-model.md](../data-model.md#输入路径与适用集合)）：可含 `rows`、`blocks`、`routes`、`speakers`、`tags` 字符串数组和 `match` 字符串（原文包含该串），多个条件须同时满足；`{"global": true}` 表示全作适用。

- 共享 `world` 按剧情可见性供主动查阅，不写 `applies_to`。
- `rule` 只有 `adopted` 的生效，按成员与 `refs` 中的行、`scope` 为 `全作` 或 `applies_to` 进入句子输入。

## 统一步骤

1. **汇集**：对四种种类各运行一次 `gather`，记下纳入与未纳入的 harness 及原因。只采纳纳入的 harness，不部分采用。每条私有条目都有来源键：consistency、style 为 `<harness>:<id>`，world 为 `<harness>:<主题>#<序号>`，梗概为 `<harness>:<块>`。
2. **world**：按主题合并各家条目，逐条决定可见性。不涉及剧透的写 `spoiler_free`；随某块揭示的写 `reveal_after`；同一事实的早期部分与揭示后部分拆成两篇。推断、未知的内容不能写成事实，要么回查原文后改述，要么明示“推断”“未决”。只在某条路线成立的事实，正文写明路线；互斥路线不得合成同一段过去，也不得互相补全。
3. **译名**：统一各家的译名分歧，写 `term:`；各家冲突交用户裁定。写完后回头改掉已写条目里的落选译名，`validate` 会扫描 world 正文、梗概、规则的 `note`、`scope`、`target.text`。
4. **规则**：合并为共享 `rule:`，每条带来源键与可见性。
   - 回声：运行 `echoes --cross-block`，对“未覆盖”的每一组，要么补一条共享逐字复现规则，要么登记决定说明为什么不设约束（例如偶然同句、套话）。
   - 定文：`target.status = "binding"` 只用于少数高风险复现（标题、暗语式回声等），每条都要有用户裁定。其余规则写 `provisional` 或不写 target。
   - 揭示规则拆分：信息揭示规则本身写着秘密，可见性不能早于揭示块。需要在揭示前提醒译者时，另拆一条 `guard: true` 的规则，其 `note`、`scope` 只写揭示前的约束措辞，不写秘密。
   - 合并或改写时，新规则用 `supersedes` 列出旧规则 id，并删除旧规则；被取代的规则仍存在会校验失败。
5. **翻译指导**：把纳入的 style 合成 `guide:<文件>`，以用户基础资料为准，补充例外与按角色或说话对象的声口。先用 `tags` 查看已定义的标签，在 `stages`、`tags` 中写明给哪些阶段和哪些块。涉及后期信息的声口必须加 `reveal_after`。
6. **登记去向**（见下节）并**提出问题**，等用户裁定后落实。
7. 指导与梗概齐备后，统筹按照现有指导整理文体、说话人及其他内容类型，核对所有块，并为每份指导指定适用标签。统筹在本次 harness 对话中展示逐块预览，等用户明确同意后应用。用户要求调整时重新预览并确认。具体格式见[指导分块](../guides.md#第四阶段的指导分块)。

## 私有条目的去向

纳入 harness 的每条 world、consistency、style 条目都必须有去向，用 `ruling` 登记：

```json
{"id": "r-1", "product": "rule:name-1", "category": "agreed",
 "sources": ["a:rule-1", "b:rule-1b"], "reason": "两家一致，已回查原文 <行ID>"}
```

字段：`id`、`product`（现有共享条目的键，或现有翻译指导 `guide:<文件>`，或 `null`；style 提议可登记到它合成的那份指导）、`category`、`sources`、`reason`（必须写明依据）、可选 `candidates`（每项带 `source`）。

| category | 含义 | 谁可登记 |
|---|---|---|
| `agreed` | 多家一致采纳 | 统筹 |
| `single_verified` | 单家提出，统筹回查原文后采纳 | 统筹 |
| `dropped` | 舍弃，`product` 为 `null`；可引用未纳入 harness 的条目 | 统筹 |
| `user_ruling` | 用户裁定的结果 | 只由 `unify answer` 写入 |
| `unresolved` | 用户明确暂列未决 | 只由 `unify answer --unresolved` 写入 |

阅读 harness 的逐块 reading 条目不要求逐条登记去向，只在梗概的 `sources` 里引用。

## 问题与用户裁定

各家冲突、定文审议中仍有分歧的措辞、统筹拿不准的取舍，一律用 `ask` 交用户：

```json
{"id": "q-1", "kind": "consistency", "title": "标题", "question": "分歧与需要判断的内容",
 "products": ["rule:name-1"],
 "options": [{"id": "a", "label": "选项甲", "text": "裁定内容", "sources": ["a:rule-1"], "refs": ["<行ID>"]}],
 "candidates": [{"source": "b:rule-1b", "text": "候选意见"}],
 "recommendation": {"label": "选项甲", "reason": "建议及依据"}}
```

- `kind`：`world`、`consistency`、`style`、`glossary`、`synopsis`。
- `products` 必须是现有共享条目的键（可含 `guide:<文件>`）；没有共享条目时写 `[]`，所以先 `put` 一个暂定版本再提问通常更方便。
- `options` 非空，选项 id 唯一；`sources` 与 `refs` 必须真实存在。
- 已被用户裁定的问题不能再改，新的分歧另提一个问题。

用户用 `unify answer` 裁定：选一个选项、写自定义裁定，或暂列未决。每个 `products` 条目各写一条 `ruling:q.<问题>.<序号>`，category 为 `user_ruling` 或 `unresolved`，记为用户所作。用户重新裁定会取代旧的裁定，此时之前的 `applied` 标记自动失效。

裁定后问题显示为 `ruled`。统筹按裁定改好共享条目，再运行 `applied <问题>` 登记已落实。

## 梗概合成

`gather reading` 取得各家逐块梗概，按阅读顺序逐块合成 `synopsis:<块>`：

- 沿用统一后的译名，不出现 `avoid` 中的落选译名。
- 各家梗概与原文或共享 world 矛盾时，以回查原文的结论为准；各家都错时自行改写，`sources` 为 `[]`。
- 只写到该块为止已知的内容，不写后面才揭示的身份、动机或结局；秘密以该块当时呈现的样子写，不补出揭示规则保护的内容。
- 互斥路线只写本块所在路线成立的部分。
- `summary` 非空，不超过 300 个非空白字符。
- `refs` 全部在该块视野内，且至少一条属于本块。
- `sources` 写 `<阅读 harness>:<块>`，只能引用纳入的 harness。
- 第八阶段改写出的新版本块（edition 块）没有阅读成果，`gather reading` 中没有它们的梗概。每个新块产生一条统筹梗概待办，原因为“改写新块：据新原文自写梗概（sources 为 []）”；统筹据新块原文自写 `synopsis:<新块>`，`sources` 为 `[]`。
- 只要写了任何梗概，`validate` 就要求每个剧情块（含改写新块）都有，并列出缺失的块；可以先在别处起草，最后一次性写入。
- 单家与其他家冲突、需要取舍的写法，交用户裁定。

## 校验与对账

`validate` 检查：各条目格式、规则取代关系、落选译名残留、梗概覆盖全部块。

`reconcile` 检查：

- 纳入 harness 的每条私有条目都登记了去向；
- 决定与共享条目引用的来源键都存在，且没有采纳未纳入 harness 的条目（`dropped` 除外）；
- `product` 指向现有共享条目；
- 每条共享规则都有以它为 `product` 的决定；
- 规则 `status` 为 `unresolved`，当且仅当对应决定为 `unresolved`；
- `binding` 定文有用户所作的 `user_ruling`；
- 梗概的 `sources` 都来自纳入的 harness。

## 翻译前定文审议

新建项目首次登记翻译前，在统筹目录运行 `python unify.py binding-plan`。先从第三阶段概念规则中补齐术语，再审阅模板中的全部术语和已采纳逐字复现。候选按共享知识生成，未录入的专名仍需人工检索。将模板另存为 `bindings.json`，例如：

```json
{
  "term:形見函": {"decision":"bind","text":"留念匣","variants":["形見箱"],"exclude":[]},
  "rule:echo": {"decision":"keep","text":""}
}
```

- `pending` 表示暂缓，不能应用。所有候选都须明确处理。普通术语选 `keep`，沿用原 text，缺失时仅提示。已绑定项改为 keep 会解除强制，复现用语转为暂定。
- `bind` 将术语译名同步为 text，并生成 `fixed_term` 共享规则。按原词和 variants 在可译消息里做子串匹配，每行计一次，单行也可绑定。exclude 填需排除的消息 ID。术语 aliases 不自动视为原文异写。复现定文按已有成员行生效。
- 运行 `python unify.py binding-plan bindings.json` 核对原译、拟译、行、块与例外。同一消息的相同引文指定不同定文会报错。嵌套词、多义和揭示边界须人工检查。预览列出原始命中，分块标签的 ignore 仍优先。
- 用户明确确认完整预览后执行 `python unify.py binding-apply bindings.json --confirmed <编号>`。零定文同样需要确认。方案、原文、术语或规则变化时须重新预览。应用在同一事务内写入定文、用户裁定及审议记录。检查 validate、reconcile、status，再完成指导分块。
- 旧项目不补登记。新项目已登记翻译后，继续使用原有增量修订流程，不能用此命令批量覆盖进行中的工作。

## 当前知识与一致性

`knowledge status` 查看依赖一致性，`knowledge list` 列出当前条目。需要完整审计时运行 `knowledge check` 或统筹 `validate`；`reconcile` 检查私有条目的去向和用户裁定是否落实。

原文、world、术语或 binding 变化时，只影响实际使用这些输入的路径；内容恢复后可以重新一致。meta 与翻译指导不进入签名，修改它们不会让已有产物不一致。数据归属和增量规则见 [数据模型](../data-model.md)。

## 常见陷阱

- 部分采用未纳入的 harness：`reconcile` 会报告，只有 `dropped` 可以引用它。
- 只靠多数一致采纳，没有回查原文。
- 把 `inferred` / `unknown` 的内容写成事实，或把互斥路线合成同一段过去。
- 揭示规则的可见性早于揭示块，或在 `spoiler_free` 的规则里写出秘密。
- 梗概里写入后文才揭示的内容。
- 落选译名残留在已写的 world、梗概、规则里。
- 回声“未覆盖”的组既没有规则也没有说明。
- 用户裁定后只改了共享条目，忘了 `applied`，或用户改判后没有重新落实。
- 想在 `ruling` 里登记 `user_ruling`：统筹不能这样做，应改用 `ask`。

## 退出

- 校验与对账都通过；
- 有指导时，全项目指导分块已由用户在统筹对话中确认并应用；
- 所有问题都已裁定并落实（`applied`），暂列未决的规则对应 `unresolved`；
- 每个剧情块都有项目梗概；
- 当前共享知识的相关输入一致。
