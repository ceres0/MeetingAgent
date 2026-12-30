"""Fifteenth study in the offline evidence scorecard."""


def industry_cases(story, load, metric, reader_study):
    data = load("industry-evaluation")
    results = data["scores"]
    page = "industry-study"
    old = "previous"
    new = "targeted"
    live = load("industry-delivery")["selected"]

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
        "1.86",
        "核对",
        "企业多人答问，误拦减少后为何仍未切换？",
        "第十五批 · 60 场，120 个请求，274 个输出位置",
        "与 1.84 相比，首选少漏 4 条，也少拦 4 条有据陈述。对照更早的 1.56，最多允许误拦 27 条，实际为 29 条。",
        "1.86 继续使用原来的判断。单条引用旁可回看相邻问答，背景不自动进入引用。",
        "industry-evaluation",
        page,
        pair(old, new),
        "1.84 默认",
        "1.85 首选",
    )
    story(
        "1.86",
        "核对",
        "换了说话人和换了执行者有何差别？",
        "第十五批 · 归属和联系",
        "署名错误与实际主体错误各多识别 1 条。18 条没有依据的隐含因果仍漏过 12 条。",
        "控股关系、项目迁移和跨期归因值得单独检查。模拟改动不计入自然错误。",
        "industry-evaluation",
        page,
        [
            metric(
                label,
                results[old]["types"][k][0],
                results[new]["types"][k][0],
                results[new]["types"][k][1],
                True,
            )
            for label, k in (("发言归属", "发言"), ("执行主体", "主体"), ("隐含因果", "暗因"))
        ],
        "1.84 默认",
        "1.85 首选",
    )
    story(
        "1.86",
        "核对",
        "相同首答，较低的固定分界抓得更多",
        "第十五批 · 固定 1.25 对自主选择",
        "两者误拦同样多，固定 1.25 少漏 8 条。若把新增撤下数也配平到 6 条，两者都抓到 5 条风险。",
        "等量比较按场景、提问意图和生成器配平。对照实际交付，首选恢复的 4 条独立陈述里仍有 1 条错误。",
        "industry-evaluation",
        page,
        pair("flat", new),
        "固定 1.25",
        "1.85 首选",
    )
    story(
        "1.86",
        "核对",
        "企业座谈和网上说明会各有什么变化？",
        "第十五批 · 两类场景分开看",
        "说明会少误拦 5 条，圆桌和长对谈却多误拦 1 条。整体结果会受样本比例影响。",
        "两组都少漏 2 条。分组数量小，不能据此预测某家企业的效果。",
        "industry-slices",
        page,
        [
            metric(label, values[old][kind], values[new][kind], values[old][n], True)
            for src, title in [("online", "说明会"), ("roundtable", "圆桌与对谈")]
            for values in (load("industry-slices")["groups"][src]["scores"],)
            for kind, n, label in (("miss", "R", title + "漏检"), ("false", "A", title + "误拦"))
        ],
        "1.84 默认",
        "1.85 首选",
    )
    story(
        "1.86",
        "核对",
        "短答和整份问答都算进去",
        "第十五批 · 交付版和原严格模式",
        "严格复核比交付版少漏 34 条，代价是多拦 16 条有据内容。完整保留且可用的请求由 14 个降到 10 个。",
        "最后一行统计展示内容全有据且有用的回答，其中也可能只保留一部分。完整保留另计。",
        "industry-evaluation",
        page,
        pair(live, "strict"),
        "1.86 日常",
        "原严格",
    )

    def view(table):
        return {"base": table[old], "candidate": table[new]}

    panel = load("industry-readers")["readers"]
    reader_study(
        story,
        "1.85",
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
        "industry-readers",
        page,
        "candidate",
        headline="第十五批的分歧如何影响结论？",
    )
