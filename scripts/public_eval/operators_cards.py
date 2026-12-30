"""Nineteenth study in the offline evidence scorecard."""


def operators_cases(story, load, metric, reader_study):
    data = load("operators-evaluation")
    results = data["scores"]
    page = "operators-study"
    old = "previous"
    new = "reconciled"
    live = load("operators-delivery")["selected"]
    assert live == old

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
        "1.94",
        "核对",
        "少漏六条、少误拦一条，为什么仍保留原判断？",
        "第十九批 · 39 场企业交流，272 轮，78 份首答",
        "与 1.92 相比，含有可见风险的请求从 32 份降到 27 份。相对 1.56 的 4 条误拦多 2 条，增加 4 个百分点，未达到两条上限。",
        "提示后仍能看见的风险也算漏检。每多误拦一条，本批误拦率就增加两个百分点。1.94 沿用 1.92 日常核验。",
        "operators-evaluation",
        page,
        pair(old, new),
        "1.92 日常",
        "1.93 首选",
    )
    story(
        "1.94",
        "核对",
        "放回有据的句子，改变了谁的结论？",
        "第十九批 · 单独比较与前一研究首选的差异",
        "比 1.91 少误拦一条，未进一步减少漏检。17 处进入初查，仅一处交给最后的评分层，这条有据的陈述被放回并附上提醒。",
        "四个固定复议分界得到了相同结果。只出现一次可比较的决定，看不出排序优劣。",
        "operators-evaluation",
        page,
        pair("compared", new),
        "1.91 研究首选",
        "1.93 研究首选",
    )
    story(
        "1.94",
        "核对",
        "介绍业务的人也负责执行吗？",
        "第十九批 · 归属和因果分开核对",
        "首选比日常少漏一次发言误署和一次隐含因果，另四条改善来自其他缺证。九条执行主体错位里仍漏五条。",
        "同一人讲了两项工作，也可能把职责分给不同的人。子类太小，单条就能大幅改变结果。",
        "operators-evaluation",
        page,
        [
            metric(
                label,
                results[old]["types"][k][0],
                results[new]["types"][k][0],
                results[old]["types"][k][1],
                True,
            )
            for k, label in (
                ("主体", "执行主体"),
                ("发言", "发言归属"),
                ("暗因", "隐含因果"),
                ("显因", "显性因果"),
            )
        ],
        "1.92 日常",
        "1.93 首选",
    )
    story(
        "1.94",
        "核对",
        "多方讨论里有没有少漏？",
        "第十九批 · 按真实席位统计，不重复计算记者",
        "至少三席的 13 场里少漏四条，双方交流的 26 场少漏两条。另看有两名以上企业代表的 12 场，仍漏 14/22。",
        "分组存在重叠，不能将各组收益加在一起。",
        "operators-slices",
        page,
        [
            metric(name + tag, r[old][field], r[new][field], r[new][count], True)
            for slug, name in (("at_least_three", "至少三席"), ("two", "双方"))
            for r in (load("operators-slices")["groups"][slug]["scores"],)
            for field, tag, count in (("miss", "漏检", "R"), ("false", "误拦", "A"))
        ],
        "1.92 日常",
        "1.93 首选",
    )
    counts = load("operators-lookup")["results"]["counts"]
    story(
        "1.94",
        "核对",
        "翻过六条结果后，能找到最后一次发言吗？",
        "附加实测 · 在 39 个连续片段的 440 轮发言中查找",
        "33 个目标在附近四段之外。首屏仍可找到 27 个，翻页后 33 个都可抵达。按完整署名查找还排除了一次正文提到他人的匹配。",
        "已知目标署名和位置，仅检验列表可达性。姓名相同不能证明同一身份。定位不会自动改变引用。",
        "operators-lookup",
        page,
        [
            metric(
                "所有重复署名",
                counts["old_first"],
                sum(load("operators-lookup")["results"]["next_steps"].values()),
                counts["repeated"],
            ),
            metric(
                "超出附近范围",
                counts["distant_old"],
                counts["distant_reachable"],
                counts["distant"],
            ),
        ],
        "原列表",
        "按署名翻页",
    )

    def view(table):
        return {"base": table[old], "candidate": table[new]}

    panel = load("operators-readers")["readers"]
    reader_study(
        story,
        "1.93",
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
        "operators-readers",
        page,
        "candidate",
        headline="第十九批的分歧如何影响结论？",
    )
