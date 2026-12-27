"""Mine follow-up leads for human review, never assign an owner or dates from these hints."""

import re

# Only the signal vocabulary is canonicalized. One code point in, one out.
# The original wording, spelling, punctuation, names and all offsets survive.
_PAIRS = """
會会 們们 傳传 發发 聯联 繫系 週周 時时 確确 認认 後后 體体 補补 說说 討讨 論论
進进 舉举 這这 個个 請请 開开 碼码 書书 錄录 規规 劃划 續续 調调 彙汇 辦办 員员
訂订 內内 頁页 預预 備备 資资 質质 網网 給给 簡简 組组 處处 聞闻 讓让 項项 報报
產产 盡尽 場场 誤误 還还 結结 議议 統统 間间 協协 門门 倉仓 參参 與与 麥麦 風风
課课 郵邮 種种 詢询 專专 轉转 製制 從从 來来 計计 樣样 聽听 圖图 機机 構构 獎奖
紀纪 著着 經经 見见 剛刚 則则 務务 幫帮 審审 復复 變变 佈布 訊讯 節节 萬万 電电
編编 為为 講讲 寫写 對对 嗎吗 關关 責责 負负 屆届 動动 際际 過过 題题 約约 識识
響响 瞭了 絡络 撥拨 裡里 於于 單单 願愿 設设 禮礼 當当 沒没 據据 併并 階阶 維维
線线 應应 檢检 選选 遞递 遲迟 載载 離离 證证 評评 檔档 該该 試试 號号 閉闭 啟启
團团 閱阅 筆笔 區区 語语 錢钱 層层 擬拟 運运 優优 兩两 査查 點点 適适 閣阁 護护
雙双 數数 連连 邊边 冊册 畫画 訓训 儘尽 緊紧 導导 視视 極极 佔占 園园 篩筛 義义
複复 轄辖 讀读 將将 業业 問问 現现 長长 強强 隻只 記记 針针 驗验 權权 準准 領领
並并 師师 圍围 實实 總总 範范 溝沟 學学 養养 廣广 擔担 職职 覺觉 達达 廠厂 國国
屬属 堅坚 談谈 臨临 異异 測测 條条 類类 懷怀 標标 費费 險险 螢萤 彈弹
""".split()
_SIGNALS = str.maketrans({s[0]: s[1] for s in _PAIRS})
_POST = re.compile(
    r"会后|会议(?:结束|之后|以后)|散会后|开完会|后续|回去|下次会议|下一次会议|事后|下次工作|后会再"
)
_TIME = re.compile(
    r"明天|后天|最迟|尽快|月底|(?:上|下|本|这)(?:个)?(?:周|礼拜|月|星期)|"
    r"(?:周|礼拜|星期)[一二三四五六日天]|[零一二三四五六七八九十0-9]+[ \t]*(?:月(?:底|中)?|日|号|个?工作[天日])"
)
_REQUEST = re.compile(
    r"请(?!问|教|假|看|大家看|参阅|参照|看一下|各位看)|麻烦|烦请|拜托|希望.{0,6}(?:提供|寄送)"
)
_DELEGATE = re.compile(
    r"(?:交由|由)(?!于|此|这|其|上述)[\u3400-\u9fffA-Za-z0-9 ]{2,15}(?=负责|办理|处理|提出|协调|主办|安排|协助|统筹)"
)
_FUTURE = re.compile(r"将|要|预定|计划|接下来|之后|届时|再|会(?!议|场|员|计|展|前)")
_DELIVER = re.compile(
    r"交给|提供|发给|发送|发出|发布|寄给|寄出|寄信|寄送|发函|送出|送交|送到|传给|传送|上传|回传|公开|公布|公告|汇总|整理|汇整|写出|提交|回[复覆]|回应|告知|通知|联络|联系|交流|指派|设置|加强|合并|纳入|统筹|收集|蒐集|接洽|跟着调整|确认|修订|修正|查证|核对|编修|编写|更新|改版|交付|邀集|邀请|安排|召集|召开|设立|筹组|制作|主笔|启用|实作|完成"
)
_WEAK = re.compile(
    r"参与|拜会|筹备|确[定认]|补上|发会|改善|宣传|研拟|培训|宣导|检讨|提醒|评核|推进|协调|沟通|协处|参加|盘点|编制|改成|补充|跟进|报告|协助|处理|办理|讨论|研议|调整|确认|整合|建置|回报|上线|联系|说明|规划|出席|修改|调查|收集|审议|寄|汇报|补在"
)
_CAUTION = re.compile(
    r"如果|万一|若|条件|能否|是否|不知|是不是|有机会|可能|希望|考虑|也许|再看|打算|原则上|建议|暂定|视需要|看能不能|预计|也可以|应该|尽量|可以请|[?？]"
)
_NO = re.compile(
    r"先不|不会|不再|不需|不用|不能|没办法|没有办法|取消|暂缓|暂停|撤回|拒绝|停止|并非|并不|不一定|还没|不提供|已完成|之前就|原本|以往|过去|上次|上周|去年|每次|平常|通常|一直|当时|曾经|一般来讲|已经|已于|做完了|完毕"
)

_NEXT = re.compile(
    r"会后|事后|后续|会议(?:结束|之后)|开完会|回去|(?:明|后)天|下(?:个)?(?:礼拜|周|次|月)|本(?:周|月)|接下来|之后|届时|月底|工作[日天]"
)
_PAST = re.compile(
    r"当时|那时候|(?<!日)(?<!号)(?<!底)(?<!月)(?<!点)以前|之前的|过去|向来|以往|平常|每[一每]?(?:次|天|月|年|周|个礼拜)|去年|上次|昨[天日]|上个月|刚才|历次|已经|提供了|完成了|当初|办理过|曾经"
)
_DENIED = re.compile(
    r"不再|不必|不需|不会|不须|不要|不用|先不|无法|没办法|取消|撤销|拒绝|作废|暂缓|撤回|停办|不提供|没有必要|未通过|先别|暂时不"
)
_ROOM = re.compile(
    r"等一下|待会|简报(?:第|完|后)|[第这]一?页|发言|桌上|今天的(?:议程|流程)|现场|回答一下|补充一下|回到议题|接着请|刚刚|现在请|大家好|请各位看|大家看|先请|看一下|请教|接下来.*?讨论"
)
_DIRECT = re.compile(
    r"(?P<person>我(?!们|方|国)|我们|本部|本会|本局|本署|团队|部门)(?:这边|之后|也|再|接下来|后续|就|还|准备|一定|会后|预计|计划|另外){0,4}(?:来|要|将|负责|承诺|会(?!议|场|计|员|展)|回去|明天|下(?:个)?(?:周|星期|礼拜))"
)
_CONCRETE = re.compile(
    r"办理|宣导|推广|指派|协处|统筹|整合|整并|提醒|评核|交流|沟通|协调|整理|汇整|汇总|制作|主笔|发给|寄给|寄信|寄送|寄出|发送|通知|送交|传给|交付|回传|上网|上传|建置|更新|修正|调整|修订|改版|发函|联络|联系|提供|回覆|回复|逐点回应|发布|公开|公布|召开|提交|安排|邀请|完成|确认|交接|报告|印发|澄清"
)
_RECIPIENT = re.compile(
    r"给|各位|大家|委[员會]|[长务]官|用户|团队|线上|网[路络站上]|平台|专家|厂商|同[仁事]|主办|主责|单位|部门|主管|小组|代表"
)
_MATERIAL = re.compile(
    r"培训|行程|细节|场次|座谈|会议|工作坊|手续|信件|文字|规定|细部|网[页站]|专案|厂商|讲义|技能|窗口|决议|档案|代码|场地|验收|草案|名单|时程|手册|报告|合作|问题|表单|[资材]料|专[区案]|链接|连结|联络|讨论|草稿|简报|逐[字詞]|纪[录要]|文件|过程|流程|事项|意见|内容|成果|规划|申请|时间|资料|版本|设计|服务|讯息|公告|规则|纪录|安排|数据|通知|方案|报名|信息"
)
_BROAD = re.compile(
    r"会有(?:一[个些]|机会)|(?:会|要)(?:觉得|担心|认为|希望|考虑|有兴趣|想说|倾向|怀疑|建议)|(?:我|我们)(?:在|是|负责)(?:.{0,14})(?:业务|主管|部长|科长|目前负责)|例如|举例|好比|假设|譬如|比如"
)
_STALE = re.compile(
    r"来(?:说|介绍|解释|回应|提供意见)|负责的(?:业务|工作)|也有(?:再|在)?(?:召开|通知|提供)|用了|现行|之所以|已经|[有曾]请|要[来去]?(?:申请|登记)|表示感谢|以下说明|给你看|请[看问教]|公司是|说明几个|平时|本来就|提供.{0,8}服务|即刻处理"
)
_LOCAL_BREAK = re.compile(r"[，,](?![0-9]{3}(?:[^0-9]|$))")
_RETRACT = re.compile(r"(?:不再|取消|撤销|作废|先不|不用|撤回|无需|暂缓|不需要|别再|不必|先别)")


_CLAUSE = re.compile(r"[^。！？!?；;\n]+[。！？!?；;]?")


def _units(sentence):
    pos = 0
    for delim in _LOCAL_BREAK.finditer(sentence):
        if delim.start() > pos:
            yield pos, delim.start()
        pos = delim.end()
    if pos < len(sentence):
        yield pos, len(sentence)


def _is_meeting_discourse(unit, before, after, context):
    # Teams use the same future tense for agenda logistics and new promises.
    if re.search(
        r"(?:后续|会后).{0,18}(?:的成果|处理结果|进度如何|成果怎么样|成效如何|复盘)|"
        r"于.{0,14}日提出|以上报告[。！!]*$|都会跟|今天要讨论|今日议程|前于\d|近日已有|曾于|当时|已[在将有]|请[求愿]|要求.{0,4}(?:再)?提供.{0,10}之后|"
        r"(?:提供|提交).{0,18}(?:以后|之后)$|于.{0,6}日提出|欢迎|大家彼此|资料供|交由.{0,10}回应一下",
        unit,
    ):
        return True
    if re.search(
        r"(?:每个(?:礼拜|周)|定期|之前有|上回|当时|过去的做法|我们通常|过去是|原则上每|依规定|曾在|已于)",
        context,
    ) and not re.search(r"这次|本次|特别|下(?:个)?周|明天|会后我", unit):
        return True
    if re.search(
        r"(?:(?:开会|会议|结束)后|会后|以后|事后|下次|明天|工作天|下(?:个)?(?:周|星期|礼拜)|寄送|寄给|书面|逐字稿|发给|发出|邮件|交付)",
        unit,
    ):
        return False
    if re.search(
        r"再来(?:看|听|介绍)|要回去才|各位看|现在|大家看|先给|看我的|接着|接下来的议程|报告事项|"
        r"(?:现场|当场|画面|问题|脑力|小组)讨论|意見交流|意见交流|(?:今天|本次)的?(?:讨论|议程|会议中)|"
        r"举.{0,3}例|视窗|萤幕|麦克风|主持|召集人|发言|今天.{0,18}(?:简报|回应|报告)|"
        r"(?:请|会|由我来).{0,15}(?:补充|报告|讲解|回答|分享|讨论|确认一下|说明|做简报)(?:一下|议题|实[际施].*|进度|事项|几个事项|内容)?[。.！!]*$",
        unit,
    ):
        return True
    if re.search(
        r"分享完|结束的时[候間]|接下来进行|(?:等[一会]下|现场|小桌|暖身|分组|发言|今天|简报[完后]|白板)",
        before + after,
    ):
        return not bool(
            re.search(r"(?:寄|交付|书面|提交|我们将|发布|回复|修正|提供资料|下个月)", unit)
        )
    return bool(
        re.search(
            r"刚[才刚]|会议流程|这一场|这场会议.{0,12}(?:安排|参加)|目前有|排在|通常|常常|每(?:一|个)",
            context,
        )
        and re.search(r"举行|说明|报告|讨论|邀请|参加|联络|确认|提供", unit)
    )


def _proof(action):
    return bool(
        re.search(
            r"逐字|(?:提|回)复给|回覆给|寄给|交付|邮寄|要.{0,12}名单|整理.{0,12}(?:文件|报告|手册|给|资料)|"
            r"公开.{0,6}纪[录要]|我会主笔|日(?:前|内)|前.{0,8}(?:完成|提交)|会后.{0,22}(?:交流|联络|发布|补充|提供|寄|处理)|"
            r"会请.{0,25}讨论|会再(?:跟|和|与).{0,15}(?:讨论|确认|联系)|会(?:再)?(?:发布|安排|提供|提交|指派|调整|送出|更新|建置|修正)|"
            r"(?:由我|我们来)(?:参[加与]|制作|整合)|后续会|会再跟着|请.{1,18}(?:提供|办理|负责|协调|邀请|配合)|"
            r"会跟.{0,14}(?:调整|协调|修正|汇整)|会.{0,6}(?:公告|上传|联络|发出)|(?:下周|明天|下个礼拜).{0,16}(?:处理|确认|修改|讨论)",
            action,
        )
    )


_AFTER_ACTION = re.compile(
    r"(?:会后|会议结束|下次|后续|之后会|回去|明天|下(?:个)?(?:周|礼拜|星期)).{0,42}"
    r"(?:提供|通知|完成|发|提交|提出|安排|确认|沟通|交[付流]|回[复覆]|协调|公开|讨论|补[上在发充]|公告|办理|编修|处理|规划|修正|寄|送|配合|召开)"
)
_CONTRACT = re.compile(
    r"我(?:们)?(?:这边|也|后续|就|预计|先|回去|还|会后|再){0,3}(?:会(?!议|计|员|展)|将|要|下周|明天|下个礼拜|回去|来).{0,25}?"
    r"(?:召开|安排|办理|提供|邀请|讨论|公开|公布|提交|寄[出给送]|联系|联络|配合|发送|提报|交付|通知|整合|整理|确认|确定|建置|汇整|发函|指派|回覆|更新|调整|修订|盘点|整并|宣导|出席|推广|制作|修正|加强)"
)
_RESULT = re.compile(
    r"群组|表单|平台|报告|说明书|页面|意见|简报|网站|设计|服务|资料|流程|框架|方案|文字|工作坊|通讯|连[接结]|对方|课程|训练|时间|联络|网址|条件|规则|培训|通知|场地|单位|字稿|各位|大家|确认|修正|办理|具体|成果"
)


_VAGUE = re.compile(
    r"(?:这个|这件事|这个部分|这部分)?(?:我们|我|大家|这边)?"
    r"(?:(?:会后|后续|之后|一起|回去|先|会|再|稍后|事先)){1,5}"
    r"(?:跟进|处理|确认|提供|回应|回复|联系|联络|安排|讨论|调整|看看)(?:一下|一下子)?[。.！!？?]?"
)


def _step(unit, before, after, context):
    strong = _DELIVER.search(unit)
    act = strong or _WEAK.search(unit)
    if not act or len(unit) < 4:
        return None
    if _VAGUE.fullmatch(unit) or re.search(
        r"来作介绍|就会针对.{0,10}办理|现场讨论|我们会在这[边里].{0,18}报告|今天讨论的内容", unit
    ):
        return None
    lead = unit[: act.start()]
    if re.search(r"每(?:一|个|当|次).{0,18}(?:申请|通常|定期|都会)", context + lead):
        return None
    if _DENIED.search(unit) or _NO.search(lead) or _STALE.search(unit) or _BROAD.search(unit):
        return None
    if _is_meeting_discourse(unit, before, after, context) and not (
        _AFTER_ACTION.search(unit)
        and _CONTRACT.search(unit)
        and not _STALE.search(unit)
        and not _ROOM.search(unit)
        and not _PAST.search(unit)
    ):
        return None
    direct = _DIRECT.search(unit)
    post = _POST.search(unit)
    time = _TIME.search(unit)
    request = _REQUEST.search(lead) or re.search(
        r"(?:需要|再)?请.{1,20}(?:出席|参加|配合|通知)", unit
    )
    delegate = _DELEGATE.search(unit)
    marker = _FUTURE.search(
        re.sub(
            r"(?:委员会|协会|国发会|民会|记者会|公听会|工作会|部门例会|院会|会议|社会|有再)",
            "",
            lead,
        )
    )
    dated = bool(time and (marker or re.search(r"前|月底|中旬|下旬|最迟", lead)))
    # Recover arguments carried by a neighboring clause, but never cross a turn.
    include_prev = False
    if not (
        direct
        or post
        or request
        or delegate
        or dated
        or _CONTRACT.search(unit)
        or _AFTER_ACTION.search(unit)
    ):
        if (
            len(before) <= 56
            and before
            and not (_PAST.search(before) or _DENIED.search(before) or _BROAD.search(before))
        ):
            direct = _DIRECT.search(before)
            post = _POST.search(before)
            time = time or _TIME.search(before)
            include_prev = bool(direct or post or time and marker)
        if not include_prev and not (
            marker and (_proof(unit) or _RECIPIENT.search(unit) and _MATERIAL.search(unit))
        ):
            return None
    action = unit if not include_prev else before + "，" + unit
    later = _NEXT.search(action)
    if (_PAST.search(action) or _PAST.search(before) or _PAST.search(context)) and not (
        (later and re.search(r"后续|之后|会后|下周|明天|但是|接下来", action))
        or re.search(r"我们会(?:回复|回覆|再跟|提供|安排)", unit)
        and "过去" not in context
    ):
        return None
    if _DENIED.search(before) and not re.search(r"后续|之后|会后|但是|另外|下周", action):
        return None
    if _ROOM.search(action) and not re.search(r"会后|会议结束|十个工作|下周|下个礼拜|明天", action):
        return None
    if (
        re.search(r"简报之后|等一下|在场", before)
        and not later
        and re.search("流程|发言|简报|讨论|现场", unit)
    ):
        return None
    if _ROOM.search(before) and not (later or re.search(r"逐字|原稿|会再|寄送", unit)):
        return None
    if (
        re.search(
            r"(?<!将)(?<!会)(?:根据|目前|流程上|一般来说|每个|每年|我们公司的|在场的|通常)", action
        )
        and not later
    ):
        return None
    if after and _RETRACT.search(after[:18]):
        return None
    receiver = _RECIPIENT.search(action)
    obj = _MATERIAL.search(action)
    specific = _proof(action)
    delivery = _AFTER_ACTION.search(action)
    scheduled = _CONTRACT.search(action)
    if not (strong or obj or specific or (later and receiver) or delivery or scheduled):
        return None
    interest = bool(_CAUTION.search(unit) or _CAUTION.search(before))
    personal = bool(direct and direct["person"] == "我")
    value = 0
    value += 3 if _CONCRETE.search(action) else 1 if strong else 0
    value += 3 if direct else 2 if request or delegate else 0
    value += 3 if later else 2 if dated else 0
    value += 2 if obj else 0
    value += 1 if receiver else 0
    value += 1 if personal and later else 0
    value += (
        1
        if re.search(
            r"会后|会议结束|逐字稿|会再|将会|再寄|送出|主笔|会寄|会提供|下周|明天|前完成|前提交|会安排",
            action,
        )
        else 0
    )
    if interest:
        value -= 1
    if re.search(r"希望|建议|或许|假设|只要|经常|一直都是|视需要|有没有", unit):
        value -= 1
    if specific:
        value += 3
    if direct and re.search(r"(?:我会在|我会替|我再|我下|由我|我明天)", action):
        value += 1
    if re.search(r"时间|会议|提案", action) and not (
        post or specific or marker or request or delegate
    ):
        value -= 3
    if (
        "由于" in unit
        or re.search("已经|有收到|被选为|一律|拒绝|目前", context)
        and not (post or _DIRECT.search(unit) and specific)
    ):
        value -= 2
    if re.search(r"只要|目前的|提供.{0,8}的部分|后续关注|逐字稿.{0,5}有|可以.{0,10}参与", action):
        value -= 1
    if post and direct and specific:
        value += 1
    if (
        request
        and re.search(r"名单|手册|文件|联系|资料|给|时间|日期|报告|协助|盘点|确认|书面", action)
        and not re.search(r"当场|现场|马上|请大家看|帮忙看|回覆一下", action)
    ):
        value += 1
    if delivery and not _PAST.search(unit):
        value += 2
    if scheduled and (_RESULT.search(unit) or receiver or later):
        value += 2
    if dated and re.search(
        r"提供|寄|交付|提交|邀约|洽询|安排|办理|送出|送交|完成|公告|工作坊", action
    ):
        value += 2
    if (direct or delegate) and re.search(
        r"(?:(?:直接|会|来|再)整合|建置|设置|指派|汇整|更新|修订|跟[进踪]|邀集|新增|通知|协调|修正|整并)",
        action,
    ):
        value += 1
    if (
        re.search(
            r"很高兴|接着|请大家|召集人|这一个部分|来进行|当天|说明一下|这个时间|稍后|有机会|预计|希望",
            action,
        )
        and not delivery
    ):
        value -= 1
    if value < 8:
        return None
    if interest and not include_prev and before and len(before) < 64 and _CAUTION.search(before):
        include_prev = True
    if (
        not include_prev
        and before
        and len(before) < 36
        and re.search(r"明天|会后|下周|会议之后|礼拜|关于|有关|时间|月底", before)
    ):
        include_prev = True
    add_next = bool(
        after
        and len(after) <= 60
        and re.match(
            r"^(?:先?把|再|然后|并|提交|发给|寄给|传给|给|跟|向|于|等|来|最迟|会再|让|请.{1,12}提供|用|且|在.{0,8}前|希望.{0,10}前)",
            after,
        )
    )
    if interest:
        kind = "conditional"
    elif request and not direct:
        kind = "request"
    elif personal:
        kind = "personal"
    else:
        kind = "followup"
    return value, kind, include_prev, add_next


def strongest(text):
    view = text.translate(_SIGNALS)
    best = None
    for sent in _CLAUSE.finditer(view):
        parts = list(_units(sent[0]))
        for j, (lft, rgt) in enumerate(parts):
            prev = parts[j - 1][0] if j else lft
            nxt = parts[j + 1][1] if j + 1 < len(parts) else rgt
            unit = sent[0][lft:rgt].strip()
            before = sent[0][prev:lft].strip(",， ")
            after = sent[0][rgt:nxt].strip(",， ")
            rank = _step(unit, before, after, sent[0][max(0, lft - 62) : lft])
            if not rank:
                continue
            score, kind, use_prev, use_next = rank
            a = sent.start() + (prev if use_prev else lft)
            b = sent.start() + (nxt if use_next else rgt)
            while a < b and text[a].isspace():
                a += 1
            while a < b and text[b - 1].isspace():
                b -= 1
            if b - a > 200 or b <= a:
                continue
            if sent[0].endswith(("?", "？")):
                kind = "conditional"
            if best is None or score > best[0]:
                best = score, {"kind": kind, "quote": text[a:b], "start": a, "end": b}
    return best


def _later_change(turns, idx, description):
    later = turns[idx + 1 : idx + 5]
    for t in later:
        if t.get("part") != turns[idx].get("part"):
            break
        same = t.get("speaker") == turns[idx].get("speaker")
        body = t["text"].translate(_SIGNALS)
        if not _RETRACT.search(body):
            continue
        if same and re.search(
            r"(?:刚才|那件|这个任务|这项|上面|我说的|上一个).{0,18}(?:算了|不再|取消|撤回|不用|不要|先别)",
            body,
        ):
            return True
        targets = {term[0] for term in _MATERIAL.finditer(description.translate(_SIGNALS))} - {
            "过程",
            "问题",
            "时间",
            "事项",
            "讨论",
            "内容",
            "安排",
            "关于",
        }
        if any(
            target in body[max(0, m.start() - 12) : m.end() + 18]
            for m in _RETRACT.finditer(body)
            for target in targets
        ):
            return True
    return False


def ranked(turns, ignored):
    found = []
    for i, t in enumerate(turns):
        if (
            t["id"] in ignored
            or t.get("decision_line")
            or t.get("word", {}).get("table")
            or t.get("word", {}).get("group")
            or not re.search("[一-鿿]", t["text"])
        ):
            continue
        if candidate := strongest(t["text"]):
            score, meta = candidate
            tail = t["text"][meta["end"] : meta["end"] + 42].translate(_SIGNALS)
            if re.search(
                r"^(?:[，。； ,：:]*)(?:不过|但|后来|这件事|最终|最后|决定|改成|还是|刚才说的|先|又|现在){0,4}(?:取消|作废|撤回|不再|不用|不需要|暂缓|先别)",
                tail,
            ):
                continue
            if _later_change(turns, i, meta["quote"]):
                continue
            found.append((-score, i, {"ref": t["id"], **meta}))
    return [(-value, v) for value, _, v in sorted(found)]


def followup_cues(turns, ignored):
    # At most four primary excerpts. Lower-ranked clues require an explicit
    # expansion and never feed task proposals, due dates or signed approvals.
    best = ranked(turns, ignored)[:6]
    selected = [v for score, v in best[:4] if score >= 10]
    return selected, [v for _, v in best[len(selected) :]]


def historical_or_live(match):
    """Catch temporal prefixes and completed speech before treating dates as deadlines."""
    if not match:
        return False
    span = match[0].translate(_SIGNALS).lstrip("，。；：,;: ")
    name = match["name"].translate(_SIGNALS)
    if span.startswith("由于") or name in {
        "这个是",
        "就是",
        "这边是",
        "因为",
        "时间",
        "于时间",
        "今天是",
        "所以",
        "另外",
        "目前",
        "然后",
        "当时",
    }:
        return True
    if re.search(
        r"(?:今天|现在|刚刚|目前)(?:早上|上午|下午|中午|晚上)?[^，,。]{0,6}"
        r"(?:(?:看到|听到|提到|收到)的|整理出[来來]|整理了|已(?:于|经)?(?:提供|完成)|完成了|处理完|寄出(?:去)?了|提交了)",
        span,
    ):
        return True
    return bool(
        re.search(
            r"(?:会议(?:上|中)?|现场|当场|讨论时)(?:就|先|要|来|会|应该){0,3}(?:完成|处理)(?:这个|这件|该项|这个部分)(?:事|任务|内容)?"
            r"|(?:我来|由我来|现在来)(?:代为)?(?:主持|说明|介绍|报告|回应|接过|转交话筒|接手主持)",
            span,
        )
    )


def ambiguous_label(owner, turn):
    if not owner or not turn.get("heading_line") or owner != turn.get("original_speaker"):
        return False
    return bool(
        len(owner) < 2
        or owner.isdecimal()
        or re.search(
            r"[@＠/、]|^(?:主席|代表|同学|同學|演讲人|来宾|与会者|參與者|民眾|讲者|主讲人|某人|委員|老师|老師|提問者|工作人員|大家|本组|本組|团队|團隊|我們)(?:[0-9一二三四五六七八九十]*)$",
            owner,
        )
    )
