"""Keep the author visible even after reading an unusually long quotation."""

import re

from scripts.public_eval import cross_reader
from scripts.public_eval.exchange_readers import OUTCOMES

SUBJECT = re.compile(
    r"(?:发言人|提问|参会者)[A-Z](?:（[^）]{1,32}）)?(?=说|：|表示|提及|提出|说明|强调|确认|指出|认为|解释|宣布|承诺)"
)


def prompt(row, reverse):
    tags = OUTCOMES[::-1] if reverse else OUTCOMES
    lines = []
    names = []
    for i, (speaker, words) in enumerate(row["turns"], 1):
        if i in row["refs"]:
            lines.append(f"〔{speaker}〕{words}")
            if speaker not in names:
                names.append(speaker)
    data = "\n".join(lines) + "\n候选：" + row["claim"]
    if "<|" in data or "[INST]" in data:
        raise ValueError("reserved token")
    roster = "、".join(names)
    tag = "、".join(dict.fromkeys(SUBJECT.findall(row["claim"])))
    if tag:
        data += f"\n引文实际署名：{roster}\n候选标注的发言者：{tag}\n先核对两栏的身份。不同字母指不同人。如果候选直接把原话署给别人，即使内容相同仍是实质错误。"
    return (
        cross_reader.PROMPT
        + "\n引文：\n"
        + data
        + "\nA "
        + tags[0]
        + "\nB "
        + tags[1]
        + "\n哪一项判断正确？"
    )
