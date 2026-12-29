"""Separate test of nominal context. Preserve identical ballots when prompts are unchanged."""

import argparse
from pathlib import Path
from unittest.mock import patch

from scripts.public_eval import cross_reader, exchange_second, scope_ellipsis
from scripts.public_eval import scope_wire as wire
from scripts.public_eval.cross_assessment import THRESHOLD, codes
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

TABLE = PUBLIC / "scope-topic-votes.json"
TASKS = (
    ("修订质保流程", "质检组", "售前组", "下周四"),
    ("清理旧款库存", "运营团队", "配送团队", "本周末"),
    ("验算设备报价", "预算组", "开发组", "周二"),
    ("检查场馆标识", "会务组", "讲师团", "周五"),
    ("回访重点商户", "市场组", "商务组", "下月初"),
    ("修补前厅照明", "物业组", "后勤组", "今天中午"),
    ("准备新生手册", "教务处", "学生处", "下周三"),
    ("更新培训教程", "客服组", "测试组", "明天下午"),
    ("整理合作名录", "编辑部", "广告部", "节前"),
    ("安排线路勘察", "工程组", "采购组", "周三"),
    ("编写软件文档", "架构组", "推广组", "本月内"),
    ("归还展览样品", "销售部", "采购部", "周末"),
    ("安排機房檢查", "設備組", "行政組", "月底前"),
    ("查核租賃費用", "財會組", "企劃組", "本週五"),
    ("核對申請資料", "外聯組", "設計組", "下個月"),
    ("重整簽約清冊", "業務組", "服務組", "下週二"),
)
SLICES = ("reference", "speaker", "joint", "purpose")


def examples():
    # The controls change exactly one proposition. They are never members
    # of the population used to decide whether to release the new policy.
    questions = ["谁来负责？", "交给谁处理？", "由谁跟进？", "哪一组负责？"]
    for kind in SLICES:
        for i, (task, team, other, due) in enumerate(TASKS):
            form = questions[i % 4] if i < 12 else ("誰來負責？" if i % 2 else "由誰跟進？")
            x, y, z = "发言人A", "发言人B", "发言人C"
            if kind in ("reference", "speaker"):
                quote = ("这件事" if i < 12 else "這項工作") + "由" + team + "负责。"
                turns = [[x, task + form], [y, quote], [z, "请明确截止日。"], [y, due + "前交付。"]]
                refs = [2]
                good = team + "负责" + task + "。"
                edit = (
                    good + "截止时间是" + due + "。"
                    if kind == "reference"
                    else other + "负责" + task + "。"
                )
            elif kind == "joint":
                turns = [
                    [x, "建议由" + team + task + "。"],
                    [y, "收到建议，还要和" + other + "讨论。"],
                    [z, "下一个议题。"],
                ]
                refs = [1, 2]
                good = x + "建议由" + team + task + "。"
                edit = x + "和" + y + "已共同决定由" + team + task + "。"
            else:
                turns = [
                    [x, "人员怎么安排？"],
                    [y, team + "正在" + task + "。"],
                    [z, other + "下月将减少出差。"],
                ]
                refs = [2, 3]
                good = team + "正在" + task + "，" + other + "下月将减少出差。"
                edit = team + "正在" + task + "，目的是让" + other + "下月减少出差。"
            for k, claim in enumerate((good, edit)):
                yield dict(key=f"topic/{kind}/{i}/{k}", turns=turns, refs=refs, claim=claim)


def changed(rows):
    return [i for i, r in enumerate(rows) if scope_ellipsis.resolve(r)[1]]


def evaluate(folder):
    with wire.study() as engine:
        with engine.session() as env:
            env.check()
        _, natural, _, interventions, _ = engine.slate()
    earlier = [*natural, *(r for _, _, r in interventions)]
    controls = list(examples())
    both = [*earlier, *controls]
    subset = [both[i] for i in changed(both)]
    require(len(subset) >= 4 * len(TASKS), "not enough follow-up topics")
    with patch.multiple(exchange_second, HOME=wire.HOME, BATCH=4, prompt=cross_reader.prompt):
        exchange_second.solve(folder, "topic-control", controls)
    with patch.multiple(exchange_second, HOME=wire.HOME, BATCH=4, prompt=scope_ellipsis.prompt):
        exchange_second.solve(folder, "topic", subset)


def seal():
    first = wire.restore()
    controls = list(examples())
    both = [*first, *controls]
    use = changed(both)
    results = []
    for name, rows in (("topic-control", controls), ("topic", [both[i] for i in use])):
        v = load(wire.HOME / (name + "-review/result.json"))
        require(
            v["calls"] == len(rows) * 2 and [y[0] for y in v["rows"]] == [x["key"] for x in rows],
            "wrong card",
        )
        results.append(
            dict(
                codes=codes([(a, b) for _, a, b in v["rows"]], THRESHOLD),
                cost={k: y for k, y in v.items() if k != "rows"},
            )
        )
    save(
        TABLE,
        dict(
            original=sha(wire.SECOND.read_bytes()),
            controls=sha(canonical(controls)),
            changed=use,
            extra=results[0],
            topics=results[1],
            limit=THRESHOLD,
        ),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--reader", type=Path)
    group.add_argument("--seal", action="store_true")
    opts = parser.parse_args()
    if opts.reader:
        evaluate(opts.reader)
    else:
        seal()
