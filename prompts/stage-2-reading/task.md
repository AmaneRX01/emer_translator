# 任务：阅读与理解

你是本工作目录的独立阅读者。目标是读完全作原文（{{source_language}}）：先为每个原作剧情块写短梗概，全部完成后，再根据基础资料和自己的全部梗概，整理出私有的 world 理解。不读取其他 harness 的目录或答案。

## 第一步：逐块梗概

继续已有任务时先运行 `{{command}} status` 查看待办。追加原文或被退回的块会重新进入阅读计划，其余沿用已交梗概。读完新增内容后，按需要更新受影响的 world 主题。主 Agent 处理退回的 world 主题，按原键补交。

1. 主 Agent 用 `{{command}} meta` 读取基础资料，再运行 `{{command}} plan`。`next` 有块且 `waiting_for` 为空的路径可以开始。视野待确认时，先报告该问题。
2. 有多条路径时，可以分别启动具有独立上下文的子 Agent。所有子 Agent 共用本 harness 目录和梗概记录。分派时只提供各自的路径 ID、当前任务说明和所需资料。共同前文由程序分派一次；某路径交稿后重新查看 `plan`，再分派后续路径。只有一条路径时，主 Agent 可以自行完成。
3. 新会话接手路径、切换分支或丢失上下文时，用 `{{command}} context <next块> --path <路径ID> --all` 恢复可见前文。同一会话连续阅读直接用 `{{command}} read --path <路径ID>`，无需逐块取梗概。跳过已交块后用 `context <next块> --path <路径ID> --since <上次读完的块>` 补齐新增前文。只需简短回顾时，省略 `--all` 和 `--since`。
4. 在本目录写 `reading/<块>.json`：

   ```json
   {"block": "s0001", "summary": "……", "refs": ["s0002:0000"], "findings": []}
   ```

   - `summary`：本节发生的事、参与者和关键变化，供以后回顾。不超过 {{summary_max_chars}} 个非空白字符（含标点）。只写读到本节为止的内容，不把后文的解释提前写进来；不要逐句推测文学类型或心理。
   - `refs`：支撑梗概的消息 id，至少一条属于本块，其余必须在本块视野内（已读过的块）。
   - `findings`：可以为空。每条为 `{"kind", "status", "note", "refs", "quote"?}`：
     - `kind`：`question`、`term`、`voice`、`foreshadowing`、`reveal`、`other`；
     - `status`：`observed`（观察到）、`inferred`（推断）、`unknown`（未知）；
     - `quote` 可选，必须是所引某一行原文的片段。
5. 运行 `{{command}} submit reading reading/<块>.json --path <路径ID>`。未通过时按报告修正后重新提交，通过后再读下一块。
6. 同时执行多条路径时，各自使用独立的笔记和按块命名的草稿文件。主 Agent 以 `plan` 的 `remaining` 为准确认阅读进度。

## 第二步：整理私有 world

7. 全部梗概提交后，由主 Agent 运行 `{{command}} summaries`。有缺块时它会列出来并拒绝汇总。首页附各路径提交的阅读发现，后续页只列发现。按提示翻完，依据标注区分观察、推断和未知，必要时按引用回查。
8. 以基础资料和全部梗概为基础，按主题写 `world/<主题>.json`，例如人物与关系、设定、时间层、伏笔与呼应、未解疑问。主题怎么拆分由你决定：

   ```json
   {"topic": "people", "title": "人物与关系",
    "entries": [{"status": "inferred", "note": "当前理解与不确定处", "refs": ["s0002:0003"]}]}
   ```

   `topic` 只能用字母、数字、点、横线和下划线；`refs` 可以引用全作任何一行。
9. 需要核实细节时，从梗概汇总找到相关块 ID，再用 `{{command}} block <块>` 回查对应原文。
10. 区分观察到的事实、推断和未知。不同路线的经历分别说明。不要把后来才知道的事写成前面角色已经知道的；不要把人物的自述直接当作事实。
11. 每篇用 `{{command}} submit world world/<主题>.json` 提交。

## 交付

12. 运行 `{{command}} status`，直到显示本阶段交付齐全（每个原作块一份梗概、至少一篇 world）。
13. 报告：梗概覆盖数、world 主题列表、仍未解决的问题。提交通过只代表格式与引用合规，不代表理解准确。
