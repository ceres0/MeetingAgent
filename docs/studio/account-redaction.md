# 正文里的 @账号也要检查

另见 1.34.1 的[独立姓名式标题保护](heading-privacy.md)。

## 使用与更新

使用 1.31.1 及之后的版本。在模型预览选择替换发言人及常见联系方式，或在导出中选“另存为遮盖副本”。最终分享前仍要通读预览，补充项目名、姓名或敏感短语。**已经下载或分享的旧副本不会跟着更新**。有需要时请重新生成。未开启遮盖的文件和普通复制保留原话。修改工作台不会撤回已发出的资料。

起初会迹会遮盖识别出的发言人、联系方式、项目附加词和链接。协作纪要里的单独账号有时只在正文中出现，未登记为任何发言人。后续改动分两轮。

- 识别常见英文账号、部分中文写法、全角前缀和聊天系统标记。避免从提及推断身份，也不把账号当作可自动还原的姓名。检查问题、待核对草稿、按原文连续切段的正文以及另存副本。链接与邮箱仍各有自己的替换规则。
- 单独找出同一份材料中重复出现的英文账号名。在当前处理范围内，对 4 到 64 个字符的部分非纯数字账号做忽略大小写的边界匹配。没有账号标记的下一场会议不会沿用这张表。短词、特殊符号、跨独立来源的片段、混合文字及其他平台的账号格式仍可能漏掉。同名普通词可能被多遮盖。不能据此保证所有敏感材料都可对外发布。

## 两次核对

使用与[历史简报](brief-history.md)相同的 870 份去重 SCS 日期记录。按工作组区分 505 份开发和 365 份复核材料，已有早期任务使用过这批记录。原文件中排除网址本身和常见邮箱后，取以 @ 引出的英文账号式标记。相同文件中同一标记只计一次，跨文件可以重复。6,720 是文件与标记的配对数，不一定是人名，更不是人数。

| 输出中的已知显式账号 | 开发组，原始 3,348 | 复核组，原始 3,372 |
| --- | ---: | ---: |
| 本机计算的模型材料 | 3,333 → 0 | 3,289 → 0 |
| TXT | 3,333 → 0 | 3,289 → 0 |
| JSON | 3,333 → 0 | 3,289 → 0 |
| Markdown | 266 → 0 | 218 → 0 |

模型材料一列直接检查遮盖后的发言行，未发送任何模型请求。完整转写与只列部分会议要点的 Markdown 覆盖范围不同，数字不应相加或作为格式间的风险排名。另有本地请求替身检查问题、草稿、模型分段输入与展示内容一致。合成测试还覆盖 VTT 字幕、日历、任务标题、会后笔记和章节。

删除显式账号后，另在同一批遮盖预览中检查不带前缀、至少 4 个字符的英文词。第一轮仍能在 27 份开发材料匹配到 36 次，16 份复核材料匹配到 29 次。按同一输入补查后这些匹配均为 0。这部分是发现问题后的同组回放，无法从字面判断每个同名词是否真的指某个人。

[预先记录与限制](field-validation/marked-plan.md) · [两组及各次计数](field-validation/account-redaction.json)

## 复现

无原始文稿时运行 `python -m scripts.public_eval.account_report` 校验配对条件和数字。重新测试时按 [SCS 资料说明](brief-history.md#复现与数据边界)准备固定提交，使用全新的研究目录。应用代码取公开版本历史中的下列三个快照。仅输出计数与来源指纹。

```bash
set -e
trial=$(mktemp -d)
for pair in baseline:a88798e accounts:bbedcf9 handlefinal:fc3deca; do
  label=${pair%:*}
  revision=${pair#*:}
  mkdir -p "$trial/$label"
  git archive "$revision" src | tar -x -C "$trial/$label"
  export PYTHONPATH="$trial/$label/src"
  .venv/bin/python -m scripts.public_eval.handwritten "$label" both
  if [ "$label" != baseline ]; then
    .venv/bin/python -m scripts.public_eval.handle_repeats "$label"
  fi
done
unset PYTHONPATH
.venv/bin/python -m scripts.public_eval.account_report --write
.venv/bin/python -m pytest -q tests/studio/test_disclosure.py
```
