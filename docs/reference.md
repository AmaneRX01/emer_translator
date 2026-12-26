# emer_translator 使用与开发参考

阶段受控的翻译工具。工具本身不调用模型：harness（Claude Code / Codex 会话）通过本阶段专属的命令读取材料、提交产物；项目状态只经由命令写入 SQLite。

## 目录

| 目录 | 作用 |
|---|---|
| `cli/emt/commands/` | CLI 与 HTTP 共用的业务命令：项目、原文、知识、翻译、审核、harness |
| `cli/emt/validation/` | 输入准入及显式校验：原文、阅读、规则、知识、译文 |
| `cli/emt/database/` | 表结构、事务和业务记录 |
| `cli/emt/consistency/` | 有效输入解析、内容哈希、失效标记与一致性结论、单次操作的读取缓存 |
| `cli/emt/documents/` | Markdown / JSON 文件、翻译指导与 prompt |
| `cli/emt/knowledge/`、`workflows/` | 当前知识、证据、流程状态与当前成品 |
| `cli/emt/stages/` | 八个阶段的注册、角色与阶段命令 |
| `harness_gen/` | harness 生成器：生成、刷新、校验、移除 `harnesses/` 下的工作目录 |
| `projects/` | 每项目独立：`data/` 下是主库 `project.db`、可丢弃的 `project.status.db` 与写锁；项目根目录是用户文件 `meta/`、`guides/`、`guides.yaml`，管理文件 `config/` 和输入包 `source/` |
| `prompts/` | 全部 prompt，供人类直接修改：`stage-<编号>-<阶段>/[<角色>/]`、`shared/` |
| `ui/` | 审阅界面：`server/`（本地 API）、`web/`（React/Vite） |
| `harnesses/` | harness 工作目录 `harnesses/<项目>/stage-<编号>-<阶段>/harness-<id>/`，由 `harness_gen` 管理 |

输入材料的格式与准入规则见 [INPUT.md](../INPUT.md)；各阶段说明见 [docs/](README.md)。

术语替换表默认使用工作区的 `config/translation-terms.yaml`，按源语言和目标语言分组。该文件属于本地数据，不纳入版本控制；不存在时视为空表，首次在界面保存时创建。在「术语替换表 → 工作区共享词表」选择已有 YAML 文件并点「应用位置」，当前工作区的各项目共用该文件，已启用词表的初翻通道在领取材料时读取对应语言对。项目目录链接到另一工作区时，可直接选用那边的词表，也可输入服务端文件路径。外部编辑后点「重新载入」即可查看。选择保存在当前工作区的 `config/translation-terms-location.json` 中，配置项为 `path`，相对路径以工作区根目录为准。

在「翻译清单 → 通道进度」为指定初翻通道启用词表，也可运行 `python cli/emt.py harness term-substitution <项目> <通道> on`，停用时用 `off`。通道默认停用。启用后，命中的可译行附带【emt】用语对照，译者按表给出的写法交稿。脚本按该次派发记录将译词还原后入库。编辑词表或关闭通道开关只影响之后领取的材料。

重写与规范化直接使用入库的实际译文。词表配置独立于原文、规则和上游译稿的一致性检查。

翻译清单按通道统计已交齐的块数。含已记录替换的通道和块显示「词表替换」，打开「查看对照」可看到译文中实际还原的词。修改词表不会改变已经交稿的数量。

打开翻译清单会自动核对交接条件。页面列出缺稿和待复核的通道、块、行号及未决审核项，处理后自动更新。重写领取每个块时也会核对该块实际使用的初翻来源。

共八个阶段：原文核对（`inspection`）、阅读（`reading`）、规则（`rules`）、统一（`unification`），之后是翻译（`translate`）、重写（`compose`）、检查与定稿（`review`）；另有可选的改写（`adapt`），把原作改写成同语言的新版本，作为新剧情块再翻译。首批可以只选少量剧情块，之后向同一计划追加。创建角色、局部定稿和追加任务的命令见[阶段总览](stages/README.md)。

## 权限模型

- 每个阶段有自己的命令名（例如阅读阶段 `./read.py`），由生成器写入 harness 目录，转发到 `cli/emt.py`。
- 运行器配置只放行这一个命令；核心按数据库中的注册记录确认目录身份与阶段。
- harness 只在自己的目录写草稿，经 `submit` 校验后入库；各运行器的读取限制见下文「隔离程度」。新建 harness 时只重写其他 harness 的 `.claude/settings.json`，把新目录加入它们的拒绝列表。

## 使用

```powershell
# 管理入口（在 harnesses/ 之外运行）
python cli/emt.py project init demo [--source-language ja --target-language zh-Hans]
python cli/emt.py project list
python cli/emt.py source check <源目录>                                       # 按 INPUT.md 校验输入
python cli/emt.py source import demo <源目录>     # 首次复制；后续导入只追加差异
python cli/emt.py source apply demo patch.json                     # 新增/改写/排除，整批追加增量
python cli/emt.py source history demo [--row <原文行>]
python cli/emt.py source revert demo <记录ID> --expected <token>
python cli/emt.py source impacts demo                              # world、binding、译文的复核任务
python cli/emt.py source resolve demo <任务ID> --expected <token> --note "已复核"
python cli/emt.py source translation-terms|translation-terms-location demo ...
python cli/emt.py knowledge apply demo knowledge-patch.json         # 数据库知识的增量与具体依赖
python cli/emt.py project events demo                              # 项目操作记录
python cli/emt.py docs list demo                                    # 用户文档：projects/demo/ 下的 meta/、guides/，直接编辑
python cli/emt.py stages                                            # 已注册阶段与命令
python cli/emt.py unify questions|answer demo …                   # stage-4：用户裁决统筹提出的问题
python cli/emt.py knowledge status|list|check demo               # 当前共享知识与一致性
python cli/emt.py loop init|add-blocks|remove-blocks|channel|retranslate|status|check demo ...
python cli/emt.py board list|show|add|edit|reply|propose|decide|done demo ...
python cli/emt.py rewrite init|add-blocks|status|check demo ...
python cli/emt.py review init|add-blocks|remove-blocks|readers|status|inspect|check|rule|target|set|confirm|accept|speaker demo ...
python cli/emt.py adapt init|add-blocks|status|check|prune demo ...
python cli/emt.py harness create demo inspection [--id a] [--runner claude --runner codex]
python cli/emt.py harness list demo
python cli/emt.py harness verify|refresh demo [id...]               # verify 报告缺失或与生成结果不一致的文件；refresh 重写它们
python cli/emt.py harness disable|enable|remove demo a
python cli/emt.py project status demo
python cli/emt.py translation get demo <原文行> --language zh-Hans    # 本句的阶段、一致性与候选
python cli/emt.py translation submit demo <原文行> --phase initial --expected <token> --expected-inputs <摘要> --body "初翻译文"
python cli/emt.py translation history demo <原文行>                 # 本句的人工/机器修订链
python cli/emt.py end show|check|set|export demo ...               # 当前终稿查看、核对、改写与导出
python cli/emt.py export demo --kind reading --out out/reading.json

# harness 内
python ./inspect.py stats | speakers | choices | graph | block s0001 | search 橋   # stage-1-inspection（只读）
python ./read.py meta | block s0002 | context s0002 | submit reading r.json | summaries | status  # stage-2-reading
python ./rules.py summaries | my-world | search 橋 --save bridge | evidence | submit consistency c.json | status  # stage-3-rules（create 时 --from <阅读 harness>）
python ./unify.py gather world | put e.json | ruling r.json | ask q.json | echoes | validate | reconcile | status  # stage-4-unification
python ./translate.py status | packet [块] | world --at <块> | search 橋 --at <块> | block <块> | ask … | board [编号] | reply … | ack … | submit <文件>  # stage-5-translate
python ./compose.py packet <任务> | submit <任务> d.txt --expected-inputs <摘要>; python ./normalize.py packet <任务> | submit <任务> n.json  # stage-6-compose
python ./rebind.py packet --block s0001 | submit b.json --block s0001; python ./audit-semantic.py packet s0001 [--part 2] | submit a.json  # stage-7-review（另有 crosscheck、audit-structure、readthrough、synopsis-diff）
python ./adapt.py packet <任务> | submit <任务> d.txt --expected-inputs <摘要>; python ./adapt-normalize.py packet <任务> | submit <任务> e.json --expected-inputs <摘要>  # stage-8-adapt

# 审阅界面（先在 ui/web 运行 npm ci && npm run build）
python ui/server/serve.py [--host 0.0.0.0] [--port 8770]
```

界面页面：概览、原文、术语替换表、统一（待裁决问题、共享知识）、翻译指导（阶段 × 标签矩阵、编辑、块标签、标签指导、预览）、改写、翻译（清单进度、译文对照与审核区）、重写、检查与定稿（按块或按行定稿与四类标记）、检索（按人物、台词、块、版本与终稿状态筛选全作，结果跳到终稿对应句）、终稿（当前内容与一致性）。
界面的写操作与管理命令共用同一实现与校验。地址加 `?static=1` 时只读取一次变更计数、不保持长连接（打印、截图用）。

输入在准入边界校验一次；普通状态查询读取已保存的提交结果与依赖哈希，不重新校验全部产物。`source check`、`knowledge check` 和统筹的 `validate` 用于主动审计。并发 token 在实际写事务内比较。模块分工见 [代码结构](code-structure.md)。

译文按“原文行 + 目标语言”独立经历 `initial → normalized → final`。每份产物只判断相关输入是否一致，没有项目版本、知识冻结版本或成品版本。新增无关信息不影响本句，相关输入恢复后可以恢复一致。详见 [数据模型](data-model.md)。

项目读写统一使用 `data/project.db`。原文改写、排除、撤销和译文修订的历史都在主库中。备份包括主库、原始输入包、用户文件和管理文件，见[数据模型](data-model.md)。

各阶段的命令一览见 [docs/stages/README.md](stages/README.md)；按阶段、按标签给 harness 的翻译指导见 [docs/guides.md](guides.md)。

## 新增阶段

1. `cli/emt/stages/<阶段>.py`：定义 `STAGE = Stage(number, name, command, title, commands=common.pick(...), kinds={种类: 校验函数})`，并加入 `stages/__init__.py` 的 `registry()`。阶段目录名为 `stage-<number>-<name>`。
2. `prompts/stage-<编号>-<阶段>/task.md`、`skill.md`：占位符 `{{command}}`、`{{stage}}` 等，生成器自动拼接 `shared/workspace`（非翻译阶段还会自动附加 `shared/rules`），需要跨角色共享时可用 `{{> shared/<片段>}}`。
3. `python cli/emt.py harness create <项目> <阶段> [--role <角色>]`。生成器把本阶段的任务合同写入对应运行器的 `AGENTS.md` 或 `CLAUDE.md`，启动时直接读取。生成的文件和所用 prompt 列在 `harness.manifest.json`；改 prompt 或模板后 `harness verify` 报告“与生成结果不一致，请 refresh”，`harness refresh` 重新生成（手工改动会被覆盖，harness 自己的草稿不动）。

## 隔离程度

- Claude Code：`dontAsk` 下只放行本阶段命令与本目录读写，拒绝读取工具、项目和其他 harness；目录须先被信任一次。
- Codex：沙箱限制写入（本目录 + 本项目的 `data/`；第 4 阶段统一要写翻译指导，可写整个项目目录），**不限制读取**；`.codex/` 配置在项目被信任后生效。
- 两者都由核心按注册表二次校验身份：改名、复制启动器或停用的 harness 都会被拒绝。

## 第三方依赖与分发

| 用途 | 组件 | 许可 |
|---|---|---|
| 后端 | PyYAML | MIT |
| 后端测试 | pytest | MIT |
| 审阅界面 | React、React DOM、Scheduler | MIT |
| 前端构建与类型 | Vite、@vitejs/plugin-react、@types/react、@types/react-dom | MIT |
| 类型检查 | TypeScript | Apache-2.0 |

Python 依赖范围见 [pyproject.toml](../pyproject.toml)，前端完整依赖树见 [package-lock.json](../ui/web/package-lock.json)。[第三方声明](../ui/web/public/THIRD_PARTY_NOTICES.txt)收录界面运行组件、Vite 核心辅助代码以及本次核对的 Python 包的许可文本，构建时自动复制到 `dist/`。分发构建产物时请一并保留。若另行打包 Python 环境或开发工具，请随包附上实际分发版本的许可与声明。

## 测试

```powershell
python scripts/test.py
```
