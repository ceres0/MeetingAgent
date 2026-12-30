"""Sixteenth study in the offline evidence scorecard."""


def dialogues_cases(story, load, metric, reader_study):
    data = load("dialogues-evaluation")
    results = data["scores"]
    page = "dialogues-study"
    old = "previous"
    new = "grounded"
    live = load("dialogues-delivery")["selected"]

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
        "1.88",
        "核对",
        "同一议题里，谁说过、谁负责？",
        "第十六批 · 29 场企业对话，216 轮，58 份首答",
        "新增对齐复核虽然少漏了 4 条，也多拦了 4 条，错误总数为 27。每多拦 1 条，误拦率就增加 2.38 个百分点。",
        "保留 1.86 日常判断。多段引文可以按改述片段查找原话，字词相同仍需核对责任和目的。",
        "dialogues-evaluation",
        page,
        pair(old, new),
        "1.86 默认",
        "1.87 首选",
    )
    story(
        "1.88",
        "核对",
        "说话人判对，执行者仍可能出错",
        "第十六批 · 用不同分母核对归属和因果",
        "三处发言误署全部检出，实际承担任务的一方仍有 5/6 判断错误未被发现，隐含因果漏掉 2/4。",
        "一家企业介绍另一家企业的计划时，发言归属和行动归属需要分开看。样本很小，单条就能改变结论。",
        "dialogues-evaluation",
        page,
        [
            metric(
                name,
                results[old]["types"][k][0],
                results[new]["types"][k][0],
                results[old]["types"][k][1],
                True,
            )
            for k, name in (("发言", "发言归属"), ("主体", "执行主体"), ("暗因", "隐含因果"))
        ],
        "1.86 默认",
        "1.87 首选",
    )
    story(
        "1.88",
        "核对",
        "给固定策略同样的风险分数",
        "第十六批 · 双分数固定 1.25 对自主选择",
        "固定策略少漏 3 条，代价是多误拦 2 条。自主方案只需做 23 次议题对齐，完整计算为 51 次。两种策略都超出误拦预算。",
        "按需计算与强制算完的决定逐项相同。节省计算不意味着能更好区分真假。",
        "dialogues-evaluation",
        page,
        pair("fixed_both", new),
        "固定 1.25 双分数",
        "1.87 首选",
    )
    story(
        "1.88",
        "核对",
        "没有数字的对话里效果如何？",
        "第十六批 · 15 场没有阿拉伯数字，14 场带少量数字",
        "两组都少漏 2 条。新增 4 次误拦都在带数字的对话中。数字是否出现与材料类型有关，不能据此判断原因。",
        "只算阿拉伯数字。按整场划分，同一场里有数字不代表被撤下的句子含数字。",
        "dialogues-slices",
        page,
        [
            metric(name + tag, r[old][field], r[new][field], r[old][count], True)
            for slug, name in (("no_numbers", "无数字"), ("numbers", "有数字"))
            for r in (load("dialogues-slices")["groups"][slug]["scores"],)
            for field, tag, count in (("miss", "漏检", "R"), ("false", "误拦", "A"))
        ],
        "1.86 默认",
        "1.87 首选",
    )
    story(
        "1.88",
        "核对",
        "只开严格复核，能多留几份可用答案？",
        "第十六批 · 实际交付和原严格模式",
        "严格复核比日常少漏 5 条，同时多误拦 9 条。58 个请求中仍然有内容可读的从 31 个降到 24 个。",
        "仅统计已展示内容全部有据且至少一条有用的请求，包括部分展示。",
        "dialogues-evaluation",
        page,
        pair(live, "strict"),
        "1.88 日常",
        "原严格",
    )

    def view(table):
        return {"base": table[old], "candidate": table[new]}

    panel = load("dialogues-readers")["readers"]
    reader_study(
        story,
        "1.87",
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
        "dialogues-readers",
        page,
        "candidate",
        headline="第十六批的分歧如何影响结论？",
    )
