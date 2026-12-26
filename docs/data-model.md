# 数据归属与一致性

每个项目使用一个 SQLite 主库，原文和译文按业务记录保存增量历史。运行流程使用当前数据、阶段和一致性。

## 唯一归属

一个完整业务对象只有一个维护位置。

| 对象 | 唯一归属 |
|---|---|
| 原文、章节、块、说话人、分支、选择肢、原文增量 | 数据库 |
| 译文、阶段产物、实际标签归属、逐句标记与裁定 | 数据库 |
| world 的正文、事实、证据、可见性和确认状态 | 数据库 |
| 术语、binding 定义、定文、成员、例外和裁定 | 数据库 |
| 梗概、阅读发现、搜索证据、审核讨论、任务执行记录 | 数据库 |
| 背景资料 | 用户文件 `meta/*.md` |
| 翻译指导正文 | 用户文件 `guides/**/*.md` |
| 标签定义、指导的适配 | `guides.yaml`，由工具写入，用户查看 |
| 项目参数、任务范围、重写与审核计划 | 工具自己的管理文件 `config/*.json`，不要手改 |
| prompt 模板 | 仓库 `prompts/` |
| 图片和附件 | 外部文件 |

world 即使使用 Markdown 语法，其正文仍在数据库中，不同时维护 `world/*.md`。外部文档的正文、适用条件、标题等都在文件中，不建立数据库覆盖或文档快照表。数据库中的产物可以记录“我使用了哪个输入路径及其内容摘要”，这属于产物自身的依据，不接管外部对象。

## 每个项目的文件

```text
projects/<项目>/
  data/                     数据库，只由工具写入
    project.db              项目主库，含当前数据和业务历史
    project.status.db       可丢弃的一致性结论与失效标记
    project.lock            项目写锁
    translation-dispatch/   第五阶段每次派发的回执（材料摘要、逐行签名、用语对照），交稿时据此核对与还原
    normalize-dispatch/     第六阶段规范化每次领取的回执
  config/                   工具的管理状态，只由工具写入
    project.json            项目名称、源语言、默认目标语言
    loop/translate.json     第五阶段翻译清单与通道
    rewrite/compose.json    第六阶段重写计划
    purify/review.json      第七阶段检查与定稿计划
    adapt/adapt.json        第八阶段改写计划（版本与任务）
  meta/*.md                 背景资料，翻译前放入，供各阶段 agent 查阅
  guides/**/*.md            翻译指导正文，用户直接编辑
  guides.yaml               标签定义与指导的适配（见 guides.md）
  source/                   首次导入的原始输入包
```

数据库都在 `data/` 下，用户文件（`meta/`、`guides/`、`guides.yaml`）、管理文件 `config/` 和输入包 `source/` 在项目根目录。Codex harness 的沙箱只允许写 `data/`；第 4 阶段（统一）的 harness 要写翻译指导，沙箱允许写整个项目目录。

`source/` 保留首次导入的输入包。当前剧本和后续修改历史都保存在主库，各项目独立维护自己的数据。

主库采用 SQLite WAL 模式，写入使用 `synchronous=FULL`。`Store.tx` 在同一事务内保存业务改动和 `event` 操作记录。`project.status.db` 保存可重新计算的一致性结论。备份主库时，先关闭使用项目的进程再复制数据库，或者使用 SQLite 的备份接口，同时保存原始输入包、用户文件和管理文件。

`meta` 表记录 `source_imported`（首次导入原文的时间），用于区分首次导入与后续增量。原文签名是对当前块、行、说话人、章节和附属文件计算的 source token，不另存整包摘要。

`project events <项目>` 列出操作记录。数据库结构版本与工具不一致时拒绝打开。

## 一致性的含义

每份产物有布尔值 `consistent`：

```text
consistent = 使用时的有效输入内容 == 当前依赖路径的有效输入内容
             且上游依赖一致
```

比较使用规范化内容摘要，不使用更新时间、修订次数、日志序号或记录 ID。内部记录 ID 和并发锁计数用于存储定位与审计，不是业务版本，也不能作为过期依据。

- 新增不适用于本句的知识，本句保持一致。
- 扩大规则的适用范围但仍包含本句，正文未变时本句保持一致。
- binding 只新增其他成员，本句的定文与条件不变，保持一致。
- 修改本句实际使用的事实、术语、定文或文档，相关产物变为不一致。
- 原文、上游正文或相关资料完全恢复后，可以重新一致，不因中途发生过编辑而保持失效。
- 缺失的必要输入，以及本身不一致的上游，不能得到一致的产物。

`initial`、`normalized`、`final` 是工作阶段，`pending`、`excluded` 等表示是否已有产物、原文是否参与当前工作；它们不是一致性的第三种取值。

## 内容哈希与失效标记

全项目统一使用 64 位 BLAKE2b 内容哈希（`serialization.hasher`）。产物写入时记下所用输入的 Merkle 哈希（`consistency/hashes.signature`）：原文、实际选中的术语、规则、梗概、块标签、说话人和草稿。只对实际参与比较的输入取哈希，不对整个数据库或输入包做摘要。文字、阶段记录、依赖、标记、审核和审核区表态中保存的内容摘要就是这一种哈希，读取时直接比较。

判断一份产物是否一致，就是重新算出这些输入当前的哈希并与记下的比较，再确认取得这些输入的上游记录（选中的术语、规则、梗概，规范化所用的重写稿，重写所用的各通道初翻）当前也一致（`dependencies.stale`）。上游是否一致不写进哈希：上游恢复一致后，内容未变的产物随之恢复一致。结论保存在可丢弃的 `project.status.db`（`consistency/status.py`）：

- **写入后标记**：读取结论之前，先处理上次以来事务日志中的写入，按行标记可疑。原文改了某行，标记该行，以及把它所在块当作近处上下文或梗概来源的块中的行；改了块的资料（视野、顺序、标题），按同样范围标记该块与看得到它的块；改了说话人，标记由其发言的行；章节与附属文件不进入译文输入，不标记；知识改动时，按新旧两版的适用范围（术语按原文命中，规则按成员、引用和 `applies_to`，梗概、块标签、说话人改判按块）找出受影响的行；新提交的文字标记所在块的行；明确依赖这些输入的记录、以及有效性建立在其上的知识条目，逐层并入。可疑行的记录和其所在块的块文字的结论被丢弃；原文或知识有改动时，全部知识条目的结论也被丢弃（知识只依赖原文和其他知识）。
- **读取时检查**：结论被丢弃的记录在下次读取时重新计算，只算本次读取涉及的记录；不可疑的记录直接读取已存结论。
- **全部重查**：目标语言、标签定义或重写路由选出的结果变化，或者出现未归类的写入（如 harness 登记），丢弃全部结论。
- **安全性**：结论文件丢失、格式变化或落后于项目事件时，读取时重新计算。另一进程在计算期间推进了标记，本次算出的结论不保存。
- **快照读取**：第五阶段的只读命令在一个读事务内完成，同样使用已存结论；若结论文件已经处理了比该快照更新的写入，本次按自己的快照直接计算，不改动结论文件。

阅读路径和翻译准入共用 `project.status.db` 中独立的视野校验结果。按版本范围和剧情结构摘要复用，摘要涵盖块的顺序、ID、版本、类型、路线、入口、来源与可见前文。仅正文或译文变化时可复用，索引缺失时就地重算。界面轮询交稿数时直接校验，不打开索引。

新增不适用于本句的知识、修改用户文件、改动其他块，都不会让本句重新计算。撤销后内容恢复，相同的哈希也随之恢复，重新计算即得到一致。

每条 CLI 命令、harness 命令或界面请求是一次操作（`consistency.inputs.operation`），共用一份读取缓存和一次标记处理；操作内的提交、回滚和文件写入会清空读取缓存。写事务内的读取不使用、也不保存结论。

可复现的性能测量命令在临时目录生成一个合成项目（`--blocks` 块 × `--rows` 行，带少量术语和规则），报告没有结论时的全量读取、从磁盘读回结论、重复读取、单句、原文改写与恢复、无关新增、全作适用的新规则的耗时；`--copy <目录>` 把项目留在指定目录以便复用：

```powershell
python scripts/benchmark_consistency.py --blocks 20 --rows 50
```

## 输入路径与适用集合

`dependency` 记录产物或知识条目使用的输入路径和内容摘要。明确节点可为原文、知识、剧情块、binding 成员；译文还记录整句的输入选择（`selection`），重写稿记录各通道来源（`compose`）；`path` 可用 JSON Pointer 精确到字段。例如只引用 world 的 `/body` 时，修改未使用的批注不会使产物失效。

同时保存输入选择条件的摘要，检查当前匹配结果。这样新增一条适用于本句的规则也会被发现，不会因为它过去没有依赖边而漏检。JSON 的字段顺序和记录编号不影响比较；数组中具有语义的顺序仍保留。

- 术语按原文命中和目标语言选择。
- 规则按成员、引用、明确的全作范围或 `applies_to` 选择。
- world 供 harness 按剧情可见性主动查阅。
- 标签按块登记和本句说话人得出，用于按标签限定范围的规则和 binding。
- 批量翻译 harness 的输入路径包括当前块与其 packet 提供的邻近原文；规范化还包括对应重写稿。单句接口可显式声明额外上下文。
- 重写稿的 `compose` 依赖包含本块有效的审核区局部裁定及其适用行。变更这些裁定后只标记相关块，普通讨论和表态不影响重写稿。规范化回执同时核对本次任务包里的裁定。

适用范围示例：

```json
{"applies_to": {"rows": ["1:0"]}}
```

也支持 `blocks`、`routes`、`speakers`、`tags` 字符串数组，或 `match` 字符串。多个条件组合时需同时满足；`global: true` 明确声明全局适用。可见性与适用性分开：资料可被阅读，不等于它会自动影响每句。

world 不自动加入句子输入。产物需要追踪某篇资料时，可显式声明对该 world 的依赖。系统不猜测文本中未声明的隐含关系。

## 用户文件与管理文件

签名只覆盖数据库中的输入：原文、说话人、术语、规则、梗概、块标签、草稿和显式引用的知识。以下文件都不进入签名，修改它们不会让已有译文失效：

- 背景资料 `meta/*.md`、翻译指导 `guides/**/*.md`：由用户负责，命令每次读取当前文件。
- prompt 模板：由开发者维护。
- `config/*.json`：任务范围、重写与审核计划等管理状态。
- 共享术语替换表默认位于工作区的 `config/translation-terms.yaml`，可在 `config/translation-terms-location.json` 的 `path` 字段或词表页面选择其他 YAML 文件。结构为「源语言 → 目标语言 → 词条列表」。每条包含 `source`、`alias` 和 `target` 三个字符串。界面编辑当前语言对并保存到选中的文件。第五阶段按翻译通道显式启用，派发回执保存该次映射，提交时先还原译词。重写和规范化使用实际入库正文。`term_positions` 表按译文记录 ID 保存标记及其在还原正文中的字符区间，供工作台对照和本通道返工时定位。

其中目标语言（`config/project.json`）、标签定义（`guides.yaml`）、翻译通道的内容权限（`config/loop/translate.json`）和重写计划的通道路由（`config/rewrite/*.json`）决定为每句选用哪些数据库输入；它们选出的结果变化时，受影响的句子按新的选择检查。数据库不保存这些文件的副本，也不覆盖它们。

## 改写版本

第八阶段把原作改写成同语言的新版本，整理结果作为原文增量写入，成为普通剧情块：块带 `edition`（版本 id）与 `derived_from`（原作块），消息可带 `derived_from`（原作消息）。它们和原作一样有原文签名、译文与各阶段记录。新块沿用原作的标签与按块/按行限定的知识：范围匹配时，新消息也按其对应的原作消息和原作块判断，没写消息映射时按整块对应；知识的 `reveal_after` 按对应的原作块判断。新块只产生第四阶段的梗概待办，需要自己的梗概；不产生阅读、规则待办与原文复核任务。终稿视图与导出按版本分开，缺省只含原作。

## 剧本增量

`source append <项目> <增量文件>` 使用下文相同的 token 和操作格式，只接受 `add`。重复 ID 或混入改写、排除操作都会使整批失败。新增块、新增到已有块的消息与第 2～4 阶段待办在同一数据库事务内生效。全作 harness 随原文增长；显式指定块的 harness 保持其范围。

`source_patch` 保存新增、改写、排除、恢复和撤销事件，同一事务内更新原文表中的正文、顺序和 `active`。旧原文、译文和操作记录随业务历史保留。

提交前通过 `source history` 获取当前 `token`，作为并发检查的 `expected`：

```json
{
  "expected": "读取到的 token",
  "operations": [
    {"op": "add", "id": "1:new", "block": "b1", "after": "1:0",
     "data": {"id": "1:new", "type": "text", "speaker_id": null, "text": "追加の原文"}},
    {"op": "exclude", "id": "1:1"}
  ]
}
```

`replace` 需要同 ID 的完整原文对象；`restore` 恢复已有对象；`after: null` 表示块首。支持 row、block、chapter、speaker、extra。整批按输入准入规则校验，失败不写入部分结果。再次导入完整剧本时，计算差异并追加事件，不覆盖基线或原始输入包。

```powershell
python cli/emt.py source history demo
python cli/emt.py source apply demo patch.json
python cli/emt.py source revert demo <记录ID> --expected <token>
python cli/emt.py source impacts demo
python cli/emt.py source resolve demo <复核任务ID> --expected <token> --note "已复核"
```

## 逐句接口

身份为 `(row, language)`。阶段结果存入 `stage_record`，历史只追加，正文通过 `text` ID 引用；判断下游是否一致时比较上游正文与一致性，不比较记录 ID。

```powershell
$translationState = python cli/emt.py translation get demo 1:0 | ConvertFrom-Json
python cli/emt.py translation submit demo 1:0 --phase initial --expected $translationState.token --expected-inputs $translationState.inputs.initial --body "过桥"
python cli/emt.py translation history demo 1:0
python cli/emt.py translation list demo --block b1
python cli/emt.py end show demo
python cli/emt.py end export demo --out output/current.json
```

`expected` 防止覆盖同一句的并发修改；`expected_inputs` 确认生成时使用的相关输入仍相同。它们是不透明摘要，不是用户需要管理的版本号。采用已有候选可用 `--use <文字ID>`。

重写稿提交须用 `--expected-inputs` 回传任务包末尾的输入摘要。初翻和规范化的逐行交稿由后台根据派发记录补齐 `source_signature` 与 `input_signature`。提交期间相关输入发生变化会拒绝写入。显式依赖的 `dependencies` 项包含 `kind`、`key`、可选 `path` 和所读内容的 `signature`。

## 知识与复核

world、术语、binding 等完整对象通过数据库入口维护：

```json
{
  "key": "world:bridge",
  "expected": "missing",
  "data": {"title": "过桥", "body": "核实后的事实。", "visibility": {"spoiler_free": true}},
  "dependencies": [{"kind": "source", "key": "1:0", "signature": "读取到的内容摘要"}]
}
```

```powershell
python cli/emt.py knowledge list demo
python cli/emt.py knowledge check demo
python cli/emt.py knowledge apply demo knowledge.json
```

新条目的 `expected` 为 `missing`；已有条目使用读取到的 `token`。该接口只接受 term、world、rule、synopsis；背景资料（meta）、翻译指导（guide）、标签定义和 `config/` 管理配置都是文件，不能用它修改。

复核任务记录哪些对象受到影响，候选 binding 成员也通过任务提出，不自动采纳。复核结论不替代实际知识修改或翻译；产物最终是否一致仍由输入内容计算。知识依赖不允许形成循环。

## API

统一前缀 `/api/p/<项目>/`：

- `GET blocks`、`GET block/<块>`、`GET search`：原文目录、分块正文/候选译文与原文查找。
- `GET w/overview`、`GET w/shared?prefix=world`、`GET w/questions`、`POST w/unify/answer`：概览、当前数据库知识与待裁决问题。
- `GET w/guides`、`GET w/guide/preview`、`POST w/guide/set|remove`、`POST w/tags/edit-block|edit-guides`：翻译指导与标签维护。
- `GET w/translation-terms`、`POST w/translation-terms`、`GET/POST w/translation-terms/location`：工作区共享术语替换表。
- `GET w/loop/translate`、`GET w/board`、`GET w/rewrite/compose`、`GET w/adapt`、`GET w/decide/review` 及对应写操作：各阶段工作台视图与管理动作。
- `GET w/find`、`GET w/product?block=<块>`、`GET w/product/status`、`POST w/end/set`：全作检索、当前终稿与一致性。
- `GET w/reader-reports` 供用户按需查阅已启用的通读角色在各自目录维护的 `report.md`。
- `GET changes?since=<seq>&wait=<秒>`：只返回 `{seq, files}`，即数据库变更计数和外部文档文件的状态，供界面刷新。

导出只组装当前一致的终稿。
