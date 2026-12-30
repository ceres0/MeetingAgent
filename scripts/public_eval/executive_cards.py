"""Thirteenth study in the offline evidence scorecard."""


def executive_cases(story, load, metric, reader_study):
    data = load("executive-evaluation")
    results = data["scores"]
    page = "executive-study"
    old = "previous"
    new = "attributed"
    live = load("executive-delivery")["selected"]

    def pair(a, b):
        x, y = results[a], results[b]
        q, r = data["requests"][a], data["requests"][b]
        return [
            metric("漏检", x["miss"], y["miss"], x["R"], True),
            metric("误拦", x["false"], y["false"], x["A"], True),
            metric("包含可见风险的请求", q["risk_visible"], r["risk_visible"], q["requests"], True),
            metric(
                "有用且全部有据",
                q["only_supported_and_useful"],
                r["only_supported_and_useful"],
                q["requests"],
            ),
        ]

    story(
        "1.82",
        "核对",
        "少漏 12 条，误拦还超 1 条",
        "第十三批 · 43 场企业电话会，86 份首答",
        "较 1.80 少误拦一条，但较 1.56 多拦 2/50。两套参照取更严的一套，最多允许 11 条。1.82 保留原判断。",
        "引用中的事实分别成立，解释关系仍可能没有出处。在线核验没有额外模型请求，提醒仍按可见计。",
        "executive-evaluation",
        page,
        pair(old, new),
        "1.80 默认",
        "1.81 首选",
    )
    story(
        "1.82",
        "核对",
        "分清说话人之后，谁执行仍会出错",
        "第十三批 · 首读细分",
        "发言归属少漏 3 条，行动主体的错位仍漏 1 条。隐含因果只少漏 1 条。",
        "按一条改述中的主要问题计一次。分母来自开发者 AI 的分类，小组数字容易受单条判断影响。",
        "executive-evaluation",
        page,
        [
            metric(
                label,
                results[old]["types"][k][0],
                results[new]["types"][k][0],
                results[old]["types"][k][1],
                True,
            )
            for label, k in (("发言归属", "发言"), ("行动主体", "主体"), ("隐含因果", "暗因"))
        ],
        "1.80 默认",
        "1.81 首选",
    )
    story(
        "1.82",
        "核对",
        "换成固定 1.25 能看出差别吗？",
        "第十三批 · 共用主体和关联核查",
        "在这批改述上，两种方法漏检、误拦相同。不能说自动选阈值稳定胜出。",
        "如果比较的是早期固定工作流，差值包括后续加入的核验能力，不能全算作自主决策的贡献。",
        "executive-evaluation",
        page,
        pair("flat", new),
        "固定 1.25",
        "按证据选阈值",
    )
    story(
        "1.82",
        "核对",
        "多一道检查，严格模式代价多大？",
        "第十三批 · 实际交付和原严格策略",
        "从原日常策略换到严格策略，会多拦下 23 条风险和 13 条正确陈述。",
        "每份请求中有多个陈述时，还要看保留下来的内容是否有用、是否仍有可见风险。",
        "executive-evaluation",
        page,
        pair(live, "strict"),
        "1.82 日常",
        "原严格",
    )

    def view(table):
        return {"base": table[old], "candidate": table[new]}

    panel = load("executive-readers")["readers"]
    reader_study(
        story,
        "1.81",
        dict(
            scores=view(results),
            shared=view(data["shared"]),
            sensitivity={
                k: view(panel["scores"][v])
                for k, v in (
                    ("secondary", "secondary"),
                    ("stable", "raw_order"),
                    ("direct", "direct"),
                )
            },
        ),
        "executive-readers",
        page,
        "candidate",
        headline="第十三批的分歧如何影响结论？",
    )
