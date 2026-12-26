# 输入材料准入规范

本工具不解析游戏文件。作品侧的预处理负责把原文导出成下面约定的 `source/` 目录；本工具只校验、复制和读取这个目录。

```powershell
python cli/emt.py source check <目录>           # 只校验，不导入；有错误时退出码 1
python cli/emt.py source import <项目> <目录>    # 首次校验并复制；后续同格式输入只追加差异
python cli/emt.py source append <项目> <增量.json>  # 只增加新对象，重复 ID 或非 add 操作整批拒绝
```

- **错误**会阻止导入；**警告**（未定义字段、多余文件、空的可译消息等）不阻止导入，但会在结果中列出。
- 首次导入时整个目录复制进项目。重新导入按完整剧本计算差异，旧包有而新包缺少的对象会被排除；例外是第八阶段生成的改写块：它们不在导入的剧本中，`derived_from` 的原作块都还在时连同消息保留（`kind`、`chapter`、`route` 随第一个原作块更新，`visible` 去掉已排除的块），否则一并排除。只增加材料时用 `source append`，增量文件的 token 和操作格式见[剧本增量](docs/data-model.md#剧本增量)。
- 全部文件使用 UTF-8（无 BOM 也可）。`.jsonl` 每行一个 JSON 对象，空行忽略。

## 目录结构

```
source/
  blocks.jsonl      必需  剧情块
  speakers.jsonl    必需  说话人（名牌）表
  rows/<块>.jsonl   必需  每个剧情块一个文件，逐条消息
  chapters.jsonl    可选  章节卡
  choices.jsonl     可选  选择肢
  graph.json        可选  块之间的跳转
  images.jsonl      可选  含文字的图片登记
```

其他文件或 `rows/` 中不属于任何剧情块的文件会产生警告，不会导入。

## blocks.jsonl：剧情块

```json
{"id": "s0002", "order": 2, "kind": "main", "title": null, "chapter": "ch1", "route": null, "visible": ["s0001"]}
```

| 字段 | 要求 |
|---|---|
| `id` | 必需，非空字符串，全作唯一；同时是 `rows/<id>.jsonl` 的文件名 |
| `order` | 必需，整数，全作唯一；决定阅读顺序 |
| `kind` | `main` / `interlude` / `system` / `route` / `other`，缺省 `main` |
| `title`、`chapter`、`route` | 字符串或 `null`；`chapter` 须在 `chapters.jsonl` 中（提供了章节表时） |
| `visible` | 剧情块 id 数组：玩家读到本块时**已经看过**的块（防剧透视野）。不能含自身或不存在的块 |
| `entry` | 可选布尔值。`true` 表示已确认可从本块独立开始，须明确写 `visible: []`。同一路线的多个块都无前文时，用此字段区分独立入口与预处理的占位值 |
| `edition`、`derived_from` | 仅改写版本的块（第八阶段生成）：`edition` 是版本 id，`derived_from` 是对应的原作块 id 数组；两者须同时出现，`derived_from` 只能引用原作块 |

## speakers.jsonl：说话人

```json
{"id": "001", "name": "ミナ", "blank": false, "status": "proposed"}
```

| 字段 | 要求 |
|---|---|
| `id` | 必需，非空字符串，唯一。是预处理的名牌记录编号，不保证等于真实人物 |
| `name` | 显示称呼，字符串或 `null` |
| `blank` | 布尔值；`true` 表示空白名牌（显示为“无名牌”）。`name` 为 `null` 时应标 `blank: true` |
| `status` | 可选，自由文本（如 `proposed`、`confirmed`） |

## rows/&lt;块&gt;.jsonl：消息

每行一条完整的显示消息，也是一份译文的交付单位。已有消息保留稳定 `id`；改写、排除通过增量处理，拆句、合句应使用新 ID 并保留关联记录。

```json
{"id": "s0002:0000", "type": "text", "speaker_id": "003", "text": "「行こう\n　先へ", "translatable": true, "voice": "v0001"}
```

| 字段 | 要求 |
|---|---|
| `id` | 必需，非空字符串，**全作唯一** |
| `type` | 必需，见下表 |
| `speaker_id` | 必需，`speakers.jsonl` 中的 id，未知时**显式写 `null`** |
| `text` | 必需，字符串。规范化后的原文；换行、引号、全角缩进都属于正文 |
| `translatable` | 布尔值，缺省 `true` |
| `speaker_name` | 可选，本位置的显示称呼与说话人表不同时填写 |
| `voice` | 可选，语音引用 |
| `continuation_of` | 可选，原作在同一显示消息后追加文字时，指向**本块中更早**或**可见前文块**中的消息 |
| `segments` | 仅 `mixed` 消息，见下文 |
| `derived_from` | 可选，仅改写版本块中的消息：对应的原作消息 id 数组，须属于本块 `derived_from` 的原作块。导入的目录和整理提交时检查；之后修改、移动或排除这些原作消息不会被拒绝 |

| type | 含义 |
|---|---|
| `text` | 普通正文，不预判对白/旁白/心声（默认用这个） |
| `dialogue` / `narration` / `inner_voice` | 对白 / 叙述 / 未说出口的心声 |
| `verse` | 诗段 |
| `mixed` | 一条消息含多个声音层次，必须给 `segments` |
| `scene_description` / `caption` / `system` | 场景说明 / 独立字幕或画面文字 / 系统通知 |
| `choice_prompt` / `choice_option` | 选择提示 / 选择肢文字 |
| `other` | 暂不能归类 |

只有在预处理有明确依据时才使用 `text` 以外的语义类型；不要根据引号或空白名牌推断。

### segments（仅 mixed）

```json
{"id": "a:2", "type": "mixed", "speaker_id": "000", "text": "語り。\n《声》\n語り。",
 "segments": [{"type": "narration", "start": 0, "end": 4},
              {"type": "inner_voice", "start": 4, "end": 7, "speaker_id": null, "speaker_name": "船長"},
              {"type": "narration", "start": 7, "end": 11}]}
```

- 偏移按 Unicode 码点计数（与 Python 字符串索引相同），半开区间 `[start, end)`。
- 至少两段，按顺序无缺口、无重叠、非空地覆盖整个 `text`；片段 `type` 不能是 `mixed`。
- 片段省略 `speaker_id` 时继承消息；显式 `null` 表示未知。

## chapters.jsonl：章节卡（可选）

```json
{"id": "ch1", "title": "第１章", "first_block": "s0002", "image": "images/ch1.png"}
```

`id` 唯一，`title` 字符串，`first_block` 必须是已有剧情块；`image` 可选。章节卡不是正文消息，不计入翻译覆盖。

## choices.jsonl：选择肢（可选）

```json
{"id": "s0097:c1", "block": "s0097", "prompt": "s0097:0000",
 "options": [{"row": "s0097:0001", "text": "先へ進む", "target": null}]}
```

`block` 是已有剧情块；`prompt` 与每个 `options[].row` 必须是**该块中**的消息；`target` 为跳转到的剧情块或 `null`。

## graph.json：跳转（可选）

```json
{"edges": [{"from": "s0001", "to": "s0002", "via": "next"}]}
```

`from`、`to` 是已有剧情块，`via` 为非空字符串（如 `next`、`choice`）。

## images.jsonl：图片文字（可选）

```json
{"image": "images/prologue.png", "text": "プロローグ", "status": "proposed", "note": "章节标题卡"}
```

`image` 必需；其余字段按原样保存。

## 不属于输入的内容

- 引擎原始字符串、文件位置、控制码及其逆变换：由作品侧按消息 `id` 管理，不放进 `source/`。
- 翻译知识（术语、世界观、风格）与任何译文：在后续阶段通过命令产生，不随原文导入。
