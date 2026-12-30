"""Eighteenth study in the offline evidence scorecard."""


def briefings_cases(story, load, metric, reader_study):
    data = load("briefings-evaluation")
    results = data["scores"]
    page = "briefings-study"
    old = "previous"
    new = "compared"
    live = load("briefings-delivery")["selected"]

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
        "1.92",
        "核对",
        "少漏十八条，为何没有换默认策略？",
        "第十八批 · 52 场公开企业交流，359 轮，104 份首答",
        "候选多识别 19 条风险、放回 1 条风险，又多误拦 6 条、放回 1 条有据内容。误拦净增 5.05 个百分点，超过 2 个百分点的上限。",
        "两次判读都认可的有据内容中也多拦 3/74。三档候选均未过关，1.92 沿用 1.90 的日常判断。",
        "briefings-evaluation",
        page,
        pair(old, new),
        "1.90 默认",
        "1.91 首选",
    )
    story(
        "1.92",
        "核对",
        "谁说的，谁做的，为什么要做？",
        "第十八批 · 分开核对发言归属、执行主体和目的",
        "少漏 5 条发言误署、1 条执行主体错位和 4 条隐含因果。没有找到原话支持的目的、动机和分工仍然容易漏过。",
        "共识只有一条，无法据此判断在更多团队中的表现。每条风险只记一项主要类型。",
        "briefings-evaluation",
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
        "1.90 默认",
        "1.91 首选",
    )
    story(
        "1.92",
        "核对",
        "新增误拦主要发生在哪些对话？",
        "第十八批 · 33 场双方交流，19 场至少三方",
        "双方交流少漏 11 条，净增 5 条误拦。至少三方的交流少漏 7 条，误拦数不变。分组差异只用于下一轮设计。",
        "同一人多次出现只算一席，记者提问统一算一席。先按整场分组，再分别统计风险句和有据句。",
        "briefings-slices",
        page,
        [
            metric(name + tag, r[old][field], r[new][field], r[old][count], True)
            for slug, name in (("two", "双方"), ("at_least_three", "至少三方"))
            for r in (load("briefings-slices")["groups"][slug]["scores"],)
            for field, tag, count in (("miss", "漏检", "R"), ("false", "误拦", "A"))
        ],
        "1.90 默认",
        "1.91 首选",
    )
    story(
        "1.92",
        "核对",
        "多算一次双向分数，能改变结果吗？",
        "第十八批 · 对同一批首答改变计算范围",
        "按需计算 57 次，强制计算 112 次。两种方案的判定和提醒一致。关掉这次评分，漏检、误拦也都相同。",
        "这是本地评分次数，不能折算成少发 55 次模型请求。每份首答都只需一次生成。",
        "briefings-evaluation",
        page,
        pair("exhaustive", new),
        "全部计算",
        "按需计算",
    )
    story(
        "1.92",
        "核对",
        "严格复核保留了多少完整信息？",
        "第十八批 · 实际日常策略和严格模式",
        "严格模式少漏 32 条，同时多误拦 33 条。还有内容可读的从 67 份降到 42 份。",
        "有用且全部有据只看展示部分，包含不完整的回答。空答从不计入成功。",
        "briefings-evaluation",
        page,
        pair(live, "strict"),
        "1.92 日常",
        "原严格",
    )

    retrieval = load("briefings-lookup")["results"]
    story(
        "1.92",
        "核对",
        "补上一段相似原话，真的有了依据吗？",
        "第十八批 · 对每条不同改述模拟查找同文件的其他发言",
        "在 17 条可见漏引中，前三条提示能找齐的位置从 6 条增至 11 条。49 条整段缺证的可见改述中，有相似提示的也从 11 条增至 19 条。",
        "模拟加入首条提示，18 条可试的缺证内容中有 2 条日常状态变成未见冲突。改动引用后仍显示核实提醒。",
        "briefings-lookup",
        page,
        [
            metric(
                title,
                retrieval["literal"].get(number, 0),
                retrieval["context"].get(number, 0),
                retrieval["context"][n],
                lower,
            )
            for title, number, n, lower in (
                ("漏引能找齐", "all_missing_three", "all_missing", False),
                ("可见漏引能找齐", "visible_missing_three", "visible_missing", False),
                ("缺证仍有提示", "all_unsupported_offered", "all_unsupported", True),
                ("可见缺证仍有提示", "visible_unsupported_offered", "visible_unsupported", True),
            )
        ],
        "仅连续五字",
        "增加上下文短词",
    )

    def view(table):
        return {"base": table[old], "candidate": table[new]}

    panel = load("briefings-readers")["readers"]
    reader_study(
        story,
        "1.91",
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
        "briefings-readers",
        page,
        "candidate",
        headline="第十八批的分歧如何影响结论？",
    )
