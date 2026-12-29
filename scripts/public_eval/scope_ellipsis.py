"""Private reader experiment. Resolve bounded, anaphoric replies; do not expose other facts."""

import re

from scripts.public_eval import cross_reader

TITLE = re.compile(
    r"^(?:请问|請問|想问一下|麻烦说一下)?([一-鿿]{3,22}?)"
    r"(?:由谁负责|由誰負責|谁来负责|哪一组负责|分给谁做|交给谁处理|归谁管|由谁跟进|谁牵头|谁来处理|誰來負責|交給誰處理|由誰跟進|如何安排|怎么安排|如何处理|怎么处理|进展如何|进度如何|进展怎么样|情况怎么样|是什么原因|原因是什么|有什么进展|有什么计划|進展如何|怎麼安排|為什麼)[？?]$"
)
SENSITIVE = re.compile(
    "已经|已經|完成|通过|是否|撤回|会不会|可否|如果|尚未|没有|批准|取消|"
    "计划由|由谁|誰|谁|何时|何時|已|尚|或|有无|有沒有|有沒|还需|推迟|達成|签订|签署|增加|减少|下降|下滑|涨价|增长|盈利|亏损|下周|上周|万|亿|多少|什么|为何|有哪些|不|承诺|负责|負責|宣布|确认|日期|时间|截止|期限|吗|嗎|是否|怎么|怎样|怎么样|同意|承接|安排给|先后|提出|提议|建议|落实|为何|要求|确定|于|为期|明年|本年|季度|日后|晚上|上午|下午|"
    "周[一二三四五六日天]|星期|昨天|明天|今天|昨晚|本月|今年|本季|下月|月底|员工|审批|必须|经营正常"
)
OPENING = re.compile(
    r"^(?:请问|請問)?(?:请介绍一下|请介绍下|能否介绍|能否谈谈|如何看待|如何评价|请介绍|如何理解|如何看|怎么看|谈谈|介绍一下|简述)([一-鿿]{3,22}?)(?:呢|的情况)?[？?]$"
)
NEUTRAL = re.compile(
    r"项目|方案|安排|市场|经营|情况|发展|行业|进度|产品|研发|战略|业务|管理|技术|计划|竞争|策略|服务|生产|成本|未来|方向|合作|供应|客户|标准|安全|趋势|预算"
)
ANAPHOR = re.compile(
    r"^(?:您好[，,！!])?(?:这项工作|这项任务|这个任务|这件事|这项|该项|上述工作|该任务|此事|该项目|本项目|这方面|这一点|这个问题|这主要|这是|這項工作|該任務|這項任務|這件事|該項目|此事)"
)


def resolve(row):
    turns = list(row["turns"])
    cited = set(row["refs"])
    used = []
    for j in sorted(cited):
        if j <= 1 or j > len(turns) or j - 1 in cited:
            continue
        who, text = turns[j - 1]
        asker, question = turns[j - 2]
        if not who or not asker or who == asker:
            continue
        found = TITLE.fullmatch(question.strip()) or OPENING.fullmatch(question.strip())
        if not found:
            continue
        topic = found[1].removesuffix("目前").removesuffix("的")
        if not ANAPHOR.match(text) and not NEUTRAL.search(topic):
            continue
        if SENSITIVE.search(topic) or topic in text or "<|" in topic:
            continue
        if any(key and key in topic for key, _ in turns):
            continue
        turns[j - 1] = [who, "（承接的话题为“" + topic + "”）" + text]
        used.append((j - 1, j))
    return row | {"turns": turns}, used


def prompt(row, reverse):
    return cross_reader.prompt(resolve(row)[0], reverse)
