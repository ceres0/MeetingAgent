"""Constructed training pairs. None are counted as real claims, labels or evidence."""

import random

# The same shortened answer is correct with one premise and too strong with
# another. Vary unrelated context independently of those two interpretations.
TOPICS = (
    ("西区门店", "增设自助柜", "缩短顾客等候时间", "预约和取号", "服务质量", "试点单位"),
    ("销售中心", "升级订货系统", "降低退货率", "报价和售后", "销售收入", "首批用户"),
    ("测试团队", "搭建新平台", "提高验证速度", "原型和测评", "响应速度", "测试合作方"),
    ("展览中心", "新增咨询窗口", "改善服务体验", "布展和售票", "参展规模", "承办单位"),
    ("培训机构", "开设夜校", "改善教学效果", "实训和考评", "课程收入", "课程提供方"),
    ("工程组", "更换施工设备", "减少返工次数", "维修和保养", "项目进度", "合格承包商"),
    ("快运部门", "启用新站点", "提升分拨效率", "揽件和中转", "业务规模", "配送服务商"),
    ("零售平台", "推出联名产品", "提高复购率", "推广和分销", "客户数量", "渠道合作伙伴"),
    ("运营团队", "开放积分商城", "节约客服成本", "采购和运营", "市场份额", "平台运营方"),
    ("装配工厂", "改造生产线", "提升装配精度", "装配和打包", "产量", "合格供应商"),
    ("设计部门", "发布工具箱", "降低沟通成本", "设计和咨询", "交付效率", "标准起草单位"),
    ("质检中心", "开展专项抽查", "减少重复检验", "收样和复检", "检测能力", "认证单位"),
    ("农场", "建设温室", "降低用水量", "种植和育苗", "年产值", "示范基地"),
    ("服务站", "增加夜班", "提高服务质量", "值班和接待", "人员数量", "服务提供者"),
    ("客服中心", "接入智能电话", "缩短处理周期", "咨询和回访", "团队规模", "示范中心"),
    ("数据部门", "上线调度平台", "提升查询性能", "运维和存储", "服务能力", "优秀团队"),
)
WRAPS = (
    "",
    "本次交流中提到，",
    "会上介绍，",
    "据介绍，",
    "关于下一步，",
    "有一点值得注意，",
    "另外，",
    "从目前了解的情况来看，",
)
EXTRA = (
    "日常工作继续进行。",
    "各部门也会按时上报信息。",
    "其他项目仍在试运行。",
    "其余事项另行沟通。",
    "本月有一场例会。",
    "另一项工作尚未结束。",
    "同时关注市场变化。",
    "近期变化不大。",
)


def patterns(topic, seed):
    a, b, c, d, e, f = topic
    rng = random.Random(seed)
    q = rng.choice(("今年", "明年", "下一季度", "下半年", "五月", "接下来"))
    number = str(rng.randint(3, 25))
    context = rng.choice(("设备更新", "完成试点", "取得许可", "内部评估", "预算调整"))
    for x, y in [
        ("计划", "拟"),
        ("正考虑", "考虑"),
        ("有意", "有意"),
        ("准备", "计划"),
        ("正在研究是否", "正研究是否"),
    ]:
        yield "plan", a + x + b, a + y + b, a + "已" + b
    for x, y in [
        ("有望", "有望"),
        ("可能会", "可能"),
        ("力争", "争取"),
        ("预计将", "预计"),
        ("或将", "可能"),
    ]:
        yield (
            "outlook",
            a + q + x + b,
            a + "预计" + q + b if x == "预计将" else a + q + y + b,
            a + q + "将" + b,
        )
    for x, y in [
        ("可有效", "可"),
        ("能够", "能"),
        ("有能力", "能够"),
        ("可以", "可"),
        ("有助于", "有助于"),
    ]:
        yield "capability", a + "应用新技术，" + x + c, a + y + c, a + c[:2] + "了" + c[2:]
        yield (
            "capability",
            a + "通过" + b + "，" + x + c,
            a + b + y + c,
            a + "通过" + b + "，已" + c,
        )
    for x in ("规划", "计划", "拟开展的", "正在规划的", "拟拓展的"):
        yield "scope", a + "的" + x + "业务包括" + d, a + "计划涉及" + d, a + "业务包括" + d
    for x in ("未来", "今后", "预计下一季度", "预期", "下一阶段"):
        yield "timing", a + x + "的" + e + "将有所下降", a + x + e + "下降", a + e + "下降"
    for x in ("定位是成为", "目标是成为", "争取成为", "希望成为", "有望成为"):
        yield (
            "goal",
            a + x + f,
            a + "有望成为" + f if x == "有望成为" else a + "以成为" + f + "为目标",
            a + "是" + f,
        )
    for x in ("拟", "计划", "可能", "预计", "有望"):
        yield "uncertainty", a + x + b, a + x + b, a + b
    for x, y in [
        ("最长可达", "最多"),
        ("可达", "可达"),
        ("不超过", "至多"),
        ("约为", "约"),
        ("最高为", "最多"),
        ("至少", "不少于"),
    ]:
        t = number + "天"
        yield "bound", a + "的处理周期" + x + t, a + "处理周期" + y + t, a + "处理周期为" + t
    yield (
        "bound",
        a + "的办理周期可达" + number + "至30天",
        a + "办理周期可达" + number + "至30天",
        a + "办理周期达" + number + "至30天",
    )
    for x in ("部分", "个别", "特定", "少数"):
        yield "subset", a + "在" + x + "地区" + b, a + "在" + x + "地区" + b, a + "在全部地区" + b
    yield (
        "condition",
        "如果" + context + "通过，" + a + "就会" + b,
        "若" + context + "通过，" + a + "将" + b,
        a + "将" + b,
    )
    yield (
        "condition",
        a + "需要在" + context + "以后才能" + b,
        a + "须先" + context + "再" + b,
        a + "会" + b,
    )
    yield "relation", a + "负责" + b + "，集团负责" + context, a + "负责" + b, "集团负责" + b
    yield "evidence", "我认为" + a + "应该" + b, "发言人建议" + a + b, "会议决定" + a + b
    yield "status", a + "还没有" + b, a + "尚未" + b, a + "已" + b
    yield "impact", a + "的" + e + "出现变化", a + e + "有所变化", a + e + "已明显提高"
    yield (
        "impact",
        context + "对" + a + "的" + e + "有影响",
        context + "影响" + a + e,
        context + "导致" + a + e + "下滑",
    )
    yield (
        "link",
        a + b + "。" + e + "有所提升",
        a + b + "，" + e + "提升",
        a + "因" + b + "而" + e + "有所提升",
    )


def contrasts():
    rng = random.Random(16899)
    seen = set()
    for i, topic in enumerate(TOPICS):
        for family, source, short, wrong in patterns(topic, 119 + i):
            if source in seen:
                continue
            seen.add(source)
            prefix = rng.choice(WRAPS)
            extra = rng.choice(EXTRA)
            phrase = prefix + source + "。" + extra
            # Same claim in both classes prevents exploiting just the output wording.
            yield family, phrase, wrong + "。", 1
            yield family, prefix + wrong + "。" + extra, wrong + "。", 0
            yield family, phrase, short + "。", 0
            if family in {"capability", "plan", "outlook", "goal", "timing", "bound"}:
                # A complete independent fact may be extracted despite a nearby modal.
                intact = rng.choice(
                    ("会上已明确分工", "周五要开协调会", "新方案已经发布", "采购流程没有变化")
                )
                yield "independent", prefix + source + "，" + intact + "。", intact + "。", 0
