"""Fourteenth study in the offline evidence scorecard."""


def summit_cases(story, load, metric, reader_study):
    data = load("summit-evaluation")
    results = data["scores"]
    page = "summit-study"
    old = "previous"
    new = "investigate"
    live = load("summit-delivery")["selected"]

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
        "1.84",
        "核对",
        "多家企业同场，漏检少了 15 条",
        "第十四批 · 12 场多企业联合说明会和 24 场圆桌或对谈",
        "候选把漏检从 46 条降到 31 条，代价是多撤下 5 条正确改述。按上版和早期两种参照，误拦最多允许 6 条，首选为 12 条。",
        "沿用 1.82 的日常判断。打开同屏对照，可以检查两段之间是否有人补充条件或更正原话。",
        "summit-evaluation",
        page,
        pair(old, new),
        "1.82 默认",
        "1.83 首选",
    )
    story(
        "1.84",
        "核对",
        "署名清楚，做事的主体却可能变了",
        "第十四批 · 123 条实际改述的主要错误",
        "谁说的更容易核对。把集团承诺、子公司计划和其他企业的行动接到同一主体下，仍然容易漏掉。",
        "同一句出现多个问题只按主要一项分类。两位读者均为 AI。隐含因果漏检没有减少。",
        "summit-evaluation",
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
        "1.82 默认",
        "1.83 首选",
    )
    probes = load("summit-affiliations")["summary"]
    story(
        "1.84",
        "核对",
        "保留姓名和原话，只换公司",
        "第十四批 · 联合说明会的受控对照",
        "只替换发言人标签括号里的公司。候选能区分 31 对，换掉整个署名时原日常就能区分。",
        "自动构造的 31 对都没有增加生成请求。这项结果不能算作真实改述正确率。",
        "summit-affiliations",
        page,
        [
            metric(
                label,
                probes["votes"][old][k],
                probes["votes"][new][k],
                probes["samples"],
                k == "original_stopped",
            )
            for label, k in (
                ("只换公司，分开正反例", "firm_separated"),
                ("同时改署名，分开正反例", "voice_separated"),
                ("原样误拦", "original_stopped"),
            )
        ],
        "1.82 默认",
        "1.83 首选",
    )
    story(
        "1.84",
        "核对",
        "同一套证据，按需复查比固定多抓几条？",
        "第十四批 · 固定 1.25 和分情形处理",
        "首选比固定 1.25 少漏 3 条，多误拦 1 条。还要查看同等撤下数量时的比较。",
        "分界和附加核对只在本机执行。每份使用同一个首答，额外生成请求为零。",
        "summit-evaluation",
        page,
        pair("flat", new),
        "固定 1.25",
        "按需复查",
    )
    story(
        "1.84",
        "核对",
        "日常判断与严格检查",
        "第十四批 · 实际交付",
        "严格核验多抓 28 条风险，另撤下 11 条有依据的改述。",
        "高代价的决策仍需要人工确认。严格检查也可能放过错误。",
        "summit-evaluation",
        page,
        pair(live, "strict"),
        "1.84 日常",
        "原严格",
    )

    def view(table):
        return {"base": table[old], "candidate": table[new]}

    panel = load("summit-readers")["readers"]
    reader_study(
        story,
        "1.83",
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
        "summit-readers",
        page,
        "candidate",
        headline="第十四批的分歧如何影响结论？",
    )
