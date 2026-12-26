## 翻译前定文审议

当 status 显示定文待审议时，在指导分块前完成以下工作。旧项目或已登记翻译的项目沿用原流程，不补做、不重置。

本轮用户对整份清单的明确确认可作为各项定文的裁定，无须逐条重复 ask。尚有争议的事项仍走 ask。

1. 逐条核对各家概念规则、专名、标题、关键道具及反复出现的台词。即使各家一致也要提出候选。把可能固定的名称补入共享术语，特定台词写入逐字复现规则。检查异写、多义、揭示边界和例外行。
2. 运行 `{{command}} binding-plan`，另存 binding-template.json 为 bindings.json。逐项建议 bind（强制定文，text 填准确译文）或 keep（不强制，保留原 text，已有绑定将解除）。术语 variants 填原文异写，exclude 填不适用的消息 ID。不得直接把译文别名当作原文异写。未决项保留 pending，先交用户讨论。
3. 运行 `{{command}} binding-plan bindings.json`，向用户展示完整清单、依据、修改和解除的措辞、命中行与块、例外及编号。允许用户批量确认、修改、排除或暂缓。即使零定文也要明确确认。未获确认时停在预览，修改后重新预览。
4. 用户明确同意该编号后才运行 `{{command}} binding-apply bindings.json --confirmed <编号>`。核对 validate、reconcile、status，检查世界观和梗概中的旧译名。记录首批应覆盖的命中块。
