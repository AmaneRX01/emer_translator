# 当前终稿与导出

终稿是每句当前选中的 `final` 阶段产物，来自第七阶段的裁定或 `end set`。界面逐句显示“是否与相关输入一致”，保存修改立即生效。

```powershell
python cli/emt.py end show <项目> [--edition <版本>]
python cli/emt.py end check <项目> [--edition <版本>]
python cli/emt.py end set <项目> <行> --text "新译文" | --use <轨道> [--language <语言>]
python cli/emt.py end export <项目> --out <文件> [--edition <版本>]
```

`show`、`check`、`set`、`export` 可加 `--language <语言>`，缺省为项目默认目标语言。`set --use` 采用该轨道上本句的现有文字。

`show`、`check`、`export` 缺省只处理原作；`--edition <版本>` 改为处理第八阶段的一个改写版本，没有这个版本时报错（“没有改写版本 …”）。

`check` 只有在所选范围内每句都有与相关输入一致的终稿时才退出 0，否则退出 1。

修改和撤销保留操作历史；历史记录 ID 用于追踪，不用于判断是否一致。输入改变后恢复原值，可以恢复一致；无关路径新增信息不影响本句。

导出按当前剧情顺序输出 `[{id, target}]`，要求所需行都有与相关输入一致的终稿；排除的原文不进入当前导出。导出不会改变任何句子的状态。

主库、业务历史与外部文件的归属见 [数据模型](../data-model.md)。
