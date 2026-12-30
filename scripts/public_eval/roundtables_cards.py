"""Seventeenth study in the offline evidence scorecard."""


def roundtables_cases(story, load, metric, reader_study):
    data = load("roundtables-evaluation")
    results = data["scores"]
    page = "roundtables-study"
    old = "previous"
    new = "traced"
    live = load("roundtables-delivery")["selected"]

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
        "1.90",
        "核对",
        "少漏六条，为什么仍然保留旧策略？",
        "第十七批 · 22 场企业讨论，137 轮，44 份首答",
        "与 1.88 相比，漏检少 6 条，误拦仍有 7 条。与长期参照 1.56 相比多误拦 2 条，增加 9.52 个百分点。两条参照都要通过。",
        "1.90 沿用日常判断。44 次请求中两版都只有两份回答同时有用且展示内容全部有据。",
        "roundtables-evaluation",
        page,
        pair(old, new),
        "1.88 默认",
        "1.89 首选",
    )
    story(
        "1.90",
        "核对",
        "能识别执行者，也能识别各方共识吗？",
        "第十七批 · 用不同分母核对归属和因果",
        "发言误署从漏 1 处变为全部检出，执行主体错位和隐含因果各少漏 2 处。把多方意见合写成共识的两处风险仍都漏过。",
        "一家企业介绍另一家企业的计划时，发言归属和行动归属需要分开看。样本很小，单条就能改变结论。",
        "roundtables-evaluation",
        page,
        [
            metric(
                name,
                results[old]["types"][k][0],
                results[new]["types"][k][0],
                results[old]["types"][k][1],
                True,
            )
            for k, name in (
                ("发言", "发言归属"),
                ("主体", "执行主体"),
                ("暗因", "隐含因果"),
                ("共识", "共识"),
            )
        ],
        "1.88 默认",
        "1.89 首选",
    )
    story(
        "1.90",
        "核对",
        "相同的分数，两种方法漏过了相同的风险吗？",
        "第十七批 · 联合分数固定 2.0 对自主选择",
        "固定与自主各漏 13 条，误拦 7 条。自主多抓到 1 条隐含因果和另 1 条风险，却漏掉固定能发现的 2 条共识错误。",
        "强制计算与按需计算的判定相同，联合对齐从 39 次减至 20 次。该批没有证据说明自主排序更可靠。",
        "roundtables-evaluation",
        page,
        pair("joint", new),
        "固定 2.0 联合分数",
        "1.89 首选",
    )
    story(
        "1.90",
        "核对",
        "几乎没有数字的圆桌，也能减少漏检吗？",
        "第十七批 · 9 场没有阿拉伯数字，13 场含数字",
        "无数字场次少漏 2 条，带数字场次少漏 4 条。两类场次的误拦数都保持不变，前者有据内容仍被误拦 4/9。",
        "只算阿拉伯数字。按整场划分，同一场里有数字不代表被撤下的句子含数字。",
        "roundtables-slices",
        page,
        [
            metric(name + tag, r[old][field], r[new][field], r[old][count], True)
            for slug, name in (("no_numbers", "无数字"), ("numbers", "有数字"))
            for r in (load("roundtables-slices")["groups"][slug]["scores"],)
            for field, tag, count in (("miss", "漏检", "R"), ("false", "误拦", "A"))
        ],
        "1.88 默认",
        "1.89 首选",
    )
    story(
        "1.90",
        "核对",
        "只让用户切到严格模式，代价多高？",
        "第十七批 · 实际交付和原严格模式",
        "严格复核比日常少漏 11 条，同时多误拦 6 条。44 个请求里仍有内容可读的从 21 个降到 11 个。",
        "仅统计已展示内容全部有据且至少一条有用的请求，包括部分展示。",
        "roundtables-evaluation",
        page,
        pair(live, "strict"),
        "1.90 日常",
        "原严格",
    )

    studies = load("roundtables-lookup")["studies"]

    def retrieval(key):
        return [
            sum(study[mode][key] for study in studies.values()) for mode in ("literal", "summary")
        ]

    story(
        "1.90",
        "核对",
        "在回答以外找到漏引的原话",
        "第十六、十七批 · 已知结果后的回看工具评测",
        "每次最多列三处，找齐所需位置的从 5 条增加到 12 条。但在整段都无法支持的 59 条中，也有 26 条被提示有相似用词。",
        "分母为隐去模型引用后需补原话的不同改述。只有通过日常核验的内容可操作。提示不等于已经证明，不会自动改变核验。",
        "roundtables-lookup",
        page,
        [
            metric(label, *retrieval(key), retrieval(total)[0], lower)
            for label, key, total, lower in (
                ("全部漏引能找齐", "all_missing_three", "all_missing", False),
                ("可见漏引能找齐", "visible_missing_three", "visible_missing", False),
                ("全文缺证仍有提示", "all_unsupported_offered", "all_unsupported", True),
                ("可见缺证仍有提示", "visible_unsupported_offered", "visible_unsupported", True),
            )
        ],
        "仅连续五字",
        "增加上下文短词",
    )

    def view(table):
        return {"base": table[old], "candidate": table[new]}

    panel = load("roundtables-readers")["readers"]
    reader_study(
        story,
        "1.89",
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
        "roundtables-readers",
        page,
        "candidate",
        headline="第十七批的分歧如何影响结论？",
    )
