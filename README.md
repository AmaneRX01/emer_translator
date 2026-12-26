<p align="center">
  <img src="assets/emer-tech.png" width="136" height="136" alt="Emer">
</p>

<h1 align="center">emer_translator</h1>

[中文](#中文) · [English](#english) · [License](LICENSE) · [Third-party notices](ui/web/public/THIRD_PARTY_NOTICES.txt)

## 中文

**emer_translator 想解决游戏剧本和长篇叙事翻译中的三个难题：全篇的一致性、自然的本地化，以及译文的文笔。** 同一个角色跨越数章仍要有辨识度，称呼和语气又得随着关系的变化而改变。原文里一句客套话，放在争执之后，译成什么样才听得出疏远？即使每句都译得准确，连起来读，原作的节奏、意象和留白还在吗？

项目借鉴传统翻译团队的分工，让每个角色在**彼此独立的会话上下文**中工作。通读和统筹人员梳理剧情、人物关系和用语规则，译者据此独立起草。编辑拿到多份初稿后，以整个场景为单位重写，重新安排句子长短、段落和对白之间的停顿。审校再对照原文，检查语义和前后呼应。各角色通过共享资料和交付的稿件协作，无需继承彼此的聊天记录。

每个角色都有独立的工作目录（harness），配有当前阶段专用的 **Skill 和命令行工具**。这样设计有两个好处。

- **减少 Agent 越界操作。** Skill 说明该读什么、交什么，命令行工具按登记的角色和阶段校验操作。例如，核对原文的 Agent 可以检索台词，却不能用核对命令提交译稿。
- **利用已有的编程订阅。** 在工作目录中启动 Claude Code 或 Codex 即可执行任务。使用支持该工具的订阅账号登录后，可以在套餐额度内工作。emer_translator 本身不直接调用模型 API，也无需为它单独配置 API 密钥。

你可以在本地工作台对照译稿、裁决分歧、逐行定稿。原文、规则或上游译稿有变动时，工作台会标出受影响的台词，方便复核。

### 跑通第一个项目

需要 Python 3.11 或更高版本。以下命令从仓库根目录运行，使用[随附示例](examples/source)创建一个日译简中项目。只体验原文核对无需模型账号。

```sh
python -m pip install "PyYAML>=6"
python cli/emt.py source check examples/source
python cli/emt.py project init demo --source-language ja --target-language zh-Hans
python cli/emt.py source import demo examples/source
python cli/emt.py harness create demo inspection --id first
```

进入生成的核对目录，查看统计和第一段原文。示例里有一个剧情块、一位说话人和一句可译台词。

```sh
cd harnesses/demo/stage-1-inspection/harness-first
python inspect.py stats
python inspect.py block b1
```

也可以在这个目录启动 Claude Code 或 Codex，让它按生成的任务说明核对原文。后续阶段分别使用自己的工作目录。管理命令请在仓库根目录运行。

### 打开审阅界面

另开终端，从仓库根目录运行。需要 Node.js 22.12+ 和 npm。首次使用或前端更新后执行前两行，日常启动只需最后一行。

```sh
npm --prefix ui/web ci
npm --prefix ui/web run build
python ui/server/serve.py
```

打开 [本地工作台](http://127.0.0.1:8770)，选择 `demo` 查看原文。按 Ctrl+C 停止服务。

### 翻译自己的剧本

1. **准备输入。** 先从游戏中提取剧本，按 [输入规范](INPUT.md) 整理剧情块、说话人和逐行台词。将示例命令中的 `demo` 换成新项目名，替换源目录和语言代码。再次导入会按完整剧本比对，缺失的原文会被排除。
2. **统一译法。** 按[阶段指南](docs/stages/README.md)核对原文、通读剧情、整理规则并裁决分歧。可以按角色或剧情块设置[翻译指导](docs/guides.md)。
3. **试译和定稿。** 从少量剧情块开始，对照多份初译，重写后逐行复核。全部所需台词定稿且相关输入一致后，运行 `python cli/emt.py end export demo --out output/final.json` [导出译文](docs/stages/end.md)。Git 默认忽略仓库根目录下的 `output/`。

[使用与开发参考](docs/reference.md) · [完整文档](docs/README.md) · [数据与备份](docs/data-model.md)

### 参与和许可

欢迎提交 Issue 和 Pull Request。有帮助的话，请给项目点个 **Star**！提交问题时请使用可公开的最小样例。运行后端测试需安装 `pytest>=8`，然后执行 `python scripts/test.py`。

本项目采用 [Apache License 2.0](LICENSE)。[第三方组件](ui/web/public/THIRD_PARTY_NOTICES.txt)沿用各自的许可。

## English

**emer_translator tackles three challenges in translating game scripts and long-form fiction: consistency across the work, natural localization, and the quality of the prose.** A character should sound familiar chapters later, even as relationships change the way they address others. After an argument, how do you make a polite greeting sound distant? Even when every line is accurate, does the scene still carry the rhythm, imagery, and silences of the original?

The workflow follows the division of labor in a traditional translation team. **Each role works in a separate conversation with its own context.** Readers and coordinators map the plot, relationships, and terminology. Translators draft independently. An editor compares the drafts and rewrites each scene as a whole, shaping sentence length, paragraph breaks, and pauses in dialogue. Reviewers then check meaning and continuity against the original. The team shares reference material and drafts without passing along entire chat histories.

Each role gets a workspace (harness) with a **stage-specific Skill and command-line tools**. This has two benefits.

- **Keep agents within their roles.** The Skill describes what to read and deliver. The CLI checks operations against the registered role and stage. For example, an inspection agent can search dialogue but cannot submit a translation through the inspection command.
- **Use an existing coding subscription.** Start Claude Code or Codex in the workspace and sign in with an eligible subscription account to work within your plan’s allowance. emer_translator makes no direct model API calls and requires no separate API key.

Use the local workbench to compare drafts, resolve disagreements, and approve individual lines. When the source, a rule, or an earlier draft changes, the workbench flags affected lines for review.

### Try the sample

Use Python 3.11 or later. From the repository root, create a Japanese-to-Simplified-Chinese project with the [included sample](examples/source). You can inspect the script without a model account.

```sh
python -m pip install "PyYAML>=6"
python cli/emt.py source check examples/source
python cli/emt.py project init demo --source-language ja --target-language zh-Hans
python cli/emt.py source import demo examples/source
python cli/emt.py harness create demo inspection --id first
```

Enter the inspection workspace and read the first scene. Expect one block, one speaker, and one translatable line.

```sh
cd harnesses/demo/stage-1-inspection/harness-first
python inspect.py stats
python inspect.py block b1
```

You can also start Claude Code or Codex here and ask it to follow the generated inspection instructions. Each subsequent stage has its own workspace. Run project management commands from the repository root.

### Open the review UI

In a second terminal, start at the repository root with Node.js 22.12+ and npm. Run the first two commands on initial setup and after UI changes. For later sessions, run just the last command.

```sh
npm --prefix ui/web ci
npm --prefix ui/web run build
python ui/server/serve.py
```

Open the [local workbench](http://127.0.0.1:8770), select `demo`, and inspect the source. Press Ctrl+C to stop the server.

### Translate your own script

1. **Prepare the input.** Extract the script separately. Follow the [input specification](INPUT.md) to organize blocks, speakers, and dialogue as JSONL. Replace `demo`, the sample path, and the language codes in the commands above. Reimporting compares the entire script and excludes missing source entries.
2. **Agree on translation choices.** Follow the [stage guide](docs/stages/README.md) to inspect the source, read for context, establish rules, and resolve disagreements. Add [guidance](docs/guides.md) for individual roles or blocks.
3. **Review and export.** Compare drafts for a few scenes, revise them, and approve lines individually. Once all required lines are final and consistent with their inputs, run `python cli/emt.py end export demo --out output/final.json` to [export translations](docs/stages/end.md). Git ignores the repository's `output/` directory by default.

Further documentation is in Chinese. See the [command reference](docs/reference.md), [documentation index](docs/README.md), and [storage and backups](docs/data-model.md).

### Contributing and license

Issues and pull requests are welcome. If this project helps you, **give it a star**! Please use a minimal example that you can share publicly when reporting a bug. For backend tests, install `pytest>=8` and run `python scripts/test.py`.

Licensed under the [Apache License 2.0](LICENSE). [Third-party components](ui/web/public/THIRD_PARTY_NOTICES.txt) retain their own licenses.
