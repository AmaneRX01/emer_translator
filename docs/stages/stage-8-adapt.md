# 第八阶段：改写（stage-8-adapt）

第八阶段把原作原文改写成同一语言的新版本（例如面向儿童的日文版），新版本作为同一项目里的新剧情块加入，之后像原作一样被翻译、重写和检查。流程与第六阶段相同，分两个角色：

1. **改写**：读原作原文（现算成小说格式），按翻译指导写出一份新的小说稿。管内容与文笔，不管消息结构。
2. **整理**：把改写稿切分回消息结构：逐段判断类型与说话人，照录文字，可选地标出每条消息对应的原作消息。

一个改写版本（edition）可以覆盖全作或其中一部分；同一项目可以有多个版本，彼此独立。

## 前提

- 原作已导入；第四阶段已整理当前共享知识（新块沿用原作的知识，见下文）。
- 已为每个版本建好两个 harness：一个改写角色，一个整理角色。同一个 harness 可以服务多个版本。

## 使用

```powershell
python cli/emt.py harness create <项目> adapt --role rewrite [--id <id>]
python cli/emt.py harness create <项目> adapt --role normalize [--id <id>]
python cli/emt.py adapt init <项目> --plan <计划.json>
python cli/emt.py adapt add-blocks <项目> --block <原作块> [--block …] [--edition <版本>]…
python cli/emt.py adapt status <项目>
python cli/emt.py adapt check <项目>
python cli/emt.py adapt prune <项目>
```

计划保存在 `config/adapt/adapt.json`，字段：

| 字段 | 含义 |
|---|---|
| `editions[]` | 改写版本：`id`、`rewrite`（改写 harness id）、`normalize`（整理 harness id） |
| `tasks` | `[{id, edition, blocks}]`，`blocks` 是一个或多个原作块（多个时合并改写）；写 `"auto"` 时按顶层 `blocks` 为每个版本、每个块生成 `<版本>.<块>` 任务 |
| `blocks` | 只在 `tasks` 为 `"auto"` 时使用：原作块 id 数组；不写入保存的计划 |

登记时核对：两个 harness 必须属于 `adapt` 阶段且角色相符；版本 id 唯一；任务 id 在整个计划内唯一（同一个 harness 可以服务多个版本，按任务 id 区分）；任务只引用原作块，同一版本内一个原作块只能出现在一个任务里。`adapt add-blocks` 为每个版本（或 `--edition` 指定的版本）追加单块任务，已覆盖的块不重复登记。

两个角色的 harness 命令：

| 角色 | 启动器 | 命令 |
|---|---|---|
| rewrite | `./adapt.py` | `status`、`brief`、`packet <任务>`、`submit <任务> <文件> --expected-inputs <摘要>` |
| normalize | `./adapt-normalize.py` | `status`、`brief`、`packet <任务>`、`submit <任务> <文件> --expected-inputs <摘要>` |

prompt 在 `prompts/stage-8-adapt/<角色>/`。翻译指导可以用 `adapt`、`adapt.rewrite`、`adapt.normalize` 作为适用阶段，说明这个版本要改成什么样。

两个角色领取任务时都会自动匹配版本。旧指导和省略版本的指导适用于全部版本。只给特定版本的指导可在工作台或管理命令中指定版本 ID，多个版本重复使用 `--edition`。第四阶段写入指导时使用 `editions` 数组。单独查阅 `brief [块] --edition <版本>` 和预览时，省略版本只显示通用指导。

```powershell
python cli/emt.py guide set demo short --stage adapt.rewrite --edition kids --body short.md
python cli/emt.py guide preview demo adapt.rewrite b1 --edition kids
```

## 输入与输出

任务状态由工具现算：

| 状态 | 含义 | 谁处理 |
|---|---|---|
| `pending` | 还没有按本任务全部原作块写的改写稿（计划改了 `blocks` 后，旧稿不再算数） | 改写角色 |
| `stale` | 本任务的任一原作块在改写稿之后发生了变化 | 改写角色重写；整理角色无法清除，等新稿 |
| `draft` | 当前改写稿还没有整理（包括改写角色重新提交之后） | 整理角色 |
| `normalized` | 新块已按当前改写稿和当前的块列表整理 | — |

**改写角色**

- `packet` 给出：`input_signature`、本任务原作各块的原文（小说格式：有名牌的写作“称呼：正文”）、`tags`、`briefing`、说话人、`current_draft`、输出路径。
- 提交 `submit <任务> <文件> --expected-inputs <packet.input_signature>`：原作已变化或缺少摘要时拒绝；工具只检查非空。稿件存为块文字，轨道 `adapt:<版本>`，语言为原文语言；原作块变化后任务变为 `stale`。

**整理角色**

- `packet` 给出：`input_signature`（改写稿的摘要）、改写稿全文、原作各块的逐条原文（ID、类型、说话人、文字）、可用说话人与消息类型、本任务已生成的新块、`briefing`。
- 提交 `submit <任务> <文件> --expected-inputs <packet.input_signature>`：缺少摘要，或改写稿在取 packet 之后已更新时拒绝。
- 提交文件为 `{"blocks": [{"title"?, "rows": [{"type", "speaker_id", "text", "translatable"?, "speaker_name"?, "derived_from"?, "segments"?}]}]}`：可以切成多块；`speaker_id` 须是已有说话人或 `null`；`translatable` 为 `false` 的消息可以是空文字；`segments` 只用于 `mixed` 消息，格式同 [INPUT.md](../../INPUT.md)（起止偏移与片段类型）；`derived_from` 可选，只能列本任务原作块中的消息。格式问题和原文校验失败都以 `problems` 列表返回（退出码 1），不写入任何内容。
- 提交通过后，新块与新消息作为原文增量写入项目：
  - 块 id 为 `<第一个原作块>.<版本>`，切成多块时依次为 `….2`、`….3`；消息 id 为 `<块 id>:<4 位序号>`。
  - 块带 `edition`（版本）与 `derived_from`（原作块）；`chapter`、`route`、`kind` 沿用第一个原作块。
  - 块的 `visible` 按原作的块关系在每个版本内分别计算：原作块看得见的块，在本版本中对应看得见由它们改写出的块；同一任务中切出的后一块看得见前一块。版本之间、版本与原作之间互不可见。
  - 每次整理提交都重新编排全部版本的新块：块顺序按计划中的版本先后、再按原作的剧情顺序排列，不会相互冲突；各版本已有新块的顺序与 `visible` 一并更新。
  - 重新整理时，按位置沿用原来的块 id 和消息 id，多出的新增，少了的排除；位置相同、文字未变的消息保留已有译文的一致性。
  - 在原作第一块上写该版本的 `adapt` 标记，记录所依据的改写稿；标记按版本分开保存。

## 孤立的新块与原文变化

计划变化（任务被删除或改了 `blocks`），或某个原作块被排除后，已有的新块可能不再由任何当前任务生成，称为孤立的新块。`adapt status` 在 `orphans` 中列出它们（`{id, edition, title, derived_from}`）；它同时给出每个任务的 `state` 与生成的新块 `outputs`、原作块已被排除的任务 `dropped`、未完成项 `pending` 和 `complete`。`adapt check` 在有孤立块时失败；`adapt prune <项目>` 把它们连同消息一起排除。

重新导入原作原文时，新块不在导入的剧本中：对应的原作块都还在的新块保留（`kind`、`chapter`、`route` 随第一个原作块更新，`visible` 去掉已排除的块），其余随原作块一起排除。`adapt prune` 排除孤立块时，留下的新块按当前计划重新计算顺序与 `visible`，不会再看见被排除的块。消息映射（`derived_from` 只能列本块原作块中的消息）在整理角色提交时和导入的 `source/` 目录中检查；之后排除、修改或移动这些原作消息不会被拒绝。

## 新块沿用原作的知识

新块需要自己的梗概：加入时为第四阶段统筹列一项梗概待办（原因为“改写新块：据新原文自写梗概（sources 为 []）”），梗概覆盖检查也包括新块。其余不产生新工作：没有阅读、规则待办，也没有原文复核任务；阅读与规则阶段的覆盖只计原作块，第四阶段的 `echoes` 也不含新块的行。

- **按范围限定的知识**：规则中按块、按行限定的范围，也作用于由这些块、这些行改写出的新块、新消息；消息没写 `derived_from` 时按整块对应。说话人、标签和原文命中照常按新消息本身判断。规则只对原作中的成员行落实 binding 定文。
- **术语**：按新原文的文字命中，照常生效。
- **标签**：新块没有自己登记的标签时，沿用原作块的标签；人物标签按新消息的说话人得出。
- **可见性**：知识和翻译指导的 `reveal_after` 以原作块为准；新块的读者视为看过其可见块对应的原作块。

原作的知识变化时，沿用它们的新块译文同样按新内容检查。

## 翻译与导出

新块像普通剧情块一样用 `loop add-blocks`、`rewrite add-blocks`、`review add-blocks` 加入后续阶段。在第五阶段的翻译清单和第七阶段的 reader 中，原作与每个版本各是一条剧情线：任务沿各自的线依次开放，新块不必等原作的全部块；当前块是按任务顺序第一个尚待处理的已开放任务。`end show|check|export` 与 `translation export` 缺省只包含原作；加 `--edition <版本>` 处理某个改写版本，各版本互不影响，没有这个版本时报错。

## 退出

每个任务都整理通过（`normalized`），且没有孤立的新块：`adapt check` 退出 0。
