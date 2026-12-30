"""Publish the candidate, reference, errors and denominators as separate views."""


def turns_cases(story, load, metric, reader_study):
    data = load("turns-evaluation")
    release = load("turns-delivery")
    panel = load("turns-readers")["readers"]
    page = "turns-study"
    key = "turns-evaluation"
    active = "1.78 默认"
    trial = "1.77 完整"
    scores = data["scores"]
    prior = "previous"
    daily = release["selected"]
    test = "linked"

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
        "1.78",
        "核对",
        "误拦也减少了，为何仍未采用？",
        "第十一批 · 58 段新对谈，116 份首答",
        "1.77 比上版少漏 15 条、少误拦 1 条，仍比 1.56 多误拦 8 条。97 条正确陈述中最多允许新增 1 条。交付继续使用 1.76 的判断。",
        "同一请求内可以有多条陈述。查看按请求计算的风险可见与完整可用，能发现撤下太多内容的代价。原话整理不改变这份首答的得分。",
        key,
        page,
        whole(prior, test),
        "1.76 默认",
        trial,
    )
    story(
        "1.78",
        "核对",
        "真实交付和早期判断",
        "1.56 与 1.78 的同答比较",
        "日常版比 1.56 少漏 21 条，多拦 9 条正确陈述。完整有据且有实质信息的回答少 4 份。",
        "这组比较说明以前累积的误拦没有随新版本自动消失。逐项核对和按署名整理能帮人回看，不能记为模型自动回答正确。",
        "turns-delivery",
        page,
        whole("old", daily),
        "1.56 默认",
        active,
    )
    story(
        "1.77",
        "核对",
        "把谁的行动写给了别人？",
        "第十一批 · 归属和因果",
        "主体错位和隐含因果各有 10 条。候选分别多识别 2 条和 4 条。类别由开发者 AI 首读判断。",
        "每类只有十条，一条改判就会改变 10 个百分点。提醒仍可见，也算漏检。共同确认只指整句话有无风险。",
        key,
        page,
        subtypes(prior, test),
        "1.76 默认",
        trial,
    )
    subsets = load("turns-slices")["groups"]
    story(
        "1.77",
        "核对",
        "多人对谈也能减少同样多的漏检吗？",
        "同为第十一批 · 22 段多方与 36 段双方交流",
        "在双方交流中少漏 13 条，在至少三方交流中只少漏 2 条。全样本提升主要来自双方交流。",
        "两组陈述分母分别为 53 和 29 条风险。署名可以是主持人或媒体。只按组内相同首答比较。",
        "turns-slices",
        page,
        [
            metric(label + " · " + word, V[prior][code], V[test][code], V[prior][kind], True)
            for label, V in (
                ("双方", subsets["two"]["scores"]),
                ("多方", subsets["three"]["scores"]),
            )
            for word, code, kind in (("漏检", "miss", "R"), ("误拦", "false", "A"))
        ],
        "1.76 默认",
        trial,
    )
    selected = load("turns-ranking")["modes"][test]["all"]
    story(
        "1.77",
        "核对",
        "同样撤下 17 条，谁选得准？",
        "相同题目、来源类型、生成器和撤下数量",
        "两种方法都在 115 个位置里选 17 条，其中 13 条重合。分类型选择有 1 条误拦和 1 条难判，固定排序选出的全是风险。",
        "固定名额来自本批实际选择量，作用是评估排序质量。它无法预知新用户的最佳名额。",
        "turns-ranking",
        page,
        [
            metric(name, selected["fixed"][k], selected["routed"][k], selected["quota"], lower)
            for k, name, lower in (
                ("R", "拦到的风险", False),
                ("A", "误拦", True),
                ("U", "难判", None),
            )
        ],
        "按分数排序",
        "分类选择",
    )
    caps = load("turns-length")["groups"]["all"]

    def valid(stream):
        return sum(stream.get(k, 0) for k in ("ok", "multiple"))

    a, b = caps["prefix"], caps["complete"]
    story(
        "1.78",
        "核对",
        "给模型更多输出空间，会多得到什么？",
        "同一串生成词元的两个截止位置",
        "第十一批有 13 份多条回答在延长后才能解析。仍有 18 份单条引用过多。超限时提供原话核对，不自动截掉依据。",
        "输入不变，未重新生成。长度扩大不保证内容正确。日常模型问答使用另外的上限。",
        "turns-length",
        page,
        [
            metric("可解析且非空", valid(a), valid(b), caps["requests"]),
            metric("引用超限", a["long_refs"], b["long_refs"], caps["requests"], True),
            metric("总输出词元", caps["short_budget"], caps["output"], unit=" 个", lower=True),
        ],
        "前 210 个",
        "上限 420 个",
    )

    def compact(table):
        return {"base": table["old"], "candidate": table[test]}

    reader_study(
        story,
        "1.77",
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
        "turns-readers",
        page,
        "candidate",
        headline="第十一批的判读有多稳定？",
    )
