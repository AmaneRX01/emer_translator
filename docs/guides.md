# 标签与翻译指导

用户要在不同阶段、对不同类型的剧情块给 harness 不同的翻译要求，比如诗行怎么排、方言对白怎么处理、某个角色的声口。本项目把这件事分成三部分：

| 部分 | 存放 | 谁写 | 作用 |
|---|---|---|---|
| **指导正文** | `projects/<项目>/guides/<文件>.md` | 第 4 阶段统筹写出初稿，之后由用户直接编辑文件 | 原样给 harness 的要求、风格、声口、例文 |
| **适配清单** | `projects/<项目>/guides.yaml` | 由工具写入：管理入口的 `guide`、`tags define`，审阅界面「翻译指导」页，第 4 阶段的 `put guide:<文件>` | 定义标签，规定每份正文给哪些阶段或角色、哪些标签的块、何时可见 |
| **块标签** | 数据库 `blocktags:<块>` | 第 4 阶段按用户确认的方案登记，用户可用 `tags set` 或审阅界面调整 | 给块登记内容和语域标签 |

用户只维护正文；适配清单由 agent 协助用户维护，用户打开 `guides.yaml` 即可查看全部适配。各阶段的 harness 通过 `brief [块]` 和各 packet 中的 `briefing` 读到适用的指导，不能修改清单。

翻译指导和背景资料（`projects/<项目>/meta/*.md`）都由用户负责：命令每次运行时读取当时的文件，改完立即生效，但**不进入任何译文的签名**，修改它们不会让已有译文失效。需要按新指导重做时，由用户决定重做哪些块。`guide preview` 随时可以确认 harness 会收到什么。

## 第四阶段的指导分块

统筹用 `unify.py put` 写出的新指导先作为草稿保存在项目内。已发布的指导继续按当前配置下发，也可参加这一轮。

1. 在第四阶段 harness 运行 `python ./unify.py tag-plan`，模板写入本目录的 `routing-template.json`。根据已有指导、原文、说话人和梗概补充标签，逐块核对，并为每份指导明确选择范围。
2. 将完整方案保存为本 harness 的 JSON 文件。比如单块项目可写 `{"tags":{"system":{"kind":"register","label":"系统文案"}},"blocks":{"menu":["system"]},"guides":{"translation/system":["system"]}}`。全作指导的值为 `"*"`。角色标签可用 `speakers` 自动匹配。改写块填 `null` 时沿用原作登记，填写数组时单独登记。每个块至少有一个有效标签。
3. 运行 `python ./unify.py tag-plan 方案.json`。统筹在本次 harness 对话展示标签定义、逐块归属和各阶段收到的指导，等用户明确同意。修改方案后重新预览并确认。
4. 统筹运行 `python ./unify.py tag-apply 方案.json --confirmed <预览编号>` 应用确认的版本。新指导随之发布。新增块、调整指导或变更分类后，第四阶段的 `status` 会提示再次核对。

## guides.yaml

```yaml
tags:
  verse: {label: 歌谣·诗行, kind: register}
  emma: {label: 埃玛, kind: character, speakers: ['005']}
guides:
- file: translation/verse          # guides/translation/verse.md
  stages: [translate, compose.normalize]
  tags: [verse]                    # 不写表示全部块
- file: voice/emma
  stages: [translate]
  tags: [emma]
  reveal_after: s0012              # 不写表示始终可见
```

**标签**（`tags`）：

- `kind`：`content`（内容，通道可按 `allowed_tags` 拒接）、`register`（语域）、`character`（角色）。
- `character` 标签按 `speakers` 自动匹配块内发言者，使用单行改判后的说话人，并计入混合消息中明确指定的片段说话人。
- `content` 和 `register` 使用已登记的块标签。新增块在统筹的分块轮次归类，也可由用户直接登记。
- `binding_policy: ignore`：整块不下发、不校验 binding 定文。
- 其他字段：`label`、`route`、`note`。
- 写入和读取 `guides.yaml` 时检查字段类型：`label`、`note` 是字符串，`route` 是 `true` 或 `false`，`speakers` 是说话人 id 字符串数组；不合格时报错。

块标签示例：`blocktags:s0002 = {"tags": ["verse"], "rows": {"verse": ["2002:0000", "…"]}, "by": "user", "note": ""}`。`rows` 是打标签时指出的具体行，随 `tags` 一起给 harness。

标签决定哪些块带哪些标签，因而会影响按标签限定范围的 world、规则和 binding 是否适用于某句：改了标签定义，受影响的句子会按新的适用结果检查。被指导文档使用的标签不能删除。

**指导**（`guides`）：

- `file`：`guides/` 下去掉 `.md` 的相对路径，各段只含字母、数字、点、横线和下划线。
- `editions` 可填改写版本 ID 数组，例如 `[kids, teen]`。仅供 `adapt` 及其角色使用，省略时所有版本共用。版本范围与角色、块标签、揭示条件同时生效。工作台「翻译指导」页可填写版本并切换预览。登记和预览示例见[第八阶段](stages/stage-8-adapt.md)。
- `stages`：阶段名，或 `<阶段>.<角色>`，只用八个阶段名：`inspection`、`reading`、`rules`、`unification`、`adapt`、`translate`、`compose`、`review`（如 `compose.normalize`、`review.structure`、`adapt.rewrite`）。只写阶段名就覆盖该阶段所有角色。`python cli/emt.py stages` 列出全部阶段与角色。
- `tags`：不写表示全部块；否则只对带其中任一标签的块生效。
- `reveal_after`：在该块进入读者视野前不给出。只有按视野工作的阶段遵守它：`inspection`、`reading`、`rules`、`unification`、`adapt`、`translate`、`compose`，以及 review 的 `reader` 角色；review 的其他角色看全作，始终收到。视野中有改写新块时，同时计入这些新块对应的原作块，所以 `reveal_after` 写原作块即可覆盖改写版本。
- `title`：缺省取正文第一个 `# ` 标题，再缺省取文件名。
- 多份指导按清单中的顺序给出。写入时检查阶段、标签和 `reveal_after` 的块是否存在；正文缺失的条目不会下发。

各阶段在哪里收到：

| 阶段 / 角色 | 位置 |
|---|---|
| 全部阶段 | `brief [块]` 命令 |
| translate | `packet` 的 `tags`、`briefing` 两节（`--section briefing`），`guides` 同样按当前块的标签与视野筛选 |
| compose 的 rewrite、normalize | `packet` 的「翻译指导」一节 |
| adapt 的 rewrite、normalize | `packet` 的 `briefing` |
| review 的 binding | `packet` 的 `briefing`（按块） |
| review 的 cross、synopsis | `packet` 的 `briefing` |
| review 的 semantic、structure | `packet` 第 1 页的 `briefing` |
| review 的 reader | `read` 的开头 |

## 命令

```
python cli/emt.py guide list|matrix <项目>                 # list 另列出没有适配的正文、无法登记的文件名、退回的指导和不能生效的适配
python cli/emt.py guide show|remove <项目> <文件>
python cli/emt.py guide set <项目> <文件> --stage 阶段[.角色] … [--tag 标签 …] [--reveal-after 块] [--title 标题] [--body 正文文件]
python cli/emt.py guide preview <项目> <阶段[.角色]> [块]   # harness 对该块实际会收到的全部指导
python cli/emt.py tags list <项目>
python cli/emt.py tags define <项目> <标签> [--input 定义JSON]  # 不给 --input 表示删除
python cli/emt.py tags set <项目> <块> --tag 标签 … [--note 说明]
python cli/emt.py tags edit-block <项目> <块> [--add 标签 …] [--remove 标签 …]
python cli/emt.py tags edit-guides <项目> <标签> [--add 指导 …] [--remove 指导 …]
```

`guide list` 返回：

- `guides` 包括已发布指导及带 `draft: true` 的统筹草稿，退回项另列；
- `unlisted`：`guides/` 下还没有适配的正文；
- `invalid`：文件名不能作为指导名的正文（如含空格或非 ASCII 字符），改名后才能登记；
- `returned`：第 4 阶段退回、等待重写的指导；
- `problems`：清单中不能按原样生效的条目：没有的阶段/角色、未定义的标签、`reveal_after` 不是剧情块、缺少正文。

`guide set` 整条替换该文件的适配；不给 `--body` 时保留现有正文。第 4 阶段统筹写 `guide:<文件>` 时给出正文和适配（`stages`、`tags`、`reveal_after`、`title`），只改正文时只给 `body`；改 `tags`、`reveal_after`、`title` 而不写 `stages` 会被拒绝。它用 `tags` 命令查看已定义的标签。

统筹用 `reopen-shared guide:<文件> --reason <原因>` 退回一份指导后，这份指导不再下发给任何 harness，也不出现在 `guide list` 的 `guides` 中，直到它被重新写入：统筹 `put guide:<文件>`，或用户 `python cli/emt.py guide set`；也可以删除（`guide remove` 或统筹 `drop guide:<文件>`）。以上任一操作都会结清这条退回待办。

审阅界面「翻译指导」的「块标签」可按 ID、标题或标签查找块，勾选或取消其标签。取消自动匹配的说话人标签会为该块登记例外，重新勾选可恢复自动匹配。单独编辑改写块的标签后，它使用自己的登记。

「标签指导」可按标签勾选关联的指导。选中原先用于全部块的指导，会把它限定到当前标签。取消最后一个标签会将范围保存为 `tags: []`，暂停下发，正文仍可编辑。需要恢复到全部块时，在指导编辑器勾选「全部块」。草稿沿用第四阶段的对话确认流程。「预览」可按阶段和剧情块核对实际下发的指导。
