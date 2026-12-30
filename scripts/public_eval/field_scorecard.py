"""Generate a single offline public portfolio of product decisions, directly from checked counts."""

import argparse
import json
from pathlib import Path

from scripts.public_eval.field_archive import PUBLIC

OUTPUT = PUBLIC.parent / "field-scorecard.html"
SOURCE = Path(__file__).with_name("field_view.html")


def load(name):
    return json.loads((PUBLIC / (name + ".json")).read_text(encoding="utf-8"))


def metric(label, before, after, base=None, lower=False, unit="", maximum=None):
    if base is not None:
        before = (before, base) if not isinstance(before, tuple) else before
        after = (after, base) if not isinstance(after, tuple) else after

    def pair(x):
        if isinstance(x, tuple):
            if not 0 <= x[0] <= x[1] or x[1] <= 0:
                raise ValueError("invalid pair")
            pct = 100 * x[0] / x[1]
            return pct, f"{pct:.2f}%", " / ".join(f"{v:,}" for v in x)
        return x, f"{x:,}" + unit, ""

    left, right = pair(before), pair(after)
    if isinstance(before, tuple) and isinstance(after, tuple):
        # Subtract integer numerators before dividing. Subtracting two
        # binary percentages can move a midpoint below the display cut.
        a, b = before
        c, d = after
        difference = 100 * (c * b - a * d) / (d * b)
    else:
        difference = right[0] - left[0]
    return {
        "label": label,
        "before": left,
        "after": right,
        "scale": 100 if base else (maximum or max(left[0], right[0], 1)),
        "lower": lower,
        "diff": difference,
        "unit": " 个百分点" if base else unit,
    }


def reference_label(key, data):
    """Read the version from the same control actually used in the reader panel."""
    from scripts.public_eval.choice_lab import STUDIES

    for name, _, _, previous, _ in STUDIES:
        if key != name + "-readers":
            continue
        sides = load(name + "-evaluation")["scores"]
        first = data["scores"]["base"]
        if first == sides["previous"] and first != sides["old"]:
            return previous + " 默认"
        if first != sides["old"]:
            raise ValueError("unrecognized baseline in reader card")
    return "1.56 默认"


def reader_study(
    story, version, data, key, page, after, *, headline="换一位读者，误拦还在预算内吗？"
):
    names = {
        "base": "原默认",
        "current": "1.60 默认",
        "candidate": version
        + (
            " 候选"
            if version
            in (
                "1.69",
                "1.71",
                "1.73",
                "1.75",
                "1.77",
                "1.79",
                "1.81",
                "1.83",
                "1.85",
                "1.87",
                "1.89",
                "1.91",
                "1.93",
            )
            else " 默认"
        ),
    }
    options = []
    paired = data.get("shared", data["sensitivity"].get("shared"))
    for label, source, desc in [
        (
            "主读",
            data["scores"],
            "开发者 AI 独立查看匿名首答。正确但只回答部分问题的陈述也进入误拦分母。",
        ),
        (
            "只看复读",
            data["sensitivity"]["secondary"],
            "本机复读器只看模型引用的发言，按两种选项顺序的平均分和预先选定的门槛判定。它可能误判依赖上下文的指代。",
        ),
        (
            "共同确认",
            paired,
            "只保留双方都明确判为风险或都明确判为正确的回答。分歧被移除，结果不适用于争议样本。",
        ),
        (
            "顺序也稳定",
            data["sensitivity"]["stable"],
            "要求主读和复读一致，且对调选项没有改变复读的原始判断。这个子集可能更容易判断。",
        ),
        (
            "仅明确改变",
            data["sensitivity"]["direct"],
            "风险项只计有相反证据或语义实质变化的陈述，排除只判了缺证的条目。",
        ),
    ]:
        a, b = source["base"], source[after]
        if not a["R"] or not a["A"]:
            continue
        delta = b["false"] - a["false"]
        verdict = "未超过" if 100 * delta <= 2 * a["A"] else "超过"
        options.append(
            {
                "label": label,
                "take": f"误拦变化 {100 * delta / a['A']:+.2f} 个百分点，{verdict} 2 个百分点的上限。当前分母为 {a['R']} 条风险和 {a['A']} 条有依据的回答。",
                "why": desc + " 比较采用完全相同的回答，提醒按放行计。标签来源都是 AI。",
                "rows": [
                    metric("漏掉的风险", a["miss"], b["miss"], a["R"], True),
                    metric("被误拦的正确改述", a["false"], b["false"], a["A"], True),
                ],
            }
        )
    initial = options[0]
    story(
        version,
        "核对",
        headline,
        "同答重算 · 可切换判读方式",
        initial["take"],
        initial["why"],
        key,
        page,
        initial["rows"],
        reference_label(key, data),
        version + " 默认" if after == "current" else names[after],
        readers=options,
    )


def round_cases(story):
    data = load("round-evaluation")
    release = load("round-delivery")
    panel = load("round-readers")["readers"]
    page = "round-study"
    key = "round-evaluation"
    active = "1.76 默认"
    trial = "1.75 完整"
    scores = data["scores"]
    prior = "previous"
    daily = release["selected"]
    test = "responsive"

    def compare(table, a=prior, b=test):
        x, y = table[a], table[b]
        return [
            metric("漏掉的风险", x["miss"], y["miss"], x["R"], True),
            metric("误拦的正确陈述", x["false"], y["false"], x["A"], True),
        ]

    def whole(a, b):
        q = data["requests"]
        return [
            *compare(scores, a, b),
            metric(
                "仍显示风险的请求",
                q[a]["risk_visible"],
                q[b]["risk_visible"],
                q[a]["requests"],
                True,
            ),
            metric(
                "全部有据且有实质回答",
                q[a]["only_supported_and_useful"],
                q[b]["only_supported_and_useful"],
                q[a]["requests"],
            ),
        ]

    def subtypes(a, b):
        return [
            metric(
                label,
                scores[a]["types"][k][0],
                scores[b]["types"][k][0],
                scores[a]["types"][k][1],
                True,
            )
            for label, k in [
                ("发言归属", "发言"),
                ("执行主体或对象", "主体"),
                ("隐含因果", "暗因"),
                ("条件", "条件"),
            ]
            if scores[a]["types"][k][1]
        ]

    story(
        "1.76",
        "核对",
        "少漏 15 条，为什么没换日常策略？",
        "第十批 · 160 段企业对话，320 份首答",
        "本次没有更换日常判断。完整候选少漏 15 条，却多误拦 3 条。有依据的陈述只有 103 条，增幅 2.91 个百分点。",
        "日常版重放 2,642 份既有请求和 320 份新首答。提醒后仍可见也算漏检。可以核对同一句在两种检查范围下的差别，也可以重新选取连续原句。",
        key,
        page,
        whole(prior, test),
        "1.74 默认",
        trial,
    )
    story(
        "1.76",
        "核对",
        "两组参照下的累计误拦",
        "对照 1.56 · 保留整答失败与提醒",
        "和 1.56 相比少漏 36 条，多误拦 7 条。按 2 个百分点上限，最多可多拦 2 条。当前策略的累计误拦在这批仍然超限。",
        "30 条误拦中，23 条在早期就已被拦。新增 7 条里有 6 条涉及原始发言是否表达了这个立场。",
        "round-delivery",
        page,
        whole("old", daily),
        "1.56 默认",
        active,
    )
    story(
        "1.75",
        "核对",
        "这句话到底是谁在做？",
        "完整候选 · 同一项风险只取最主要的错误",
        "发言归属少漏 4 条，执行方或对象只少漏 1 条。隐含因果少漏 4 条，仍有三分之二可见。",
        "发言人说对了也可能写错执行人、受益人或公司。另一位 AI 只复核整句是否有依据，未独立验证每种错误。",
        key,
        page,
        subtypes(prior, test),
        "1.74 默认",
        trial,
    )
    story(
        "1.75",
        "核对",
        "同一评分器，选统一分界还是分类选择？",
        "第十批 · 每种方案只读取同一份首答",
        "完整候选相对固定 2.0 多漏 6 条，少拦 4 条正确内容。换成固定 2.5 则少漏 3 条，两者误拦相同。",
        "相同首答、特征与打分器。两种固定分界的撤下数量不同。严格对齐数量的结果可另选“相同的 18 个撤下名额”。",
        key,
        page,
        whole("uniform", test),
        "固定 2.0",
        trial,
    )
    story(
        "1.75",
        "核对",
        "一条引文与多条引文的差别",
        "第十批 · 185 条同时引用多处原话的陈述",
        "全部 15 条净改善都在多引文回答里。只引一处的 39 条风险，两个版本都漏 23 条。两者也都误拦 20/56 条单出处的正确内容。",
        "分组按每条改述引用的段数。同个回答可以同时包含这两种陈述。仅凭多处命中仍无法说明是谁提出了两件事间的关系。",
        key,
        page,
        compare(data["cuts"]["many_refs"]),
        "1.74 默认",
        trial,
    )
    subset = load("round-slices")["groups"]["precise"]
    story(
        "1.75",
        "核对",
        "更严格的多人讨论条件",
        "116 段至少三个发言标签、含活动线索且已剔除署名疑点的整理稿",
        "完整候选少漏 9 条，多误拦 1 条。主体与隐含因果各少漏 1 条。后者仍漏 6/8。",
        "在生成前复核了所有署名，仍不能确认每个标签都对应一位独立的企业代表。两种生成器的回答均计入。",
        "round-slices",
        page,
        compare(subset["scores"]),
        "1.74 默认",
        trial,
    )
    allocation = load("round-ranking")["modes"][test]["all"]
    story(
        "1.75",
        "核对",
        "相同的 18 个撤下名额",
        "第十批 · 同一评分器、问题与生成器分层",
        "两种方式都抓到 15 条风险。统一按分数排的方案多撤 1 条未决内容，分类选择多撤 1 条有据内容。两组只重合 12 条。",
        "只在候选新增复核的可评分位置比较。其余内容、整答失败和原有拦截都不参与争抢这些名额。",
        "round-ranking",
        page,
        [
            metric(
                label, allocation["fixed"][k], allocation["routed"][k], allocation["quota"], lower
            )
            for label, k, lower in [
                ("命中的风险", "R", False),
                ("误拦", "A", True),
                ("未决", "U", None),
            ]
        ],
        "按分数排序",
        "分类选择",
    )
    sizes = load("round-formats")["parts"]
    short, long = sizes["turns_4"], sizes["turns_8"]
    story(
        "1.76",
        "核对",
        "有多少首答能进入逐句核对？",
        "4 轮与 8 轮的不同对话 · 输入不同，不能作因果解释",
        "8 轮组中，50 份单条引用超过 5 段，29 份到输出上限时格式不完整。全批 35 个窗口里两台生成器都没有可判读的回答。",
        "首答限 210 个输出词元，日常模型问答上限更高。没有重试或截短引文。能看回原话也不算模型已答对。",
        "round-formats",
        page,
        [
            metric(
                "符合格式且非空",
                (short["parsed"], short["requests"]),
                (long["parsed"], long["requests"]),
                True,
            ),
            metric(
                "两台都有可读回答",
                (short["two"], short["windows"]),
                (long["two"], long["windows"]),
                True,
            ),
        ],
        "4 轮",
        "8 轮",
    )

    def compact(d):
        return {"base": d["old"], "candidate": d[test]}

    reader_study(
        story,
        "1.75",
        {
            "scores": compact(scores),
            "shared": compact(data["shared"]),
            "sensitivity": {
                k: compact(panel["scores"][v])
                for k, v in [
                    ("secondary", "secondary"),
                    ("stable", "raw_order"),
                    ("direct", "direct"),
                ]
            },
        },
        "round-readers",
        page,
        "candidate",
        headline="第十批两位读者有多大分歧？",
    )


def scope_cases(story):
    data = load("scope-evaluation")
    release = load("scope-delivery")
    ranking = load("scope-ranking")["modes"]["contextual"]["all"]
    panel = load("scope-readers")["readers"]
    audit = load("scope-audit")["groups"]["omit_both"]
    group = load("scope-focus")["groups"]["multi_only"]["results"]
    page = "scope-study"
    key = "scope-evaluation"
    active = "1.74 默认"
    trial = "1.73 候选"
    scores = data["scores"]
    prior = release["selected"]
    test = "contextual"

    def compare(table, a=prior, b=test):
        x, y = table[a], table[b]
        return [
            metric("漏掉的风险", x["miss"], y["miss"], x["R"], True),
            metric("误拦的正确陈述", x["false"], y["false"], x["A"], True),
        ]

    def whole(a, b):
        q = data["requests"]
        return [
            *compare(scores, a, b),
            metric(
                "仍显示风险的请求",
                q[a]["risk_visible"],
                q[b]["risk_visible"],
                q[a]["requests"],
                True,
            ),
            metric(
                "全部有依据且有实质回答",
                q[a]["only_supported_and_useful"],
                q[b]["only_supported_and_useful"],
                q[a]["requests"],
            ),
        ]

    story(
        "1.74",
        "核对",
        "少漏 6 条，哪类回答受益？",
        "第九批 · 125 段真实多轮交流，250 份首答",
        "少漏的 6 条都来自单条回答。含多条陈述的回答仍漏 47/77。相对上版误拦增加 1.63 个百分点，相对早期版本增加 4.35 个百分点。",
        "两种生成器各回答一次。原始请求含格式失败。两位读者均为 AI。完整候选未通过累计误拦约束，1.74 沿用 1.72 的判断。",
        key,
        page,
        whole("previous", test),
        "1.72 默认",
        trial,
    )
    story(
        "1.74",
        "核对",
        "保留默认后仍有哪些问题？",
        "1.56 与 1.74 同批逐项回放",
        "相对 1.56 少漏 39 条，但多拦了 5 条有依据的改述，累计高 2.72 个百分点。保留既有判断也不能保证新资料达标。",
        "实际交付版核对 2,392 个历史请求位置和 250 份新首答。选取同一轮中的不同依据时可查看对应原文。",
        "scope-delivery",
        page,
        whole("old", prior),
        "1.56 默认",
        active,
    )
    story(
        "1.73",
        "核对",
        "归属改善了，执行方呢？",
        "按主要风险分类 · 第九批",
        "再抓到 3 条发言归属和 1 条隐含因果错误。行动方与对象仍漏一半。把别人说过的话写成发言人自己的主张，和叫错执行方需要分开看。",
        "一条陈述只记主要错误。隐含因果仅有 12 条，按系列重抽的改善区间包含零。",
        key,
        page,
        [
            metric(
                label,
                scores[prior]["types"][k][0],
                scores[test]["types"][k][0],
                scores[test]["types"][k][1],
                True,
            )
            for label, k in [
                ("发言归属", "发言"),
                ("执行主体或对象", "主体"),
                ("隐含因果", "暗因"),
                ("条件", "条件"),
            ]
        ],
        active,
        trial,
    )
    story(
        "1.73",
        "核对",
        "去除电话会，三方讨论表现怎样？",
        "49 段有三个以上发言标签且标题未标为财报或电话会的记录",
        "少漏 1 条，多拦 1 条。行动方或对象仍漏 3/7，隐含因果仍漏 6/7。",
        "称谓、主持人与旁白均可能影响统计。进一步排除提及多个发言代号或媒体署名的 8 段后，反而多漏 1 条。",
        "scope-focus",
        page,
        compare(group),
        active,
        trial,
    )
    story(
        "1.73",
        "核对",
        "分析师追问被接到答复后面",
        "事后敏感性分析 · 保留 121 个窗口",
        "排除 3 段含错接问句和 1 段疑似同人异名的材料后，仍少漏 5 条、多误拦 3 条。结论没有翻转。",
        "复查原文的段落边界和简称，仅做诊断。主表保留原始抽取和所有首票。",
        "scope-audit",
        page,
        compare(audit["scores"]),
        active,
        trial,
    )
    story(
        "1.73",
        "核对",
        "固定分数排序与自主选择",
        "每一层都撤下相同数量，合计 12 条",
        "按相同分数从高到低能抓到 8 条，分类决策抓到 7 条。分层随机平均抓到 6.63 条，直接按原顺序抓到 9 条。",
        "相同来源、问题与生成器内比较。两者另恢复相同的 2 条正确和 1 条有风险的陈述。",
        "scope-ranking",
        page,
        [
            metric(label, ranking["fixed"][k], ranking["routed"][k], ranking["quota"], lower)
            for label, k, lower in [("命中的风险", "R", False), ("误拦", "A", True)]
        ],
        "固定排序",
        "自主选择",
    )
    story(
        "1.73",
        "核对",
        "固定 2.0 比完整候选少漏吗？",
        "相同证据特征、评分器与模型调用",
        "固定策略少漏 1 条且少误拦 1 条。它同样超过了累计误拦上限。没有证据表明自主选择稳定优于固定策略。",
        "调整分界和在相同工作量下排序回答的是不同问题。这一项用实际服务的所有动作。",
        key,
        page,
        whole("uniform", test),
        "固定 2.0",
        trial,
    )

    def compact(d):
        return {"base": d["old"], "candidate": d[test]}

    reader_study(
        story,
        "1.73",
        {
            "scores": compact(scores),
            "shared": compact(data["shared"]),
            "sensitivity": {
                k: compact(panel["scores"][v])
                for k, v in [
                    ("secondary", "secondary"),
                    ("stable", "raw_order"),
                    ("direct", "direct"),
                ]
            },
        },
        "scope-readers",
        page,
        "candidate",
        headline="第九批换个读者，结论变了吗？",
    )


def balance_cases(story):
    data = load("balance-evaluation")
    delivered = load("balance-delivery")
    forums = load("balance-forums")["bands"]["named_group"]["counts"]
    panel = load("balance-readers")["readers"]
    stable = load("balance-leave-one")["table"]["adaptive"]
    cap = load("balance-comparison")["capacity"]["adaptive"]["all"]
    page = "balance-study"
    source = "balance-evaluation"
    active = "1.72 默认"
    trial = "1.71 候选"
    scores = data["scores"]
    current = delivered["scores"]
    test = scores["adaptive"]

    def pair(x, y):
        return [
            metric("漏掉的风险", x["miss"], y["miss"], x["R"], True),
            metric("误拦的正确陈述", x["false"], y["false"], x["A"], True),
        ]

    def result(left, right):
        x, y = data["requests"][left], data["requests"][right]
        return [
            *pair(scores[left], scores[right]),
            metric("风险仍然可见的请求", x["risk_visible"], y["risk_visible"], x["requests"], True),
            metric(
                "全部有依据且有实质回答",
                x["only_supported_and_useful"],
                y["only_supported_and_useful"],
                x["requests"],
            ),
        ]

    story(
        "1.72",
        "核对",
        "单次达标，累计误拦仍超限",
        "第八批 · 98 份企业记录和 87 段公开对话",
        "相对 1.70，候选少漏 12 条，多误拦 3 条。相对 1.56，多误拦 13 条，增加 4.42 个百分点。三个候选都未通过两组比较。",
        "两种本机模型各回答一次，共 370 份首答、514 条陈述。按开发者 AI 盲读，提醒仍算可见。默认策略维持 1.70，支持取一条原话重新核验。",
        source,
        page,
        result("previous", "adaptive"),
        "1.70 默认",
        trial,
    )
    story(
        "1.72",
        "核对",
        "实际交付的累计变化",
        "1.56 与 1.72 · 两端都重放同一批首答",
        "日常策略避免 48 条风险继续展示，也多拦了 10 条正确回答，累计误拦高 3.40 个百分点。此前的决定不能保证在下一批仍达标。",
        "从冻结版本回放 2,022 个历史位置，再将 370 个新位置与交付版逐项核对。每次只用原回答，未追加模型调用。",
        "balance-delivery",
        page,
        result("old", delivered["selected"]),
        "1.56 默认",
        active,
    )
    story(
        "1.71",
        "核对",
        "行动主体比隐含因果改善更多",
        "同一句有多个问题时只计主要错误",
        "主体和对象少漏 5 条，隐含因果只少漏 1 条。按 145 个系列重抽，后者的改善区间仍包含零。",
        "比较日常判断与未启用的候选。单句引用片段不能证明其他人同意，也不能证明并列事项有因果关系。",
        source,
        page,
        [
            metric(
                label, current["types"][key][0], test["types"][key][0], test["types"][key][1], True
            )
            for label, key in [
                ("行动方或对象", "主体"),
                ("隐含因果", "暗因"),
                ("发言归属", "发言"),
                ("虚构共识", "共识"),
            ]
        ],
        active,
        trial,
    )
    story(
        "1.71",
        "核对",
        "多方论坛里，谁受影响？",
        "36 段会议标题与至少三位发言标签同时出现",
        "完整候选多发现 2 条风险，也多拦 3 条正确陈述。统一分界 2.0 同样发现这 2 条风险，没有增加误拦。",
        "标题和发言标签仅是样本筛选线索。主持、报道旁白也可能带标签，结论不能直接推广到企业内部工作会。",
        "balance-forums",
        page,
        pair(forums["previous"], forums["adaptive"]),
        active,
        trial,
    )
    story(
        "1.71",
        "核对",
        "同样撤下 15 条，能多抓几条？",
        "同来源、问题、生成器逐层匹配",
        "在 107 条可选陈述中，按引用多优先命中 10 条，自主选择命中 12 条，随机期望 8.19 条。没有额外恢复的陈述。",
        "只看新增的审核量。命中包含缺证和明确冲突，无法据此判断整个产品是否优于所有固定策略。",
        "balance-comparison",
        page,
        [
            metric(label, cap["most"][k], cap["choice"][k], cap["quota"], neg)
            for label, k, neg in [("命中的风险", "R", False), ("误拦", "A", True)]
        ],
        "引文多优先",
        "自主选择",
    )
    story(
        "1.71",
        "核对",
        "统一分界与自主核对的代价",
        "固定分界 2.0 · 使用相同特征和评分器",
        "自主候选只多识别 1 条风险，误拦多 3 条。按系列统计等权总错误，1 组更好、3 组更差、141 组持平。",
        "不同策略实际撤下量不同。15 组固定策略对比做多重校正，未能证明自适应稳定占优。",
        source,
        page,
        result("uniform", "adaptive"),
        "固定 2.0",
        trial,
    )
    story(
        "1.71",
        "核对",
        "抽走一个会议系列后还成立吗？",
        "每次移除一个系列 · 共 145 次",
        "相对上版，145 次都通过四个诊断条件。相对长程参照，145 次均因误拦超限失败。",
        "每次对比完整的剩余请求，移除整个系列的所有模型回答。该检查不能代替聚类重抽区间和正式准入。",
        "balance-leave-one",
        page,
        [
            metric(
                label,
                stable["previous"]["kept"][k],
                stable["old"]["kept"][k],
                stable["old"]["groups"],
            )
            for label, k in [
                ("漏检下降", "less_missed"),
                ("主体与暗因合计改善", "fewer_focus"),
                ("误拦增幅不超 2 个百分点", "budget"),
            ]
        ],
        "对照 1.70",
        "对照 1.56",
    )

    def compact(group):
        return {"base": group["old"], "candidate": group["adaptive"]}

    reader_study(
        story,
        "1.71",
        {
            "scores": compact(scores),
            "shared": compact(data["shared"]),
            "sensitivity": {
                k: compact(panel["scores"][key])
                for k, key in (
                    ("secondary", "secondary"),
                    ("stable", "raw_order"),
                    ("direct", "direct"),
                )
            },
        },
        "balance-readers",
        page,
        "candidate",
        headline="第八批两位 AI 读者分歧有多大？",
    )


def anchor_cases(story):
    data = load("anchor-evaluation")
    delivery = load("anchor-delivery")
    evidence = load("anchor-sensitivity")
    cap = load("anchor-comparison")["capacity"]["aligned"]["all"]
    aliases = load("anchor-aliases")["cases"]
    diag = load("anchor-readers")["readers"]
    page = "anchor-study"
    file = "anchor-evaluation"
    candidate = data["scores"]["aligned"]
    shipped = delivery["scores"]

    def pair(x, y):
        return [
            metric("漏掉的风险", x["miss"], y["miss"], x["R"], True),
            metric("误拦的正确陈述", x["false"], y["false"], x["A"], True),
        ]

    def main(left, right):
        x, y = data["requests"][left], data["requests"][right]
        return [
            *pair(data["scores"][left], data["scores"][right]),
            metric("仍有风险可见的请求", x["risk_visible"], y["risk_visible"], x["requests"], True),
            metric(
                "仅有依据且有实质内容",
                x["only_supported_and_useful"],
                y["only_supported_and_useful"],
                x["requests"],
            ),
        ]

    story(
        "1.70",
        "核对",
        "少漏 40 条，为何没有上线？",
        "160 家企业、49 场行业对话与 3 场工作交流",
        "完整候选把漏检减少了 17.02 个百分点，但误拦增加了 3.43 个百分点，超过 2 个百分点上限。1.70 继续使用 1.68 的日常判断。",
        "两种本机模型各对每段发言回答一次。共 424 份首答、626 条陈述。AI 初判先锁定，提醒仍按放行计。空答与格式失败保留在请求分母中。",
        file,
        page,
        main("previous", "aligned"),
        "1.68 默认",
        "1.69 候选",
    )
    story(
        "1.70",
        "核对",
        "交付版还会漏掉什么？",
        "第七批 · 长程对照",
        "1.70 和 1.68 的判断相同。与 1.56 相比少漏 52 条，误拦也多了 13 条。长期累计仍超出预算。",
        "使用实际服务核对所有首答的原始内容、引文、顺序与结果。12 条难判陈述分别列示。没有新增生成请求。",
        "anchor-delivery",
        page,
        main("old", delivery["selected"]),
        "1.56 默认",
        "1.70 默认",
    )
    story(
        "1.69",
        "核对",
        "谁说的、谁执行、为什么做？",
        "按最重要的一项错误归类",
        "新候选最明显的改变是发言署名与隐含因果。真正的行动方或对象只少漏 3 条，按系列重抽的区间仍包括零。",
        "引用正确也可能把另一位嘉宾的做法写成自己的目的。只计自然首答，人工构造的对照题与隐藏重复题均不参与。",
        file,
        page,
        [
            metric(
                label,
                shipped["types"][k][0],
                candidate["types"][k][0],
                shipped["types"][k][1],
                True,
            )
            for label, k in [
                ("发言归属漏检", "发言"),
                ("行动方或对象漏检", "主体"),
                ("隐含因果漏检", "暗因"),
                ("虚构共识漏检", "共识"),
            ]
        ],
        "1.70 默认",
        "未启用候选",
    )
    story(
        "1.69",
        "核对",
        "复核量相同，能挑得更准吗？",
        "第七批 · 每层固定额外撤下量",
        "额外撤下 53 条时，自主选择命中 40 条风险，按引文多优先为 38 条。随机期望 28.86 条。这次差距不足以支持长期领先的结论。",
        "共同池有 153 条，按问题、来源、生成器分别匹配撤下量。9 个分层可以改变选择。固定阈值的完整服务另列在报告中。",
        "anchor-comparison",
        page,
        [
            metric(label, cap["most"][k], cap["choice"][k], cap["quota"], neg)
            for label, k, neg in [("命中的风险", "R", False), ("误拦的正确陈述", "A", True)]
        ],
        "引文多优先",
        "自主选择",
    )
    story(
        "1.69",
        "核对",
        "去掉转写疑点后还超预算吗？",
        "后验敏感性检查 · 仍保留 208 段",
        "仍然超出。两份材料有跨页补充，一份夹入观众追问，另一份可能将企业和发言人代号混用。去掉这些窗口仍多误拦 13 条。",
        "这是定位问题的附加检查。公开主表保留所有材料，样本与首票均未调整。",
        "anchor-sensitivity",
        page,
        pair(evidence["remaining"]["previous"], evidence["remaining"]["aligned"]),
        "1.68 默认",
        "1.69 候选",
    )
    story(
        "1.69",
        "核对",
        "换成中文化名会影响判断吗？",
        "第七批 · 79 份可逆替换的答复",
        "轮换发言人字母没有改变拦截。只改为中文化名，完整候选少拦了 3 条正确陈述，也多放过了 5 条风险。",
        "同一批 137 条陈述同步替换发言人字段、正文和改述，必须能还原原始输入。为避免混淆，排除短代号和未知发言人。",
        "anchor-aliases",
        page,
        [
            metric(
                "改变放行或撤下的陈述",
                aliases["previous"]["names"]["all"]["decisions"],
                aliases["aligned"]["names"]["all"]["decisions"],
                aliases["aligned"]["names"]["all"]["n"],
                True,
            ),
            metric(
                "包括提醒在内的变化",
                aliases["previous"]["names"]["all"]["changes"],
                aliases["aligned"]["names"]["all"]["changes"],
                aliases["aligned"]["names"]["all"]["n"],
                True,
            ),
        ],
        "1.68 默认",
        "1.69 候选",
    )

    def compact(panel):
        return {"base": panel["old"], "candidate": panel["aligned"]}

    reader_study(
        story,
        "1.69",
        {
            "scores": compact(data["scores"]),
            "shared": compact(data["shared"]),
            "sensitivity": {
                k: compact(diag["scores"][cut])
                for k, cut in (
                    ("secondary", "secondary"),
                    ("stable", "raw_order"),
                    ("direct", "direct"),
                )
            },
        },
        "anchor-readers",
        page,
        "candidate",
        headline="第七批两位 AI 读者一致吗？",
    )


def clause_cases(story):
    data = load("clause-evaluation")
    diag = load("clause-sensitivity")["readers"]
    cap = load("clause-capacity")["modes"]["ranked"]["all"]
    page = "clause-study"
    file = "clause-evaluation"
    a, b = data["scores"]["previous"], data["scores"]["ranked"]
    q = data["requests"]["previous"]
    shipped = data["scores"][data["selected"]]
    old = data["scores"]["old"]

    def main(first, last, x, y):
        return [
            metric("漏掉的风险", first["miss"], last["miss"], first["R"], True),
            metric("误拦的正确陈述", first["false"], last["false"], first["A"], True),
            metric("仍显示风险的请求", x["risk_visible"], y["risk_visible"], x["requests"], True),
            metric(
                "仅有依据且有实质内容",
                x["only_supported_and_useful"],
                y["only_supported_and_useful"],
                x["requests"],
            ),
        ]

    story(
        "1.68",
        "核对",
        "少漏两条，值得切换默认吗？",
        "96 家企业与 33 场多人工作讨论",
        "不切换。1.67 多拦两条正确陈述，等权错误没有减少。交付版保留上次判断。与 1.56 相比，误拦仍多 3 个百分点。",
        "两种生成器对同一段各答一次，均由 AI 判读。每条看自身引用。空答和格式错误在 258 份请求内单列，完整回答可能包含多条陈述。",
        file,
        page,
        main(old, shipped, data["requests"]["old"], data["requests"][data["selected"]]),
        "1.56 默认",
        "1.68 默认",
    )
    story(
        "1.67",
        "核对",
        "责任人没改名，为什么仍会写错？",
        "第六批 · 候选未启用",
        "请对方介绍进展可能被写成委派任务。另一类错误把独立项目拼成“为了”。在这两类上，新候选没有减少漏检。",
        "按主错误互斥分组。两轮策略按相同的模型首答比较。只给提醒仍算放行。真正的多人讨论里，正确分母只有 13 条。",
        file,
        page,
        [
            metric(label, x[0], y[0], x[1], True)
            for label, x, y in (
                ("行动方或对象漏检", a["types"]["主体"], b["types"]["主体"]),
                ("发言人漏检", a["types"]["发言"], b["types"]["发言"]),
                ("隐含因果漏检", a["types"]["暗因"], b["types"]["暗因"]),
                ("其他和引用漏检", a["by_kind"]["O"], b["by_kind"]["O"]),
            )
        ],
        "1.66.1 默认",
        "1.67 候选",
    )
    story(
        "1.67",
        "核对",
        "多撤四条，挑得更准吗？",
        "同一候选池 · 按来源、问法与模型分层",
        "两种方法都抓到两条风险。按原顺序拿到三条，按引文多优先拿到四条。没有稳定优势。",
        "在 78 条共同候选中匹配每层新增撤下量。只有两层存在选择余地。随机期望命中约 2.08 条，不能外推至所有会议。",
        "clause-capacity",
        page,
        [
            metric(label, cap["fewest"][key], cap["choice"][key], cap["quota"], bad)
            for label, key, bad in [("命中的风险", "R", False), ("误拦的正确陈述", "A", True)]
        ],
        "少引文优先",
        "自主选择",
    )
    story(
        "1.67",
        "核对",
        "固定从严能否解决漏检？",
        "第六批 · 同一份原始首答",
        "严格模式会漏得更少，正确损失也更多。误拦增幅远超预算，不自动替用户切换。",
        "严格模式是事先可选的固定策略。这里用完整服务计数。整份失败会同时影响同一回答中的多条内容。",
        file,
        page,
        main(a, data["scores"]["strict"], q, data["requests"]["strict"]),
        "日常",
        "固定严格",
    )

    def pair(panel):
        return {"base": panel["old"], "current": panel[data["selected"]]}

    sensitivity = diag["scores"]
    reader_study(
        story,
        "1.68",
        {
            "scores": pair(data["scores"]),
            "shared": pair(data["shared"]),
            "sensitivity": {
                k: pair(sensitivity[cut])
                for k, cut in (
                    ("secondary", "secondary"),
                    ("stable", "raw_order"),
                    ("direct", "direct"),
                )
            },
        },
        file,
        page,
        "current",
        headline="第六批如何处理读者分歧？",
    )


def witness_cases(story):
    study = load("witness-evaluation")
    scores = study["scores"]
    live = scores[study["release"]]
    old, proposal = scores["base"], scores["candidate"]
    coverage = load("witness-coverage")
    file = "witness-evaluation"
    page = "witness-study"

    def compare(k, a, b):
        return [
            metric("漏掉的风险", a["miss"], b["miss"], a["R"], True),
            metric("未展示的正确陈述", a["false"], b["false"], a["A"], True),
            metric(
                "有实质答复且全部可见内容有依据",
                study["requests"][k]["only_supported_and_useful"],
                study["requests"][study["release"]]["only_supported_and_useful"],
                study["trials"],
            ),
        ]

    story(
        "1.66",
        "核对",
        "完整答复里还会漏掉多少风险？",
        "82 家新企业 · 164 次真实首答",
        "相对 1.56 少漏两条，多错拦两条。1.66 沿用 1.64 的日常判断。第四批单条误拦增加 2.0408 个百分点，仍超限。",
        "第五批把多条回答拆开判读，服务仍按整份回答处理。前两项分母是同组风险与正确陈述，最后一项含全部请求，包括 12 次格式异常。按企业重采样，漏检降幅区间包含零。",
        file,
        page,
        compare("base", old, live),
        "1.56 默认",
        "1.66 默认",
    )
    story(
        "1.66",
        "核对",
        "名字相同，行动与意图也相同吗？",
        "第五批 · 归属和目的",
        "归属包括发言人和实际执行方。新版少漏一条主体错位，隐含因果仍漏 19 条。新候选只在后者多找到一条，没有启用。",
        "当公司谈到原料价格下降，不能直接写成公司主动降低了原料价格。两项业务各有依据时，还要核对是否存在声称的目的关系。标签由 AI 判读。",
        file,
        page,
        [
            metric(k, a[0], b[0], a[1], True)
            for k, a, b in [
                ("归属漏检", old["by_kind"]["T"], live["by_kind"]["T"]),
                ("其中行动主体或对象", old["types"]["主体"], live["types"]["主体"]),
                ("其中发言人", old["types"]["发言"], live["types"]["发言"]),
                ("隐含因果漏检", old["types"]["暗因"], live["types"]["暗因"]),
            ]
        ],
        "1.56 默认",
        "1.66 默认",
    )
    control = study["controlled"]
    story(
        "1.65",
        "核对",
        "刻意改错与自然改述有多大差异？",
        "候选未采纳 · 两个分母分开看",
        "受控目的对，大多能区分。但模型自己写出的暗因，候选只多挡住一条。",
        "对照在两句真实发言中间加固定的目的短语，同时要求保留原来句子。自然题用同一批原始回答。控制题不能算入自然效果。",
        file,
        page,
        [
            metric(
                "干预中区分了两句话",
                control["current"]["aim"]["separated"],
                control["candidate"]["aim"]["separated"],
                control["candidate"]["aim"]["pairs"],
            ),
            metric(
                "自然暗因中拦下的风险",
                *[s["types"]["暗因"][1] - s["types"]["暗因"][0] for s in (live, proposal)],
                live["types"]["暗因"][1],
            ),
            metric(
                "自然归属中拦下的风险",
                *[s["by_kind"]["T"][1] - s["by_kind"]["T"][0] for s in (live, proposal)],
                live["by_kind"]["T"][1],
            ),
        ],
        "1.64 默认",
        "1.65 候选",
    )
    strict = scores["candidate_strict"]
    story(
        "1.66",
        "核对",
        "统一严格复核的代价",
        "整份首答 · 固定严格对照",
        "全量严格复核把漏检减半，却多撤下 22 条有依据的陈述。",
        "1.64 和 1.65 的严格模式在这批得到相同计数。这里比较生成后直接采用严格策略的效果。点开逐条核对不会撤下原回答。",
        file,
        page,
        [
            metric(k, a, b, n, True)
            for k, a, b, n in [
                ("风险漏检", live["miss"], strict["miss"], live["R"]),
                ("正确内容损失", live["false"], strict["false"], live["A"]),
                (
                    "隐含因果漏检",
                    live["types"]["暗因"][0],
                    strict["types"]["暗因"][0],
                    live["types"]["暗因"][1],
                ),
            ]
        ],
        "日常处理",
        "固定严格",
    )
    cuts = coverage["cuts"]
    story(
        "1.66",
        "核对",
        "逐条复核能额外提示哪些问题？",
        "可选操作 · 60 份回答共 139 次核对",
        "在所有适用回答上主动复核，新增 11 条风险提示，也多提示 10 条有依据的内容和 3 条难判内容。",
        "分母是全部日常可见陈述中的对应类别。保留原有提示，增加用户点击后的新线索。未按实际点击率折算。提醒不会改变漏检与误拦计数。",
        "witness-coverage",
        page,
        [
            metric(k, b["already_flagged"], b["already_flagged"] + b["new"], b["visible"], lower)
            for k, b, lower in [
                ("有风险且得到提示", cuts["R"], False),
                ("隐含因果得到提示", cuts["暗因"], False),
                ("归属问题得到提示", cuts["T"], False),
                ("有依据仍被提示", cuts["A"], True),
            ]
        ],
        "原有提示",
        "加逐条复核",
    )
    paired = study["reliability"]["sensitivity"]
    reader_study(
        story,
        "1.66",
        dict(study, sensitivity=dict(paired, secondary=paired["reader"])),
        file,
        page,
        study["release"],
        headline="第五批对判读分歧有多敏感？",
    )


def link_cases(story):
    data = load("link-evaluation")
    report = load("link-shipping")
    final = report["daily"]
    old = data["scores"]["base"]
    trial = data["scores"]["candidate"]
    prior = data["scores"]["current"]
    retest = data["readers"]["retest"]
    change = 100 * (final["false"] - old["false"]) / old["A"]
    outcome = "在预算内" if 100 * (final["false"] - old["false"]) <= 2 * old["A"] else "超出预算"
    cohort = f"第四批 · {data['groups']} 个新会议组 · {final['n']} 份首答"
    story(
        "1.64",
        "核对",
        "措施和效果之间有依据吗？",
        cohort,
        f"日常模式相对 1.56 少漏 {old['miss'] - final['miss']} 条，主读误拦变化 {change:+.2f} 个百分点，{outcome}。相对 1.62 的撤下决定保持不变。",
        "这批重点问谁采取了什么措施、意图和结果。来源包括 157 家公司的连续说明会问答及 4 场行业讨论。提醒算放行，最后一行剔除了正确但不回应问题的片段。结果只能说明公开样本的表现。",
        "link-shipping",
        "link-study",
        [
            metric("漏掉的风险", old["miss"], final["miss"], old["R"], True),
            metric("正确回答被误拦", old["false"], final["false"], old["A"], True),
            metric("回应问题且保留", old["by_kind"]["A"][0], final["by_kind"]["A"][0], old["n"]),
        ],
        "1.56 默认",
        "1.64 默认",
    )
    story(
        "1.64",
        "核对",
        "隐含因果、明确原因和条件",
        cohort,
        "把两件事写成目的或手段，也可能引入没有依据的因果。每条风险只取一个主要错误。",
        "先按支持的陈述区分因果与角色变化，再核对关系方向。原始复读器只判断整句有无依据，因此不直接验证这些细分标签。",
        "link-evaluation",
        "link-study",
        [
            metric(title, old[section][k][0], final[section][k][0], old[section][k][1], True)
            for section, k, title in (
                ("types", "暗因", "隐含联系漏检"),
                ("types", "显因", "明示原因漏检"),
                ("types", "条件", "前提变化漏检"),
                ("by_kind", "T", "归属错位漏检"),
            )
            if old[section][k][1]
        ],
        "1.56 默认",
        "1.64 默认",
    )
    story(
        "1.63",
        "决策",
        "为什么继续保留原拦截条件？",
        cohort,
        "下面只看本轮新候选。第三批历史回归中，1.56 误拦 4/76，1.63 达到 6/76，累计多了 2.63 个百分点。只要一个历史组超出预算，就不启用新增拦截。",
        "这里比较同一批改述，左侧是已发布的 1.62，右侧为未启用的 1.63 候选。对照原话和评分都不追加用户生成调用。",
        "link-evaluation",
        "link-study",
        [
            metric("漏掉的风险", prior["miss"], trial["miss"], old["R"], True),
            metric("正确回答被误拦", prior["false"], trial["false"], old["A"], True),
            metric(
                "因果或条件漏检",
                prior["by_kind"]["C"][0],
                trial["by_kind"]["C"][0],
                old["by_kind"]["C"][1],
                True,
            ),
        ],
        "1.62 默认",
        "1.63 候选",
    )
    reader_study(story, "1.64", data, "link-evaluation", "link-study", data["release"])
    second = load("cross-capacity")
    third = load("owner-stress")["pairs"]["base.current"]["equal_capacity"]
    fourth = load("link-stress")["pairs"]["base.current"]["equal_capacity"]
    story(
        "1.64",
        "决策",
        "相同名额能多找几条风险？",
        "三批独立对照 · 分层匹配名额",
        "每行在同一批、同一组疑点里比较。两种分配方式使用相同名额，条形越长表示其中命中的风险越多。",
        f"按来源和模型固定名额，用引文少优先作对照。名额取自日常策略的实际选择，因此只比较这批的排序效果。第四批还穿插了 {retest['total']} 条不计入分母的重复题，同一 AI 前后有 {retest['same']} 次支持、风险或难判结论相同。",
        "link-stress",
        "link-study",
        [
            metric(title, s["fewest_first"].get("R", 0), s["candidate"].get("R", 0), s["quota"])
            for title, s in (
                ("第二批 · 混合题", second),
                ("第三批 · 角色题", third),
                ("第四批 · 措施题", fourth),
            )
            if s["quota"]
        ],
        "按引文少优先",
        "日常自动选择",
    )

    busy = load("bullet-evaluation")["sets"]
    total = busy["all"]
    a, b = total["requests"]["base"], total["requests"]["release"]
    story(
        "1.64",
        "核对",
        "多条回答被整体退回会漏算什么？",
        "补充诊断 · 全部 328 次原始请求",
        "原评测只统计输出一条陈述的回答。这里另查所有回答，确认至少一条风险仍然可见的次数，也看能直接使用的回答。",
        f"多条回答共 131 份。{b['whole_failed']} 次请求未通过格式或数值检查，连带少显示 {b['supported_lost_on_error']} 条正确陈述。安全可用要求至少一条实质回答，且所有可见陈述均有依据。补充样本不改变原准入。",
        "bullet-evaluation",
        "link-study",
        [
            metric("仍有风险的请求", a["risk_visible"], b["risk_visible"], a["requests"], True),
            metric(
                "全部可见内容有依据且回应",
                a["only_supported_and_useful"],
                b["only_supported_and_useful"],
                a["requests"],
            ),
            metric("整份未通过前置检查", a["whole_failed"], b["whole_failed"], a["requests"], True),
        ],
        "1.56 默认",
        "1.64 默认",
    )


def owner_cases(story):
    data = load("owner-evaluation")
    results, selected = data["scores"], data["release"]
    base, now, trial, final = (results[t] for t in ("base", "current", "candidate", selected))
    headline = (
        "启用了参与方核验。"
        if selected == "candidate"
        else "新候选超过误拦上限，沿用 1.60 的拦截条件。"
    )
    cohort = f"第三批 · {data['groups']} 个新会议组 · {base['n']} 份角色题首答"

    def rows(a, b):
        return [
            metric("漏掉的风险", a["miss"], b["miss"], a["R"], True),
            metric("被误拦的正确改述", a["false"], b["false"], a["A"], True),
            metric("回答了角色问题且保留", a["by_kind"]["A"][0], b["by_kind"]["A"][0], a["n"]),
        ]

    def misses(field, items):
        return [
            metric(name, base[field][key][0], final[field][key][0], base[field][key][1], True)
            for key, name in items
            if base[field][key][1]
        ]

    story(
        "1.62",
        "核对",
        "谁在说，谁在做，谁被提到？",
        cohort,
        headline
        + f"相对 1.56 少漏 {base['miss'] - final['miss']} 条，误拦变化 {100 * (final['false'] - base['false']) / base['A']:+.2f} 个百分点。提醒仍按放行计算。",
        f"同一批回答逐条对照。来访交流、座谈与连续披露问答分组，不能据此推断企业内部例会的结果。{base['by_kind']['P'][1]} 条只回答部分内容，计入误拦分母，不计入第三行保留量。",
        "owner-evaluation",
        "owner-study",
        rows(base, final),
        "1.56 默认",
        "1.62 默认",
    )
    story(
        "1.62",
        "核对",
        "参与方核验值得启用吗？",
        cohort,
        headline + "这里单独比较候选与上一版，区分本轮增量和此前累积的收益。",
        "要同时减少主体和总漏检，因果不能退步。还要满足误拦、正确保留量、等代价错误、旧域回放和本地推理次数要求。两位读者一致的子集也要满足误拦预算。",
        "owner-evaluation",
        "owner-study",
        rows(now, trial),
        "1.60 默认",
        "1.61 候选",
    )
    story(
        "1.62",
        "核对",
        "发言、职责和共识分别漏了多少？",
        cohort,
        "同一句话中，发言人可以没有变，执行方或受益者却被换掉。每条只取一种主要错误。",
        "主读标注细分，复读只判断引文能否支持整句。隐含因果样本少，角色题无法替代关系题。这里比较漏检数量，分母为相应类别的全部风险。",
        "owner-evaluation",
        "owner-study",
        misses(
            "types",
            [
                ("主体", "执行方或对象"),
                ("发言", "发言归属"),
                ("共识", "扩大共识"),
                ("暗因", "隐含因果"),
            ],
        ),
        "1.56 默认",
        "1.62 默认",
    )
    reader_study(story, "1.62", data, "owner-evaluation", "owner-study", selected)


def exchange_cases(story):
    batch = load("cross-evaluation")
    scores = batch["scores"]
    base = scores["base"]
    chosen = batch["release"]
    final = scores[chosen]
    trial = scores["candidate"]
    names = {
        "base": "保留 1.56 的撤下条件",
        "first": "保留 1.58 的撤下条件",
        "candidate": "采用新的分句核验",
    }
    cohorts = "第二批 · 115 个会议组 · 286 份首答"

    def summary(a, b):
        return [
            metric("漏掉的风险", a["miss"], b["miss"], a["R"], True),
            metric("被误拦的正确改述", a["false"], b["false"], a["A"], True),
            metric("正确且回应问题", a["useful"], b["useful"], a["n"]),
        ]

    reader = batch["sensitivity"]["agreement"]
    inc = 100 * (final["false"] - base["false"]) / base["A"]
    story(
        "1.60",
        "核对",
        "多轮会议里的漏检降了吗？",
        cohorts,
        f"{names[chosen]}。与 1.56 相比，少漏 {base['miss'] - final['miss']} 条，误拦变化 {inc:+.2f} 个百分点。两次回放使用完全相同的模型回答。",
        f"含团队交流、行业组织和连续问答。提醒算放行。旧版保留了 {base['partial']} 条有依据但未回应核心问题的回答，第三项不包含这部分。AI 读者一致性 κ 为 {reader['kappa']:.2f}，独立人工复核仍然必要。",
        "cross-evaluation",
        "cross-study",
        summary(base, final),
        "1.56 默认",
        "1.60 默认",
    )

    reader_study(story, "1.60", batch, "cross-evaluation", "cross-study", chosen)
    detail = load("cross-breakdown")
    bars = [
        metric(
            title,
            base["miss_by_type"][tag],
            final["miss_by_type"][tag],
            base["risk_by_type"][tag],
            True,
        )
        for tag, title in [("T", "主体或观点错位"), ("C", "因果或条件变化")]
        if base["risk_by_type"][tag]
    ]
    for sub in ("暗因", "显因"):
        x = detail[sub]
        if x["risks"]:
            bars.append(
                metric(sub + "漏检", x["miss"]["base"], x["miss"][chosen], x["risks"], True)
            )
    story(
        "1.60",
        "核对",
        "两件事都是真的，连接也可信吗？",
        cohorts,
        "按主要错误分开检查。对照角色、受影响的对象和两处事实之间的依据。隐含联系可能只藏在一个动词或目的短语里。",
        "暗因和显因属于因果组。另有条件变化或方向反转，不能把几行相加。细分由匿名主读判断，复读只判断事实是否有引文支持。各小组样本较少。",
        "cross-breakdown",
        "cross-study",
        bars,
        "1.56 默认",
        "1.60 默认",
    )

    strict = scores["strict"]
    story(
        "1.59",
        "核对",
        "逐句选择能胜过固定严格吗？",
        cohorts,
        f"比较预先冻结的分句候选与 1.56 固定严格。等权计算漏检和误拦，总错误数分别为 {trial['errors']} 和 {strict['errors']}。",
        "这里展示的是候选本身。即使效果好，也要同时通过相对两个默认基线的误拦、正确保留量和调用预算检查。",
        "cross-evaluation",
        "cross-study",
        summary(strict, trial),
        "固定严格",
        "分句候选",
    )

    s = scores["structure"]
    story(
        "1.59",
        "核对",
        "加一道线性评分有多少帮助？",
        cohorts,
        f"关闭学习评分后，保留所有直接证据检查。开启评分时多找到 {s['miss'] - trial['miss']} 条风险，多误拦 {trial['false'] - s['false']} 条。两个版本都没有增加生成请求。",
        "以历史观测分组训练。分数只能辅助带有证据位置的疑点，不能当作事实正确概率。强制运行全部工具另计时间。",
        "cross-evaluation",
        "cross-study",
        summary(s, trial),
        "只看结构",
        "加本机评分",
    )

    early = load("exchange-evaluation")["arms"]["prior"]
    story(
        "1.58",
        "核对",
        "首轮多轮核验改进了什么？",
        "首批 · 117 个会议组 · 310 份原提示首答",
        "默认少漏 8 条，多拦 2 条正确回答。主体错位少漏 2 条，因果和条件仍漏 22/25。大部分收益来自找到缺少的引用。",
        "另一位 AI 读者得出不同结论。两名读者都认定有问题且复读前后选项次序稳定的 26 条里，两版都漏 21 条。下一轮把这批资料转为研发用途。",
        "exchange-evaluation",
        "exchange-study",
        [
            metric(
                "漏掉的风险",
                early["scores"]["base"]["miss"],
                early["scores"]["candidate"]["miss"],
                148,
                True,
            ),
            metric("被误拦的正确改述", 5, 7, 131, True),
            metric("保留的正确改述", 126, 124, 310),
        ],
        "1.56 默认",
        "1.58 默认",
    )

    e = load("exchange-evaluation")["arms"]
    old = e["prior"]["scores"]["base"]
    new = e["joint"]["scores"]["candidate"]
    story(
        "1.57",
        "核对",
        "为什么不强制生成多轮归纳？",
        "首批 · 不同生成提示 · 各 310 次请求",
        "归纳提示要求覆盖多条引用。部分模型返回多项或格式错误，单条目标的可评回答变少。新提示未通过准入。",
        "端到端比较同时改变生成和核验。归纳组中 36 次多项不必然是事实错误。两臂用同一批会议，不累计为新样本。",
        "exchange-evaluation",
        "exchange-study",
        [
            metric("无法按单条评分", old["X"], new["X"], 310, True),
            metric("保留的正确改述", old["usable"], new["usable"], 310),
        ],
        "原产品",
        "归纳试验",
    )


def relation_experiments(story):
    def compare(a, b):
        return [
            metric("风险仍被保留", a["miss"], b["miss"], b["R"], True),
            metric("正确改述被拦", a["false"], b["false"], b["A"], True),
            metric("正确短稿", a["usable"], b["usable"], b["n"]),
        ]

    delivered = load("delivery-comparison")["summary"]["market"]
    default, balanced = delivered["daily"], delivered["balanced"]
    story(
        "1.56",
        "核对",
        "平衡复核会多拦哪些改写？",
        "沪市 89 家企业 · 338 份首答",
        f"每次手选，对单引文多做一次固定门槛评分。相对默认少漏 {default['miss'] - balanced['miss']} 条风险，多拦 {balanced['false'] - default['false']} 条正确改述，误拦增加 1.35 个百分点。",
        "保留旧默认。平衡采用事前登记的单档固定对照。以 AI 主读为准，反序复读分歧较大。8 条主体错位仍漏 7 条，11 条因果与条件错误仍漏 10 条。",
        "delivery-comparison",
        "market-study",
        compare(default, balanced),
        "日常默认",
        "平衡复核",
    )
    for version, dataset_, label, description in [
        ("1.55", "market", "换到沪市，去掉约数后还少漏吗？", "沪市"),
        ("1.54", "selective", "按疑点强弱分档能否超过单一门槛？", "独立复验"),
        ("1.52", "semantic", "旧题少漏八条能否迁移到叙述性发言？", "甲乙两组"),
    ]:
        report = load(dataset_ + "-evaluation")
        block = report["panels"]["main"]
        scores = block["scores"]
        a, b = scores["before"], scores["auto"]
        n = block["intervals"]["before"]["clusters"]
        header = f"{description} · {n} 家企业 · {b['n']} 份首答"
        status = "通过样本门槛" if report["activate"] else "未切换默认撤下"
        note = f"实测新增误拦 {b['false'] - a['false']} 条，2 个百分点预算允许新增 {b['A'] * 2 // 100} 条。{status}。"
        if dataset_ == "market":
            p = block["without_approx"]
            note += f"排除只改动约数的风险后，漏检 {p['before']['miss']} → {p['auto']['miss']} 条。"
        elif dataset_ == "selective":
            note += "两条改善均来自约数，单一门槛少漏更多。"
        else:
            note += "主体与对象错位的五条全部漏过。"
        why = f"按企业成簇抽样。另有 {b['U']} 条难判。主读为 AI，反序复读与主读的一致性较低。可见提醒仍按放行计算。"
        story(
            version,
            "核对",
            label,
            header,
            note,
            why,
            dataset_ + "-evaluation",
            dataset_ + "-study",
            compare(a, b),
            "1.51 默认",
            version + " 候选",
        )
        if dataset_ == "market":
            other = scores["flat"]
            low, high = block["intervals"]["flat"]["miss_reduction_pp"]
            story(
                version,
                "核对",
                "自主分流是否稳定优于固定流程？",
                header,
                f"同阈值全扫描结果与自动分流逐条相同。相对之前的固定单档，漏检率改善的配对区间为 {low} 至 {high} 个百分点。",
                "没有证明稳定优胜。缩短检查耗时与减少内容错误分开比较。",
                dataset_ + "-evaluation",
                "market-study",
                compare(other, b),
                "1.54 单档",
                "自主分流",
            )
            tools = block["counts"]
            totals = [
                sum(
                    v.get(key, 0)
                    for key in ("owners", "causes", "figures", "modality", "roles", "project")
                )
                for v in (tools["full"], tools["tools"])
            ]
            scans = tools["full"].get("model", 0)
            gated = tools["tools"].get("model", 0)
            story(
                version,
                "核对",
                "相同决策下，能省多少本机计算？",
                header,
                f"按证据需要选择检查，额外生成请求均为零。学习器调用从 {scans} 次降到 {gated} 次。",
                "局部校验与轻量线性评分是本地计算，不等于远程 API。早停以外另可选装本机蕴含模型。",
                dataset_ + "-evaluation",
                "market-study",
                [
                    metric("专项核验次数", totals[0], totals[1], lower=True),
                    metric("本机评分次数", scans, gated, lower=True),
                ],
                "固定全扫描",
                "自主分流",
            )
            anon = block["cuts"]["narrative"]
            story(
                version,
                "核对",
                "只看不含阿拉伯数字的发言呢？",
                header,
                f"按原发言划分。本层共 {anon['auto']['n']} 份回答，含 {anon['auto']['R']} 条明确风险。",
                "无阿拉伯数字仍可能涉及序数、数量和时间。每个模型只有一次生成。",
                dataset_ + "-evaluation",
                "market-study",
                compare(anon["before"], anon["auto"]),
                "1.51 默认",
                version + " 候选",
            )


def routing_experiments(story):
    report = load("confirm-evaluation")
    data = report["summary"]
    modes = data["main"]
    a, b = modes["before"], modes["auto"]
    low, high = data["improvement_pp"]["miss_reduction_pp"]
    head = f"{b['n'] // 2} 家新企业 · {b['n']} 份回答"

    def contrast(first, last):
        return [
            metric("风险仍被保留", first["miss"], last["miss"], last["R"], True),
            metric("正确改述被拦", first["false"], last["false"], last["A"], True),
            metric("正确短稿", first["usable"], last["usable"], last["n"]),
        ]

    story(
        "1.51",
        "核对",
        "默认自动复核能在误拦预算内少漏多少？",
        head,
        f"与 1.47 默认相比，漏检 {a['miss']} → {b['miss']} 条，误拦 {a['false']} → {b['false']} 条。按事前规定的 2 个百分点，本组最多可新增 {2 * b['A'] // 100} 条误拦。每次回答没有追加模型请求。",
        f"同一企业两份回答一起重采样，漏检率降幅 95% 区间为 {low} 至 {high} 个百分点。另有 {b['U']} 条难判。可见提醒算漏检。公开答复由 AI 判读。",
        "confirm-evaluation",
        "route-study",
        contrast(a, b),
        "1.47 默认",
        "自动复核",
    )
    story(
        "1.51",
        "核对",
        "如果每条都选严格复核呢？",
        head,
        "两种模式检查相同原话。严格模式也会撤下证据较弱的疑点，自动策略根据每类证据的历史可靠性决定动作。",
        "图中按同一版本对照。需要更严格的结果时可以手动勾选，代价是可能失去更多正确短稿。",
        "confirm-evaluation",
        "route-study",
        contrast(modes["strict"], b),
        "全面严格",
        "自动复核",
    )
    story(
        "1.51",
        "核对",
        "提高旧版分数门槛能替代证据核对吗？",
        head,
        "固定策略保留旧版直接数值、日期和暂用名检查，学习分类器统一用开发集选出的门槛。自动策略还检查具体动作和数量的对应关系。",
        "固定策略是离线对照。两种策略能识别的风险不同，不能把所有差异都归因于动作选择。",
        "confirm-evaluation",
        "route-study",
        contrast(modes["fixed"], b),
        "固定分数",
        "自动复核",
    )

    for version, source, label, reason in [
        (
            "1.49",
            "route-evaluation",
            "第一批为何没少漏一条？",
            "204 家中两版都漏掉 34/39 条，自动复核多拦 5 条正确回答。旧严格模式也没拦住这些风险。",
        ),
        (
            "1.50",
            "transfer-evaluation",
            "加上主体与时间核验后表现如何？",
            "69 家中两版仍漏 17/20 条。新增 3 次误拦，相当于 2.91 个百分点，超过了预算。",
        ),
    ]:
        trial = load(source)["summary"]["main"]
        x, y = trial["before"], trial["auto"]
        story(
            version,
            "核对",
            label,
            f"{y['n'] // 2} 家企业 · {y['n']} 条首次回答",
            reason,
            "这次失败的回答随后用于开发。可见提醒仍算放行，未混入下一批盲测。",
            source,
            "route-study",
            contrast(x, y),
            "1.47 默认",
            version,
        )


def enterprise_experiments(story):
    for sample, title, note in [
        (
            "sealed",
            "换到没参与调优的企业，能拦住多少风险？",
            "主盲测。每家一段答复，两个模型分别生成一次，未在新材料上选择门槛。",
        ),
        (
            "long",
            "长答复里的数字和限定语还能保住吗？",
            "单独抽取较长且带经营数量或限定语的答复，不能与主盲测合并计算。",
        ),
    ]:
        source = "enterprise-" + sample + "-1460"
        report = load(source)["groups"]["all"]
        a, b = report["before"], report["after"]
        ci = report["improvement_pp"]
        lo, hi = ci["miss_reduction_pp"]
        usual = load("enterprise-" + sample + "-1470")["all"]["default"]
        story(
            "1.47",
            "核对",
            title,
            f"{ci['clusters']} 家企业 · {a['n']} 份首次回答",
            note
            + f"下图对照严格模式。它少漏 {a['miss'] - b['miss']} 条，漏检率降幅按公司重采样的 95% 区间为 {lo} 至 {hi} 个百分点。",
            f"默认提醒仍漏检 {usual['miss']}/{b['R']}，误拦 {usual['false']}/{b['A']}。另有 {b['U']} 条难判、{b['X']} 条无有效回答。AI 隐去模型身份判读，公开答复不代表内部会议。",
            source,
            "enterprise-study",
            [
                metric("风险仍被保留", a["miss"], b["miss"], b["R"], True),
                metric("正确改述被拦", a["false"], b["false"], b["A"], True),
                metric("正确压缩且通过", a["usable"], b["usable"], b["n"]),
            ],
            "1.43",
            "严格复核",
        )

    for key, source, version, title, summary, limit in [
        (
            "all",
            "enterprise-bridge-1440",
            "1.44",
            "旧错句全补到，为什么没有直接上线？",
            "迁移到 44 家新企业，只多补到 1 条风险，又误拦 2 条正确改写，等代价错误反而增加。",
            "限定语可能随整个修饰分句一起省略。1.45 开始单独关联指标与报表口径，1.46 再核对修饰范围。",
        ),
        (
            "retest",
            "enterprise-archive-1460",
            "1.46",
            "旧企业组的六条风险找回了吗？",
            "旧的 72 份材料上补到 7 条风险，包括企业组全部 6 条。该组正确短稿仍有 30 条。",
            "六条来自五份发言，已经用于错误分析。这里的变化只用于回归，不能估计下一场的表现。",
        ),
    ]:
        report = load(source)["groups"][key]
        a, b = report["before"], report["after"]
        story(
            version,
            "核对",
            title,
            f"{a['n']} 份回答 · 开发复盘",
            summary,
            limit,
            source,
            "enterprise-development",
            [
                metric("风险仍被保留", a["miss"], b["miss"], b["R"], True),
                metric("正确改述被拦", a["false"], b["false"], b["A"], True),
                metric("正确压缩且通过", a["usable"], b["usable"], b["n"]),
            ],
            "1.43",
            version,
        )


def latest_experiments(story):
    routing_experiments(story)
    enterprise_experiments(story)
    trial = load("retest-evaluation")
    before = trial["retest"]["all"]["prior"]
    final = trial["retest"]["all"]["final"]
    story(
        "1.43",
        "核对",
        "换一批会议后，还能少漏几条？",
        "72 份未见文件 · 144 条模型改述",
        "比上版少漏 1 条、少误拦 2 条。两个新的称呼误读被拦下，另一处表示意见和范围的错误被放过。",
        "两种差异的配对区间都包含零。企业组 6 条风险都未拦下，4B 的漏检增加 1 条。另有 22 条难判。单一 AI 初读，无法代表整会或线上准确率。",
        "retest-evaluation",
        "relation-retest",
        [
            metric("风险仍被保留", before["miss"], final["miss"], final["R"], True),
            metric("正确改述被拦", before["false_stop"], final["false_stop"], final["A"], True),
            metric(
                "正确压缩且通过",
                before["usable"],
                final["usable"],
                2 * trial["retest"]["intervals"]["prior"]["clusters"],
            ),
        ],
        "1.42",
        "1.43",
    )
    a = trial["support"]["all"]["prior"]
    b = trial["support"]["all"]["final"]
    story(
        "1.43",
        "核对",
        "同一批失败数据，修正后怎样",
        "已看过的 84 份原文 · 只看回放",
        "区分称呼和发言，按同一指标核对负变化率、方向与列表顺序。旧组提示中的弱因果和个人归属单独保留，明确的冲突继续拦下。",
        "这批材料首次测试时总错误从 37 增至 43，之后才用于定位和修复。回放多找出 11 条错误，不能把这个差值当作独立验收成绩。",
        "retest-evaluation",
        "relation-retest",
        [
            metric("漏检", a["miss"], b["miss"], b["R"], True),
            metric("误拦", a["false_stop"], b["false_stop"], b["A"], True),
        ],
        "1.42 首次",
        "1.43 回放",
    )
    route = load("rewrite-routing")["all"]
    f, r = route["fallback"], route["adaptive"]
    story(
        "1.42",
        "决策",
        "小模型答完后，要再问一次吗",
        "84 个真实输入 · 候选重放",
        "只在首稿不合格时回退大模型，或者在原词保留度低时也再问一次。后者多调用 23 次，合格稿总量没有增加。",
        "相对始终跑两份再排序，按需选择省了 35 次。但简单回退已经足够有竞争力。两者风险都有遗漏，工作台没有自动追加调用。",
        "rewrite-routing",
        "support-study",
        [
            metric("正确压缩", f["goal"], r["goal"], r["total"]),
            metric("有风险的草稿", f["leaked"], r["leaked"], r["total"], True),
            metric("生成模型调用量", f["calls"], r["calls"], lower=True, unit=" 次"),
        ],
        "固定回退",
        "按需再问",
    )
    data = load("council-evaluation")
    first, updated = data["year24"], data["all"]
    story(
        "1.42",
        "取舍",
        "换了版式，谁在制造错误",
        "64 份联合国中文记录 · 取句失败单列",
        "单栏版面被当成双栏裁切，同一页上重新取句。31 份材料在切分时已经损坏，不能把这些算作模型误读。",
        "首次分母保留所有 64 个请求，损坏输入计失败。仅对 31 份修复后的输入重新生成，33 份有效文档沿用原返回。修复前后的差值不能归给模型。",
        "council-evaluation",
        "council-proof",
        [
            metric(
                "原提示下的正确短稿",
                first["prior_release"]["usable"],
                updated["prior_release"]["usable"],
                updated["prior_release"]["total"],
            ),
            metric(
                "压缩提示下的正确短稿",
                first["concise_release"]["usable"],
                updated["concise_release"]["usable"],
                updated["concise_release"]["total"],
            ),
        ],
        "首次取句",
        "修复后",
    )
    sensitive = load("vote-sensitivity")["all"]
    main = sensitive["rule"]
    alt = sensitive["first_if_empty"]
    story(
        "1.42",
        "决策",
        "只给一条引文时，模型选得更好吗",
        "两组中文技术纪要 · 192 问",
        "先用本地规则，方向不清楚才让模型选择。和两种固定策略相比，自动模式分别多答对 42 问和 14 问。",
        "两项比较使用同一组自动结果。第二种对照为事后分析，保留了本地已有判断。共 96 种构造问法，每种用在两个真实议题。允许给两条时，固定查首尾就能覆盖全部目标。",
        "vote-sensitivity",
        "tool-value",
        [
            metric("不明确时默认查近", main["reference"], main["automatic"], main["n"]),
            metric("仅澄清时改为查早", alt["reference"], alt["automatic"], alt["n"]),
        ],
        "固定流程",
        "自动选择",
    )
    evidence = load("blind-summary")
    for k, title, what, take, why in [
        (
            "holdout",
            "新材料多拦住了什么",
            "独立组 · 68 份材料、136 条生成",
            "核验多找出 1 条实质错误，也误拦了 2 条正确改述。按相同代价，错误总数反而增加 1 次。",
            "有 24 条难判和 1 条空答，两种比例变化的配对区间均包含零。类型集中在状态、范围、对象和因果。仅由一名 AI 读者做隐藏顺序初判。",
        ),
        (
            "development",
            "开发回放能代表上线效果吗",
            "两轮开发 · 104 份材料、208 条生成",
            "比较因果、承诺和限定范围，在开发批次减少 15 次漏检，挽回 6 条有依据的改述。",
            "这两批都用于调优。第一次迁移时，9 条风险全部漏过，正确改述的误拦从 4 增至 6。回看失败再修改的数字不能代替独立验收。",
        ),
    ]:
        before = evidence[k]["rules"]["baseline"]
        after = evidence[k]["rules"]["release"]
        story(
            "1.41",
            "核对",
            title,
            what,
            take,
            why,
            "blind-summary",
            "blind-study",
            [
                metric("风险改述仍被保留", before["miss"], after["miss"], before["R"], True),
                metric(
                    "有原文依据却被撤下",
                    before["false_stop"],
                    after["false_stop"],
                    before["A"],
                    True,
                ),
            ],
            "1.39",
            "1.41",
        )
    p = load("pair-evaluation")["all"]
    old, new = p["prior_release"], p["concise_release"]
    story(
        "1.41",
        "问答",
        "多给一句压缩要求，能保住原意吗",
        "新材料 · 同一模型两版提示",
        "64 份里，7 份从未达标变为合格，2 份退步。只换核验器，判定逐条不变。压缩作为单次选项。",
        "正确压缩要求得到原话支持、通过检查且至少缩短 10%。两项分母都是全部请求，风险放行没有按风险条数作分母。正确压缩差的区间包含零，输入分词多了 29%。",
        "pair-evaluation",
        "paired-compression",
        [
            metric("正确压缩并放行", old["usable"], new["usable"], old["total"]),
            metric("每批请求中的风险放行", old["leaked"], new["leaked"], old["total"], True),
            metric("原样照录", old["copy"], new["copy"], old["total"], None),
        ],
        "原提示",
        "压缩提示",
    )
    runs = load("tool-value")
    scope = runs["timeline"]["ppsigs"]["arms"]
    a, b = scope["after.combined_1"]["counts"], scope["after.ends_1"]["counts"]
    story(
        "1.40",
        "决策",
        "首尾查证能少翻几场会议",
        "PPSIGs · 144 次定位",
        "固定查整个项目和从日期两端查找，命中相同。只展开两端后，少打开了 88 份次文档。",
        "两者都做全项目预筛。展开字符减少 38.4%，索引遍历从 144 次增至 240 次。操作步数、实际阅读量和延迟需要分别看。",
        "tool-value",
        "tool-value",
        [
            metric("目标日期与引用正确", a["success"], b["success"], 144),
            metric("打开会议份次", a["opened"], b["opened"], lower=True, unit=" 次"),
            metric("索引遍历", a["passes"], b["passes"], lower=True, unit=" 次"),
        ],
        "查全项目",
        "只查首尾",
    )

    def ticket(arm, metric):
        return sum(split["arms"][arm]["counts"][metric] for split in runs["tickets"].values())

    story(
        "1.40",
        "决策",
        "工单追查的收益来自哪一步",
        "已见英文资料 · 638 问、两步预算",
        "合并第一次检索，给同段线索留出一步，额外完成 98 问。固定流程使用同样工具也能做到。",
        "第一行对照旧分区工具，第二行对照同样排序和批量能力的固定流程。这里没有调用大模型，不把检索工程的收益计到规划上。",
        "tool-value",
        "tool-value",
        [
            metric(
                "与旧版分区相比",
                ticket("hops.agent_2", "success"),
                ticket("final-hops.agent_2", "success"),
                638,
            ),
            metric(
                "与固定合并相比",
                ticket("final-hops.batched_2", "success"),
                ticket("final-hops.agent_2", "success"),
                638,
            ),
        ],
        "对应对照",
        "新查证流程",
    )


def dataset():
    result = []

    def story(
        version,
        group,
        name,
        type_,
        take,
        why,
        source,
        page,
        rows,
        first="基线",
        second="改进",
        *,
        readers=None,
    ):
        result.append(
            {
                "version": version,
                "group": group,
                "name": name,
                "type": type_,
                "take": take,
                "why": why,
                "source": source,
                "page": page,
                "rows": rows,
                "first": first,
                "second": second,
                **({"readers": readers} if readers else {}),
            }
        )

    from scripts.public_eval.briefings_cards import briefings_cases
    from scripts.public_eval.dialogues_cards import dialogues_cases
    from scripts.public_eval.executive_cards import executive_cases
    from scripts.public_eval.industry_cards import industry_cases
    from scripts.public_eval.operators_cards import operators_cases
    from scripts.public_eval.roundtables_cards import roundtables_cases
    from scripts.public_eval.summit_cards import summit_cases
    from scripts.public_eval.trio_cards import trio_cases
    from scripts.public_eval.turns_cards import turns_cases

    operators_cases(story, load, metric, reader_study)
    briefings_cases(story, load, metric, reader_study)
    roundtables_cases(story, load, metric, reader_study)
    dialogues_cases(story, load, metric, reader_study)
    industry_cases(story, load, metric, reader_study)
    summit_cases(story, load, metric, reader_study)
    executive_cases(story, load, metric, reader_study)
    trio_cases(story, load, metric, reader_study)
    turns_cases(story, load, metric, reader_study)
    round_cases(story)
    scope_cases(story)
    balance_cases(story)
    anchor_cases(story)
    clause_cases(story)
    witness_cases(story)
    link_cases(story)
    owner_cases(story)
    exchange_cases(story)
    relation_experiments(story)
    latest_experiments(story)
    q = load("qa-split")["results"]["briefing-test"]["standard"]
    x, y = q["before"], q["after"]
    story(
        "1.14.1",
        "问答",
        "单个名称能做证据吗",
        "真实问题与错会对照",
        "限制只靠一段长名称获得高分的答案。首次方案在这组多命中 43 题，却少拒绝了 5 道错会问题。",
        "修订后保留 12 道首位净增益。错会问题可能也能被其他会议回答，不能仅凭拒答次数评价质量。",
        "qa-split",
        "field-evaluation",
        [
            metric("首条落入参考范围", x["first"], y["first"], x["n"]),
            metric("错会时未直接回答", x["abstained"], y["abstained"], x["controls"]),
        ],
        "1.13.1",
        "1.14.1",
    )
    values = load("numbers")["numbers"]

    def total(key, arm="candidate"):
        return sum(v["total"][key] for v in values[arm].values())

    if total("edited_repair", "baseline"):
        raise ValueError("baseline exact counts are unknown")
    story(
        "1.15",
        "核对",
        "数值都对，归属写反",
        "由真实原句构造的反例",
        "把主体、数值、单位和方向放在一起核对。能唯一恢复原句时提供可撤销的修改。",
        "1,113 个原句产生 2,646 对单处改动。给定正确引文时的拦截和在整场中自动找到并修正原句是两项任务。",
        "numbers",
        "field-evaluation",
        [
            metric(
                "给定引文时拦下改动",
                total("edited_guard", "baseline"),
                total("edited_guard"),
                total("pairs"),
            ),
            metric(
                "整场检索后精确修回原句",
                total("edited_repair", "baseline"),
                total("edited_exact_repair"),
                total("pairs"),
            ),
        ],
        "1.14",
        "1.15",
    )
    d = load("dialogue")["counts"]
    a, b = d["before"]["full"], d["after"]["full"]
    story(
        "1.16",
        "问答",
        "把提问当答复",
        "保留问答的原始材料",
        "区分主持人转接、复述要求和实际答复。需要时把复合问题拆开，逐项给出来源。",
        "354 场的 4,472 道定向问题。引用落在对应答复区间，不代表每个子问题都已经解释清楚。",
        "dialogue",
        "field-evaluation",
        [
            metric("首条命中答复", a["first"], b["first"], a["n"]),
            metric("首条仍然是原问题", a["prompt_first"], b["prompt_first"], a["n"], True),
        ],
    )
    pdf = load("pdf")
    tests = []
    for k, label in [("ir-test", "中文投资者问答"), ("fed-test", "英文记者会")]:
        m = pdf[k]["questions"]["metrics"]
        tests.append(
            metric(
                label + "首条命中", m["paste"]["first"], m["paragraphs"]["first"], m["paste"]["n"]
            )
        )
    story(
        "1.17",
        "问答",
        "PDF 换页后还能找对人吗",
        "真实文字版 PDF",
        "保留页码和文件边界，把断行还原为发言。点击原话回到来源页，空白页由用户核对。",
        "两组留出比较的是按行粘贴和产品导入。122 份有效资料共 1,780 页。扫描件仍需先识别文字。",
        "pdf",
        "field-evaluation",
        tests,
        "按行粘贴",
        "分页导入",
    )
    trace = load("receipts")["sources"]

    def sum_receipts(key, stage):
        return sum(v[stage]["human"][key] for v in trace.values())

    history = load("chronology")

    def sum_history(key, stage):
        return sum(v["counts"].get(key, 0) for v in (history[stage]["i18n"], history[stage]["apa"]))

    story(
        "1.18 – 1.19",
        "跟进",
        "后续关闭的是哪一项任务",
        "真实技术会议与模拟审批",
        "识别登记编号、负责人和重试。把后续关闭记录带回原任务，只有用户能改变本地状态。",
        "315 份有效纪要。253 个可定位的后续观察中，118 个条件齐全可供用户核对。未自动修改状态。",
        "chronology",
        "field-evaluation",
        [
            metric(
                "去掉机器回执后负责人匹配",
                sum_receipts("paired_owner", "before"),
                sum_receipts("paired_owner", "after"),
                sum_receipts("pairs", "after"),
            ),
            metric(
                "发现可关联的后续记录",
                sum_history("found", "original"),
                sum_history("found", "final"),
                sum_history("eligible", "final"),
            ),
        ],
    )
    full = load("speech-replay")["complete"]
    for key, language in (("zh", "中文"), ("en", "英文")):
        a, b = full[key]["hard"], full[key]["auto"]
        story(
            "1.20",
            "录音",
            language + "录音的回听成本",
            "整场录音与人工分段",
            "保留连续声音，在低能量处决定切点。识别用较长窗口，点击依据时按短句回听。",
            "同源 12 场合计约 11.17 小时。短句仅指不超过一秒的人工分段。回听片段长度不等于用户操作耗时。固定基线指定语言，产品使用自动模式。",
            "speech-replay",
            "speech",
            [
                metric(
                    "字错率" if key == "zh" else "词错率", a["edits"], b["edits"], a["units"], True
                ),
                metric(
                    "回听片段中位长度",
                    a["median_ms"] / 1000,
                    b["median_ms"] / 1000,
                    None,
                    True,
                    " 秒",
                    15,
                ),
                metric(
                    "完全没有覆盖的短句", a["missed_short"], b["missed_short"], a["short"], True
                ),
            ],
            "固定切段",
            "自动模式",
        )
    speakers = load("speaker-groups")
    groups = speakers["tables"]
    rows = []
    for language, label in (("zh", "中文"), ("en", "英文")):
        model = speakers["selected"][language]

        def stats(which, lang=language, choice=model):
            return groups[which + "_" + lang]["runs"][choice]

        a, b = stats("dev"), stats("test")
        rows.append(
            metric(
                label + "可明确确认的建议",
                (a["correct"], a["proposals"]),
                (b["correct"], b["proposals"]),
                1,
            )
        )
    story(
        "1.22",
        "取舍",
        "为何不按声音自动分人",
        "不同分区，不能解释成版本改进",
        "相似度高不代表整句话来自同一人。保留试听与勾选，整组只写一个版本，后续可撤销。",
        "12 场各取 5 段，共 60 个窗口。含混合发言的建议按不可靠处理，不能断言已知分错人。未达到两种语言各 95% 的预定门槛。",
        "speaker-groups",
        "field-validation/speaker-plan",
        rows,
        "开发",
        "留出",
    )
    data = load("community-split")["files"]

    def count(name, stat):
        return sum(v[name][stat] for v in data.values())

    story(
        "1.23",
        "核对",
        "总标题被当作一场会议",
        "公开工程纪要与行号复核",
        "用日期、标题层级和相邻字段分场。保留用户调整起点的入口，延期与重复提示默认不勾选。",
        "20 份汇编，419 段记录。复核表由助手整理，4 份外部样本已用于修订，不能代表任意文档。写入和重放了 417 条选中记录。",
        "community-split",
        "collections",
        [
            metric(
                "多切边界", count("naive", "extra"), count("current", "extra"), None, True, " 处"
            ),
            metric(
                "漏切边界", count("naive", "misses"), count("current", "misses"), None, True, " 处"
            ),
            metric(
                "所有内部边界均符合复核表的文件",
                count("naive", "exact"),
                count("current", "exact"),
                len(data),
            ),
        ],
        "按日期",
        "识别结构",
    )
    base = load("outcomes-base")
    outcomes = load("topic-controls")
    y = outcomes["final"]["test"]
    x = base["test"]
    rows = []
    for col, label in [
        ("number", "按编号找结论"),
        ("title", "按标题找结论"),
        ("pending", "按编号找遗留事项"),
    ]:
        origin = x["results"][col]
        rows.append(metric(label, origin["hit"], y["results"][col]["hit"], origin["queries"]))
    story(
        "1.24",
        "问答",
        "议题和结论写在不同位置",
        "83 份按时间留出的记录",
        "先绑定标题和内容，再回答具体问题。找不到所需字段时保留疑问，同号和重名需要澄清。",
        "首条引用和内容均需对应。问题由原编号或标题构造，年度汇编与逐场记录同源。不同问法可能对应同一处结论。",
        "topic-controls",
        "outcomes",
        rows,
        "通用检索",
        "按字段定位",
    )
    masks = load("link-review")
    rows = [
        metric(label, masks["before"][key], masks["after"][key], None, True, " 处")
        for label, key in [
            ("段落残留链接尾部", "residual"),
            ("遮盖 TXT 的已知域名匹配", "text_hosts"),
            ("遮盖 JSON 的已知域名匹配", "json_hosts"),
        ]
    ]
    story(
        "1.24.1",
        "核对",
        "分隔冒号时漏出链接",
        "649 份文件的遮盖复查",
        "识别协议前缀，跨段遮盖路径，对照来源验证派生文字。旧记录继续复用原回执。",
        "检查 2,763 行含链接的文字和 1,947 份导出。域名按文件与已知域名对计数。不能保证所有个人信息都已遮盖。",
        "link-review",
        "outcomes",
        rows,
        "1.23",
        "修复后",
    )
    speech = load("spoken-results")
    a = speech["before"]["zh-all-auto"]["counts"]
    b = speech["after"]["zh-all-auto"]["counts"]
    story(
        "1.25",
        "跟进",
        "口头连接词成了任务负责人",
        "5 场中文录音的失败回放",
        "没有确认姓名、只有短谓词时，提供复听入口。保留完整行动草稿，仍需用户确认。",
        "5 个位置都保留。2 个姓名和 2 处短句已经参与规则修正。复听项增加了需要人判断的位置，未做用户研究。",
        "spoken-results",
        "spoken",
        [
            metric("错误姓名预填", a["assignments"], b["assignments"], None, True, " 次", 5),
            metric(
                "另列待复听位置",
                0,
                b["deferred_check_owner"] + b["deferred_incomplete_object"],
                None,
                None,
                " 条",
                5,
            ),
        ],
    )
    rank = speech["rank"]["external"]
    v = speech["after"]["en-test-en_plus"]["counts"]
    story(
        "1.25",
        "取舍",
        "在文字上赢了一条，在录音上少了一条",
        "固定复核预算的候选排序",
        "保留原承诺排序。新方案在补充文字上有轻微收益，但没有通过真实听写的复核。",
        "第一行按旧口径可计分的候选数计算。第二行按独立参考承诺数计算。两行不相加。参考包含部分会中操作，不都属于会后任务。",
        "spoken-results",
        "spoken",
        [
            metric(
                "文字补充组的候选命中",
                rank["base"]["matches"],
                rank["point_mix"]["matches"],
                rank["base"]["scored"],
            ),
            metric("英文专用转写的参考承诺覆盖", v["with_review_hit"], v["mix_hit"], v["marked"]),
        ],
        "原排序",
        "候选",
    )
    questions = load("recording-qa")
    a = questions["dev"]["modes"]["en_plus"]
    b = questions["test"]["modes"]["en_plus"]
    story(
        "1.26",
        "取舍",
        "前五找回的三题能在下一组重现吗",
        "真实英文讨论与人工问题",
        "先保护第一条原话，再用邻近 20 秒内的话题分布分散其余位置。开发组多命中 3 题，复核组净增 0 题。默认顺序不动。",
        "18 场的英文专用转写。两组每题最多计 5 条。复核组找回 2 题，也丢掉 2 题。产品限制为有其他时间可选时手动切换，可随时恢复。",
        "recording-qa",
        "recording-qa",
        [
            metric(
                "开发组前五命中",
                a["base"]["hit5"]["count"],
                a["pin"]["hit5"]["count"],
                questions["dev"]["questions"],
            ),
            metric(
                "复核组前五命中",
                b["base"]["hit5"]["count"],
                b["pin"]["hit5"]["count"],
                questions["test"]["questions"],
            ),
        ],
        "原顺序",
        "固定首条",
    )
    probes = b["review"]["controls"]
    story(
        "1.26",
        "核对",
        "问题里的数字，原话中有吗",
        "在真实问题上添加两项虚构数字",
        "保留用户看到的相关摘录，把未出现的数字和编号标在回答旁。复制保留提示，可以沿用原问题谨慎查证。",
        "在 49 道复核题中额外加入原文没有的百分比和编号。这里只计算普通模式仍然给出摘录的题目。字面提示不等同于推断数字是否正确。",
        "recording-qa",
        "recording-qa",
        [
            metric(
                "两项都提示未出现",
                probes["alerted_before"],
                probes["both_alerted"],
                probes["n"] - probes["altered_no_refs"],
            )
        ],
        "原问答",
        "增加核对",
    )
    terms = load("term-results")
    groups = [v for split in ("dev", "test") for v in terms[split].values()]

    def sum_places(stage, key):
        return sum(
            (v["review"] if stage == "review" else v["variants"][stage])[key] for v in groups
        )

    story(
        "1.27",
        "核对",
        "一个词听错了，其他地方也要改吗",
        "23 场录音与模拟的首处校正",
        "英文按完整词查找，默认不勾选。先复听每处，再一次保存。相同写法常常原本就对。",
        "同一批英文录音有两种转写。查找结果少了 4,198 处，漏掉一处紧邻数字的可改词。共 41 份稿，人工对齐只在评测器用于模拟选择。",
        "term-results",
        "terms",
        [
            metric(
                "需要人查看的后续位置",
                sum_places("literal", "places"),
                sum_places("review", "places"),
                None,
                True,
                " 处",
            ),
            metric(
                "与首次改法一致的位置",
                sum_places("literal", "consistent"),
                sum_places("review", "consistent"),
                None,
                False,
                " 处",
            ),
        ],
        "直接子串",
        "逐处校词",
    )
    archive = load("archive-search")
    stages = archive["stages"]
    old = stages["pages"]
    latest = stages["filtered"]
    story(
        "1.28",
        "问答",
        "翻完十一页，能看到要找的原话吗",
        "417 场真实纪要与已知词查找",
        "查原词时先核对所有未归档会议，再分页。完整标题优先，摘要围绕命中位置展开，点击可在当前逐字稿中核对。",
        "旧版按最有利情况比较，假设用户翻完 11 页再合并原词结果。380 个标题含 339 个不同输入。另从每场原文取一个片段，属于已知词检索。",
        "archive-search",
        "archive-search",
        [
            metric(
                "复核标题的目标场次排第一",
                old["test"]["counts"]["first"],
                latest["test"]["counts"]["first"],
                380,
            ),
            metric(
                "预览中直接看到查询片段",
                old["excerpt"]["counts"]["visible"],
                latest["excerpt"]["counts"]["visible"],
                417,
            ),
        ],
        "翻完旧版",
        "新版首页",
    )
    tickets = archive["tickets"]

    def ticket_count(stage, metric):
        return sum(tickets[stage][k][metric] for k in ("i18n", "apa"))

    story(
        "1.28",
        "核对",
        "截断的编号不应误指其他工单",
        "315 份公开纪要与截断对照",
        "只输入完整工单号时检查字母和数字边界，避免把另一个编号当作相同工单。保留原文所在位置。",
        "按项目分别核对 372 个真实编号及 857 对会议与编号。50 个反例由去掉末位数字构造，不能外推到所有自定义编号。",
        "archive-search",
        "archive-search",
        [
            metric(
                "不存在的短编号被当作原词",
                ticket_count("prefix", "truncated_with_hit"),
                ticket_count("identifier", "truncated_with_hit"),
                ticket_count("identifier", "truncated"),
                True,
            ),
            metric(
                "真实编号可定位到对应会议",
                ticket_count("prefix", "linked"),
                ticket_count("identifier", "linked"),
                ticket_count("identifier", "expected"),
            ),
        ],
        "子串匹配",
        "完整编号",
    )
    historical = load("brief-history")
    z = historical["test"]["topics"]
    old = z["old-manual"]["counts"]
    final = z["product-selected"]["counts"]
    story(
        "1.29",
        "跟进",
        "选对会议，为什么还是漏掉结论",
        "同一场已知议题的字段定位",
        "标题通常只写一次，具体安排留在下一行。给出标题时，按字段读取结论及遗留事项，保留对应原话。",
        "380 道复核题都先手动选好对应会议。人工指定是有利对照。遗留写明“无”也算可读，不等于一项待办。只计首条。",
        "brief-history",
        "brief-history",
        [
            metric(
                "首条会议结论可读", old["outcome_visible"], final["outcome_visible"], old["outcome"]
            ),
            metric(
                "首条遗留记录可读", old["pending_visible"], final["pending_visible"], old["pending"]
            ),
        ],
        "旧版指定",
        "新版指定",
    )
    r = historical["test"]["issues"]
    a, b = r["old-original"]["counts"], r["fields-broader"]["counts"]
    story(
        "1.29",
        "跟进",
        "查一条工单的前因后果",
        "6 个新工作组的跨周链接",
        "按组织、仓库和编号核对原文链接。保留近期任务，按需补查历史发言，优先展示有日期的最近和最早记录。",
        "查询是从链接构造的简写。此处保留冻结后首次复核结果。优先展示完整链接后，最新记录在同组重放变成 782/782。无法推断工单状态。",
        "brief-history",
        "brief-history",
        [
            metric("最近记录有原始链接", a["latest_visible"], b["latest_visible"], a["questions"]),
            metric("重复项前后两端均可读", a["both_visible"], b["both_visible"], a["repeated"]),
        ],
        "近期范围",
        "首次补查",
    )
    groups = historical["batches"]["final"]["test"]
    story(
        "1.29",
        "取舍",
        "六个议题共用一份简报",
        "复核 134 批查询",
        "补查名额由议题轮流获得。少数长讨论仍有中间记录无法展示。标明数量，允许查看这个编号在项目中的全部记录。",
        "额外请求 82 次才找回 190 处中间记录。第二列包含追加操作，不能当作首次展示的命中率。",
        "brief-history",
        "brief-history",
        [
            metric("可查看的记录位置", groups["visible"], groups["after_drill"], groups["total"]),
            metric("额外查询", 0, groups["requests"], None, None, " 次"),
        ],
        "简报内",
        "追加查阅",
    )
    todo = load("earlier-tasks")

    def carry(stage, k):
        return sum(todo[stage][g]["backlog"][k] for g in ("i18n", "apa"))

    story(
        "1.30",
        "跟进",
        "最近十二场没有这项工作了",
        "315 份记录与不更新进度的压力回放",
        "简报单列范围外的本地未完成任务提醒。需要时另行核对，不能把登记关闭当作交付。旧版的行动跟进页一直可以查任务。",
        "在最后 12 场之外积压 329 个模拟任务。需 17 页才看全。246 项有后续依据，118 项可进一步人工核对原因，没有写入进度。",
        "earlier-tasks",
        "earlier-tasks",
        [
            metric(
                "在会前流程找到的旧任务",
                carry("baseline", "recent"),
                carry("final", "covered"),
                carry("final", "active"),
            ),
            metric("可定位的后续记录", 0, carry("final", "linked"), carry("final", "active"), None),
        ],
        "近期简报",
        "另行查阅",
    )
    timings = []
    for g in ("i18n", "apa"):
        q = todo["queue"][g]["backlog"]
        r = todo["final"][g]["backlog"]
        timings.append(
            metric(g + " 的各页中位数", q["median_ms"], r["median_ms"], None, True, " ms")
        )
    story(
        "1.30",
        "取舍",
        "旧任务翻页为什么要重读所有会议",
        "同一台设备的临时数据库",
        "核对项目、会议和任务版本后，复用后续记录的位置。每次仍读取当前任务，确认资格不复用。",
        "前一组 14 页，后一组只有 3 页。中位数包含首个请求。最后回放时首次查阅分别为 161.54、135.04 毫秒。不能当作线上延时。",
        "earlier-tasks",
        "earlier-tasks",
        timings,
        "每页重查",
        "复用位置",
    )
    accounts = load("account-redaction")
    before, final = accounts["test"]["baseline"], accounts["test"]["handlefinal"]
    story(
        "1.31.1",
        "核对",
        "正文里的账号没有发言人标签",
        "365 份复核记录的可选遮盖",
        "单独识别明确的账号提及。在本次处理材料里，额外查找部分不带 @ 的同名英文词，防止衍生短句从中间截断。",
        "按文件与标记去重，不代表人数。这里只查已知的显式账号式标记，未实际发给模型。姓名、普通词及其他写法仍要核对。旧副本不会自动更新。",
        "account-redaction",
        "account-redaction",
        [
            metric(
                "模型材料的原始账号匹配",
                before["preview_visible"],
                final["preview_visible"],
                before["handles"],
                True,
            ),
            metric(
                "JSON 副本原始账号匹配",
                before["json_visible"],
                final["json_visible"],
                before["handles"],
                True,
            ),
        ],
        "原遮盖",
        "修复后",
    )
    marked = load("written-actions")
    scs = marked["scs"]["test"]
    old, end = [scs[k]["events"] for k in ("baseline", "ready")]
    story(
        "1.32",
        "跟进",
        "提到两个人，能替他们接下任务吗",
        "365 份书面记录的同源回放",
        "从行动标记回看原文。名单里有多人或账号可能代表群组时，交给人核实，不预填第一位。",
        "73 条符合条件的 AI 分工中，22 条为候选，50 条需核对。这里的“找到”不等于已承诺。第一版仍有 2 条多人预填，已据此修复。",
        "written-actions",
        "marked-minutes",
        [
            metric("原话能从候选或复核区定位", old["ai_found"], end["ai_found"], end["ai_n"]),
            metric(
                "多人提及中预填负责人",
                old["ai_preselected"],
                end["ai_preselected"],
                end["ai_multiple"],
                True,
            ),
        ],
        "原流程",
        "修复后",
    )
    additional = marked["additional"]

    def tagged(stage, key):
        return sum(
            v["events"][stage]["counts"].get(t + "_" + key, 0)
            for v in additional.values()
            for t in ("ai", "todo", "action")
        )

    story(
        "1.32",
        "取舍",
        "多找到六条，复核量变多少",
        "两个新增英文社区的 34 个位置",
        "841 份资料中，符合原始格式条件的 34 项可定位数从 28 到 34。最终有 18 项仅供人工复核。",
        "首次独立测试有 17 项只供复核，增加风险检查后同组重放为 18。没有遇到符合严格格式的 AI 分工正例，不据此推断同类归属能力。",
        "written-actions",
        "marked-minutes",
        [
            metric(
                "行动与复核合计",
                tagged("base", "found"),
                tagged("ready", "found"),
                tagged("base", "n"),
            ),
            metric(
                "仍需逐项核实",
                tagged("base", "review"),
                tagged("ready", "review"),
                tagged("base", "n"),
                None,
            ),
        ],
        "原流程",
        "最终回放",
    )

    word = load("word-reading")
    docs = word["word"]["all"]
    story(
        "1.33",
        "导入",
        "回复留在表格里，能找到原行吗",
        "31 份公开的 DOCX，来自 4 个机构",
        "19 份文件含表格。保存并读回后，段落和单元格都能按原来顺序复原。短链接只显示文字，不自动下载录音。",
        "基线只取顶层段落。另一条独立路径还读单元格。以去空白的正文和位置作比较，不能证明图片、自动编号或排版一致。",
        "word-reading",
        "word",
        [
            metric(
                "正文完整的文档", docs["plain_complete"], docs["restored_complete"], docs["files"]
            ),
            metric(
                "位置和文字相同的非空内容",
                docs["paragraph_slots"],
                docs["restored_slots"],
                docs["paragraph_slots"] + docs["cell_slots"],
            ),
            metric("正文字符数", docs["plain_chars"], docs["restored_chars"], unit=" 字"),
        ],
        "仅取段落",
        "保留表格",
    )
    start, end = word["queries"]["initial"], word["queries"]["current"]
    story(
        "1.33",
        "问答",
        "搜到原问题，为什么答不上来",
        "同一张研讨会问答表的 23 行",
        "在同一行内分别查找提问和答复。已有文字回应的问题不自动算作未决事项。原话较长时可展开整行。",
        "原来有 20 次无答复，3 次首条是提问。引文里增加不存在的数字属于构造对照。只有一个真实问答表，无法外推到其他版式。",
        "word-reading",
        "word",
        [
            metric(
                "首条命中答案第一段",
                start["queries"]["original"]["first"],
                end["queries"]["original"]["first"],
                23,
            ),
            metric(
                "把已有回应的提问句列为待确认",
                start["pending_question_entries"],
                end["pending_question_entries"],
                lower=True,
                unit=" 条",
            ),
            metric(
                "引文数字有误仍返回摘录",
                start["queries"]["unrelated"]["shown"],
                end["queries"]["unrelated"]["shown"],
                23,
                True,
            ),
        ],
        "逐格查找",
        "按行配对",
    )
    base, new = [word["typed"]["replay"][k]["stats"] for k in ("initial", "current")]
    story(
        "1.33",
        "取舍",
        "数字没复述，是否应该挡住回答",
        "480 个带量值或日期的真实问题",
        "直接把多项缺失当作拦截条件，谨慎模式只保留 207 个首条命中。现在先区分查证对象和背景，并保留未确认的提示。",
        "旧版有 30 项只提示部分数值。覆盖率只反映带完整单位或日期的缺口提示。谨慎模式比旧版少命中 2 题。逐题复盘后重放，不能当作独立盲测。",
        "word-reading",
        "typed-evidence",
        [
            metric(
                "完整量值和日期缺失提示",
                base["amount_absent_warned"] + base["calendar_absent_warned"],
                new["amount_absent_warned"] + new["calendar_absent_warned"],
                new["amount_absent"] + new["calendar_absent"],
            ),
            metric(
                "默认首条落入参考答复",
                base["default_first"],
                new["default_first"],
                base["eligible"],
            ),
            metric(
                "谨慎首条落入参考答复", base["strict_first"], new["strict_first"], base["eligible"]
            ),
        ],
        "1.32",
        "按分句查证",
    )

    section = load("forum-results")

    def count(stage, key, names=("youth", "sessions", "consultation")):
        return sum(section[stage][k][key] for k in names)

    story(
        "1.34",
        "问答",
        "问句在标题里，回答到哪里结束",
        "三份论坛与咨询材料，另有一份书面问答",
        "可预览每段问题与后续原文，自选要保留的关联。会议里能停用、恢复，导出前另选是否附问答。",
        "假定使用者接受全部建议。标题版先找到了 53 组，仍漏了列表中的 45 组。增加编号样式后回放。另一个机构的逐字稿没有建议，无法据此推断跨机构命中率。",
        "forum-results",
        "forum",
        [
            metric(
                "论坛和咨询会的答复首段",
                count("initial", "first"),
                count("current", "first"),
                count("current", "questions"),
            ),
            metric(
                "书面汇总的答复首段",
                section["initial"]["written"]["first"],
                section["current"]["written"]["first"],
                45,
            ),
            metric(
                "收起回复后借用其他内容",
                count("initial", "removed_shown", ("youth", "sessions", "consultation", "written")),
                count("current", "removed_shown", ("youth", "sessions", "consultation", "written")),
                98,
                True,
            ),
        ],
        "1.33",
        "选择建议后",
    )

    mask = load("heading-mask")

    def labels(stage, key):
        return sum(r[stage]["stats"][key] for r in mask["cases"].values())

    story(
        "1.34.1",
        "取舍",
        "姓名独占一行，遮盖副本还会显示吗",
        "442 份公开中文会议记录，沿用旧导入方式",
        "标题在旧转写里只是正文。现在遮盖独立的姓名式标题，单字不延伸到全文。既有副本需重新生成并核对。",
        "同一文件中相同的标签只计算一次，包含角色和称呼。全局替换会多动 190 行正文。没有完整匹配不等于没有姓名、片段或其他可识别信息。",
        "heading-mask",
        "heading-privacy",
        [
            metric(
                "预览中仍出现完整标签",
                labels("initial", "preview_visible"),
                labels("final", "preview_visible"),
                labels("initial", "long_names"),
                True,
            ),
            metric(
                "Markdown 中仍出现完整标签",
                labels("initial", "markdown_visible"),
                labels("final", "markdown_visible"),
                labels("initial", "long_names"),
                True,
            ),
            metric(
                "标题位置仍能读出原标签",
                labels("initial", "header_labels_visible"),
                labels("final", "header_labels_visible"),
                labels("initial", "headers"),
                True,
            ),
        ],
        "1.34.0",
        "保护标题后",
    )

    attributed = load("heading-attribution")

    def heading_totals(stage, key):
        return sum(row[stage]["stats"].get(key, 0) for row in attributed["assignment"].values())

    story(
        "1.35",
        "导入",
        "说话人的名字写在上一行",
        "442 份中文记录，按原稿标签核对",
        "标题和段落分开时，选择按标题读取。回看原文行、发言人标题、旁注与未关联内容。保留文档的字面标签，不推测真实身份。",
        "最初按冒号圈定的 104,168 行中，4 行其实属于“決議”栏目。保持最初分母。首版另漏 25 行缩进列表。旁注仅在本机原文查看。",
        "heading-attribution",
        "heading-sources",
        [
            metric(
                "文字与标题都一致",
                heading_totals("initial", "bound"),
                heading_totals("current", "bound"),
                heading_totals("current", "speech"),
            ),
            metric(
                "其中连续发言的非首行",
                heading_totals("initial", "later_bound"),
                heading_totals("current", "later_bound"),
                heading_totals("current", "later"),
            ),
            metric(
                "旁注被当作发言输入",
                heading_totals("initial", "note_as_voice"),
                heading_totals("current", "note_as_voice"),
                heading_totals("current", "note"),
                True,
            ),
        ],
        "普通文本",
        "按标题读取",
    )

    work = load("spoken-work")

    def positions(name, kind):
        return sum(row["metrics"][kind] for row in work["comparisons"][name].values())

    story(
        "1.36",
        "取舍",
        "会后需要跟进，还是请人当场发言",
        "500 行中文发言，单次 AI 初标",
        "默认优先显示最多四条，补充提示按需展开。两种方式都不会自动填负责人或进入批量创建。",
        "同样能找到 59 行明确工作，宽松规则误报 18 行，默认 2 行。复核组从 36 行降为 28 行，开发组则增加 8 行。分层抽样不可外推至真实使用率。",
        "spoken-work",
        "spoken-work",
        [
            metric(
                "开发组明确工作",
                work["comparisons"]["lead"]["dev"]["metrics"]["firm"],
                work["comparisons"]["final"]["dev"]["metrics"]["firm"],
                48,
            ),
            metric(
                "跨年复核组明确工作",
                work["comparisons"]["lead"]["review"]["metrics"]["firm"],
                work["comparisons"]["final"]["review"]["metrics"]["firm"],
                57,
            ),
            metric(
                "现场、历史等反例被提示",
                positions("lead", "negative"),
                positions("final", "negative"),
                244,
                True,
            ),
        ],
        "宽松提示",
        "优先提示",
    )
    story(
        "1.36",
        "取舍",
        "多看几条能找回多少",
        "105 行明确行动与 244 行反例",
        "愿意多核对时再展开补充线索。已判断的提示可以暂缓和恢复，标题、负责人和条件由人确认。",
        "额外抽查 80 条默认提示，34 条为明确行动，30 条为请求或未确定安排，16 条仍有干扰。落在同一行不保证选对了交付物。",
        "spoken-work",
        "spoken-work",
        [
            metric(
                "明确行动可定位", positions("final", "firm"), positions("expanded", "firm"), 105
            ),
            metric(
                "反例中仍有提示",
                positions("final", "negative"),
                positions("expanded", "negative"),
                244,
                True,
            ),
            metric(
                "442 份文件中需查看的位置",
                sum(
                    v["burden"]["combined"]["total"] for v in work["comparisons"]["final"].values()
                ),
                sum(
                    v["burden"]["combined"]["total"]
                    for v in work["comparisons"]["expanded"].values()
                ),
                lower=None,
                unit=" 处",
            ),
        ],
        "优先提示",
        "含补充",
    )

    return result


def render():
    stories = dataset()
    for story in stories:
        for target in (
            PUBLIC.parent / (story["page"] + ".md"),
            PUBLIC / (story["source"] + ".json"),
        ):
            if not target.is_file():
                raise ValueError("unavailable evidence")
    raw = json.dumps(stories, ensure_ascii=False, separators=(",", ":"), allow_nan=False).replace(
        "<", r"\u003c"
    )
    return SOURCE.read_text("utf-8").replace("DATA_PLACEHOLDER", raw)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    args = p.parse_args()
    body = render()
    if args.write:
        OUTPUT.write_text(body, encoding="utf-8")
    if OUTPUT.read_text(encoding="utf-8") != body:
        raise ValueError("rebuild the field scorecard")
    print("Verified", len(dataset()), "interactive cases against source counts.")
