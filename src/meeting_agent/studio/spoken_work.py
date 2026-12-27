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
雙双 數数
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
    r"提供|发给|发送|发出|发布|寄给|寄出|寄信|寄送|发函|送出|送交|送到|传给|传送|上传|回传|公开|公布|公告|"
    r"汇总|整理|汇整|写出|提交|回[复覆]|回应|告知|通知|联络|联系|交流|指派|设置|修订|修正|查证|核对|编修|编写|更新|改版|交付|邀集|邀请|安排|召集|召开|设立|筹组|制作|主笔|启用|实作|完成"
)
_WEAK = re.compile(
    r"协调|沟通|协处|参加|盘点|编制|改成|补充|跟进|报告|协助|处理|办理|宣传|参加|讨论|研议|调整|确认|整合|建置|回报|上线|联系|说明|规划|出席|修改|调查|推进|收集|审议|寄|汇报|补在"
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
    r"当时|那时候|以前|之前的|过去|向来|以往|平常|每[一每]?(?:次|天|月|年|周|个礼拜)|去年|上次|昨[天日]|上个月|刚才|历次|已经|提供了|完成了|当初|办理过|曾经"
)
_DENIED = re.compile(
    r"不再|不必|不需|不会|不须|不要|不用|先不|无法|没办法|取消|撤销|拒绝|作废|暂缓|撤回|停办|不提供|没有必要|未通过|先别|暂时不"
)
_ROOM = re.compile(
    r"等一下|待会|简报(?:第|完|后)|[第这]一?页|发言|桌上|今天的(?:议程|流程)|现场|回答一下|补充一下|回到议题|接着请|刚刚|现在请|大家好|请各位看|大家看|先请|看一下|请教|接下来.*?讨论"
)
_DIRECT = re.compile(
    r"(?P<person>我(?!们|方|国)|我们|本部|本会|本局|本署|团队|部门)(?:这边|之后|也|再|接下来|后续|就|还|准备|一定|会后|预计|计划|另外){0,4}(?:来|将|负责|承诺|会(?!议|场|计|员|展)|回去|明天|下(?:个)?(?:周|星期|礼拜))"
)
_CONCRETE = re.compile(
    r"整理|汇整|汇总|制作|主笔|发给|寄给|寄信|寄送|寄出|发送|通知|送交|传给|交付|回传|上网|上传|建置|更新|修正|调整|修订|改版|发函|联络|联系|提供|回覆|回复|逐点回应|发布|公开|公布|召开|办理|提交|安排|邀请|完成|确认|交接|报告|印发|澄清"
)
_RECIPIENT = re.compile(
    r"给|各位|大家|委[员會]|[长务]官|用户|团队|线上|网[路络站上]|平台|专家|厂商|同[仁事]|主办|主责|单位|部门|主管|小组|代表"
)
_MATERIAL = re.compile(
    r"名单|时程|手册|报告|合作|问题|表单|[资材]料|专[区案]|链接|连结|会议|联络|讨论|草稿|简报|逐[字詞]|纪[录要]|档案|文件|过程|流程|事项|意见|内容|成果|规划|申请|时间|资料|版本|设计|服务|讯息|公告|规则|纪录|安排|数据|通知|方案|报名|信息"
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


def _step(unit, before, after, context):
    strong = _DELIVER.search(unit)
    act = strong or _WEAK.search(unit)
    if not act or len(unit) < 4:
        return None
    lead = unit[: act.start()]
    if _DENIED.search(unit) or _NO.search(lead) or _STALE.search(unit) or _BROAD.search(unit):
        return None
    direct = _DIRECT.search(unit)
    post = _POST.search(unit)
    time = _TIME.search(unit)
    request = _REQUEST.search(lead) or re.search(
        r"(?:需要|再)?请.{1,20}(?:出席|参加|配合|通知)", unit
    )
    delegate = _DELEGATE.search(unit)
    marker = _FUTURE.search(lead)
    dated = bool(time and (marker or re.search(r"前|月底|中旬|下旬|最迟", lead)))
    # Recover arguments carried by a neighboring clause, but never cross a turn.
    include_prev = False
    if not (direct or post or request or delegate or dated):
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
            marker and (_RECIPIENT.search(unit) or "逐字" in unit) and _MATERIAL.search(unit)
        ):
            return None
    action = unit if not include_prev else before + "，" + unit
    later = _NEXT.search(action)
    if (_PAST.search(action) or _PAST.search(before) or _PAST.search(context)) and not (
        later and re.search(r"后续|之后|会后|下周|明天|但是|接下来", action)
    ):
        return None
    if _DENIED.search(before) and not re.search(r"后续|之后|会后|但是|另外|下周", action):
        return None
    if _ROOM.search(action) and not re.search(r"会后|会议结束|十个工作|下周|下个礼拜|明天", action):
        return None
    if _ROOM.search(before) and not later:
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
    if not (strong or obj or (later and receiver)):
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
    if value < 7:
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
            rank = _step(unit, before, after, sent[0][max(0, lft - 38) : lft])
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
        if (same or not t.get("speaker")) and re.search(
            r"(?:刚才|这个|那件|上面|我说的|上一个|不再|算了|先别)", body
        ):
            return True
        if any(m[0] in body for m in _MATERIAL.finditer(description.translate(_SIGNALS))):
            return True
    return False


def followup_cues(turns, ignored):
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
            if _later_change(turns, i, meta["quote"]):
                continue
            found.append((-score, i, {"ref": t["id"], **meta}))
    return [v for _, _, v in sorted(found)[:4]]
