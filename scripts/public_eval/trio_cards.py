"""Twelfth study in the offline evidence scorecard."""


def trio_cases(story, load, metric, reader_study):
    data = load("trio-evaluation")
    results = data["scores"]
    page = "trio-study"
    old = "previous"
    new = "confirming"
    live = load("trio-delivery")["selected"]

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
        "1.80",
        "核对",
        "少漏 9 条，为什么没有上线？",
        "第十二批 · 40 段多人讨论，80 份首答",
        "首选多拦 2/60 条正确改述，增加 3.33 个百分点。两组参照只允许最多 10 条误拦。采用 1.78 的日常判断。",
        "新增署名复查试了 12 次，没有一条能降低拦截级别。能完整给出有据回答的请求减少了两次。",
        "trio-evaluation",
        page,
        pair(old, new),
        "1.78 默认",
        "1.79 首选",
    )
    story(
        "1.80",
        "核对",
        "更多发言人时还抓得到吗？",
        "第十二批 · 三个及以上署名",
        "谁说了这句话、谁实际执行、为什么要这么做，是三件不同的事。执行方错位仍漏 5 条。",
        "与 1.77 同答复验，1.79 对发言归属的提升主要来自早期的双路核验。归因细分只有首读标记。",
        "trio-evaluation",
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
        "1.78 默认",
        "1.79 首选",
    )
    story(
        "1.80",
        "核对",
        "单列署名能提高判断质量吗？",
        "第十二批 · 对相同引文列出署名表",
        "同一个模型、同一批材料，单列署名后过于倾向否决。正确对照只接受 6/24。",
        "这是额外诊断，其结果不会覆盖正式标签。每种只有 8 对，不能据此估计实际误差。",
        "trio-role-reading",
        page,
        [metric("接受未改对照", 21, 6, 24), metric("检出有改动的对照", 24, 23, 24)],
        "原复读",
        "另列署名",
    )
    story(
        "1.80",
        "核对",
        "实际交付与严格核验",
        "第十二批 · 不同的使用取舍",
        "严格策略能多抓 21 条错误，也会多撤下 18 条正确内容。允许的误拦仍是独立约束。",
        "同一问题可以有多个陈述。严格模式下撤下更多风险，整份有用回答也会受影响。",
        "trio-evaluation",
        page,
        pair(live, "strict"),
        "1.80 日常",
        "原严格",
    )

    def view(table):
        return {"base": table[old], "candidate": table[new]}

    panel = load("trio-readers")["readers"]
    reader_study(
        story,
        "1.79",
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
        "trio-readers",
        page,
        "candidate",
        headline="第十二批的分歧如何影响结论？",
    )
