# CLI 代码结构

公开入口保持 `python cli/emt.py ...`，生成的阶段启动器调用 `emt.main.run_stage`。HTTP 写操作调用 `emt.commands.run`，与 CLI 共用业务实现。

| 包 | 职责 |
|---|---|
| `commands` | 按项目与导出、原文、文档、知识、改写（`adapt`）、循环、重写、翻译指导、标签、审核区、审核与终稿、翻译、harness 分发命令；入口仅组合各模块 |
| `validation` | 外部输入的结构与业务约束，以及用户主动发起的完整校验；公共字段、引用与 JSON 读取只有一份实现 |
| `database` | 项目连接、表结构、写事务与项目写锁（`project_lock`）、原文增量、译文和审核记录、依赖登记与复核任务（`dependencies`、`worklist`） |
| `consistency` | 实际输入选择、Merkle 内容哈希、写入后的失效标记与一致性结论（`status`）、单次操作的读取缓存 |
| `documents` | 背景资料、翻译指导与标签（guides.yaml）、管理配置、共享术语替换表（`term_table`）、prompt；文件对象不回写为数据库副本 |
| `knowledge` | 当前知识的可见性、私有成果汇集、去向对账、回声发现与搜索证据 |
| `workflows` | 翻译循环状态、计划分派（`plans`）、通读路径（`readers`），以及当前终稿的组装、检查与导出 |
| `stages` | 八个阶段及其角色的注册、可用命令、packet 和提交衔接（含指导分块 `guide_routing`、梗概比对 `synopsis`）；输入校验委托给 `validation` |

`serialization.py` 统一规范化 JSON、内容哈希（64 位 BLAKE2b）和记录时间；`translation_terms.py` 负责词表替换的呈现、派发回执与交稿还原；`paths.py` 管理安装与项目位置；`errors.py` 定义边界错误。审阅界面的服务端在 `ui/server/`（`api`、`workflow`、`finder` 全作检索、`serve`），写操作调用 `emt.commands.run`。

## 单次操作

每条 CLI 命令、harness 命令和界面请求作为一次操作运行（`consistency.inputs.operation`）：整个操作共用一份读取缓存，第一次读取一致性结论时处理一次失效标记（`consistency.status`）。操作内的提交、回滚和文件写入会清空读取缓存；写事务内的读取不使用、也不保存结论。

## 校验边界

- 原文首次导入先复制到暂存目录，再解析、校验一次，数据库使用同一份解析结果；失败保留项目原有内容。
- 同一句增量只校验受影响的块及引用关系，提交时在事务内比较内容 token。
- harness 提交时校验产物，保存校验结果。`gather` 使用已有准入结果和阶段完成情况，不重新运行所有提交校验器。
- `knowledge status` 和统筹 `status` 使用当前依赖一致性。全量格式与覆盖检查保留在显式 `knowledge check` / `validate` 命令。
- 数据库写入由写入后标记处理（见 [data-model.md](data-model.md)）。文件不做变化检测：用户文件每次读取当前内容；只有 `config/project.json`、`config/loop/translate.json`、`guides.yaml` 和 `config/rewrite/*.json` 在处理标记时比较内容哈希，它们选出的输入变化时丢弃全部结论。不为文件写操作制造空数据库事务。
- 原子事务、有效引用、并发冲突和依赖一致性仍由实际写入层负责。
