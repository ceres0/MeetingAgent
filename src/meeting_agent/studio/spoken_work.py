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
團团 閱阅
""".split()
_SIGNALS = str.maketrans({s[0]: s[1] for s in _PAIRS})
_POST = re.compile(
    r"会后|会议(?:结束|之后|以后)|散会后|开完会|后续|回去|下次会议|下一次会议|事后|下次工作|后会再"
)
_TIME = re.compile(
    r"明天|后天|最迟|尽快|月底|(?:上|下|本|这)(?:个)?(?:周|礼拜|月|星期)|"
    r"(?:周|礼拜|星期)[一二三四五六日天]|[零一二三四五六七八九十0-9]+[ \t]*(?:月(?:底|中)?|日|号|个?工作[天日])"
)
_PROMISE = re.compile(
    r"(?P<who>我们|我|本部|本局|本署|本会|团队|这边)(?:这边|再来|后续|回来|回去|接下来|等下|之后|再|也|就|还|将|届时|预计|另外|一定|会后){0,4}"
    r"(?:会(?!议|计|员|展|场|有可能)|将|承诺|负责|(?:回去|下个|下周|明天|后天|再|来)(?=.{0,12}(?:整理|交付|提交|讨论|联络|寄|发|提供|修改|确认|送|跟进|完成)))"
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
    r"汇总|整理|汇整|写出|提交|回[复覆]|回应|告知|通知|联络|联系|修订|修正|查证|核对|编修|编写|更新|改版|交付|邀集|邀请|安排|召集|召开|设立|筹组|制作|主笔|启用|实作|完成"
)
_WEAK = re.compile(
    r"补充|跟进|报告|协助|处理|办理|宣传|参加|讨论|研议|调整|确认|整合|建置|回报|上线|联系|说明|规划|出席|修改|调查|推进|收集|审议|寄|汇报|补在"
)
_OBJECT = re.compile(
    r"名单|人员|窗口|材料|清单|经费|内容|报告|事项|措施|办法|意见|日期|时间|名称|进度|预算|平台|链接|连结|手册|"
    r"简报|资讯|计划|流程|网站|专案|场次|文件|资料|逐字|会议|纪[录要]|记录|方案|讨论|说明会|数据|联络|指引|公告|消息|邮件|信件|"
    r"工作坊|新闻|活动|表格|规划|调查|公文|草案|问题|建议|讲座|刊物|版本|清册|表单|同仁|主任|小组|各位|大家|给你|给您|给他|给我|线上|网路|网络|清楚|验证|功能|测试|合作"
)
_CAUTION = re.compile(
    r"如果|万一|若|条件|能否|是否|不知|是不是|有机会|可能|希望|考虑|也许|再看|打算|原则上|建议|暂定|视需要|看能不能|预计|也可以|应该|尽量|可以请|[?？]"
)
_NO = re.compile(
    r"先不|不会|不再|不需|不用|不能|没办法|没有办法|取消|暂缓|暂停|撤回|拒绝|停止|并非|并不|不一定|还没|不提供|已完成|之前就|原本|以往|过去|上次|上周|去年|每次|平常|通常|一直|当时|曾经|一般来讲|已经|已于|做完了|完毕"
)
_LIVE = re.compile(
    r"等一下|待会|稍等|现在请|请问|简报第|大家好|这一页|这一张|下一个|接着请|请教|不晓得|刚刚|麦克风|便利贴|在场|请看|说明一下|补充一下|分享一下|请到|接下来请|发言|当场|给大家.{0,5}分钟|谢谢大家"
)
_CLAUSE = re.compile(r"[^。！？!?；;\n]+[。！？!?；;]?")
_DELIM = re.compile(r"[^，,。；;！？!?]+")


def strongest(text):
    view = text.translate(_SIGNALS)
    best = None
    for sent in _CLAUSE.finditer(view):
        previous = ""
        prev_start = 0
        for span in _DELIM.finditer(sent[0]):
            unit = span[0].strip()
            start = sent.start() + span.start()
            stop = sent.start() + span.end()
            before, begin = previous, prev_start
            previous, prev_start = unit, start
            strong = _DELIVER.search(unit)
            verb = strong or _WEAK.search(unit)
            if not verb or len(unit) < 4:
                continue
            lead = unit[: verb.start()]
            if _NO.search(lead) or _NO.search(unit[verb.end() : verb.end() + 7]):
                continue
            direct = _PROMISE.search(unit)
            delegation = _DELEGATE.search(unit)
            request = _REQUEST.search(lead)
            after = _POST.search(unit)
            when = _TIME.search(unit)
            named = _OBJECT.search(unit)
            pending = _FUTURE.search(lead)
            inherited = (
                not (direct or request or delegation or after or when)
                and len(before) < 65
                and (_PROMISE.search(before) or _POST.search(before) or _TIME.search(before))
            )
            if inherited:
                if _NO.search(before):
                    continue
                after = after or _POST.search(before)
                when = when or _TIME.search(before)
                direct = direct or _PROMISE.search(before)
                start = begin
            if not (
                direct
                or delegation
                or request
                or after
                or when
                and (pending or "前" in unit or "底" in unit)
            ):
                continue
            if _LIVE.search(unit) and not (
                after or when and re.search(r"明天|下(?:个)?(?:礼拜|周|星期)|工作天", unit)
            ):
                continue
            if direct and re.search(
                r"会(?:觉得|认为|希望|建议|遇到|担心|怀疑|想到|倾向|需要|变成)", unit
            ):
                continue
            if (
                re.search(
                    r"来(?:说明|介绍|谈|回应|补充|参加)|负责的|负责.{0,8}业务|提供参考|供大家参考|请参考|请参阅|欢迎|比如|举例",
                    unit,
                )
                and not after
            ):
                continue
            if not (strong or named or len(unit) >= 12 and (after or when)):
                continue
            score = (
                (3 if strong else 1) + (3 if direct else 0) + (2 if delegation or request else 0)
            )
            score += 3 if after else 0
            score += 2 if when else 0
            score += 2 if named else 0
            score += 1 if pending else 0
            soft = _CAUTION.search(unit) or _CAUTION.search(before) or sent[0].endswith(("?", "？"))
            if soft:
                score -= 1
            if _CAUTION.search(before) and len(before) < 70:
                start = begin
            if stop - start > 200 or score < 6:
                continue
            if request and not direct:
                kind = "request"
            elif soft:
                kind = "conditional"
            elif direct and direct["who"] == "我":
                kind = "personal"
            else:
                kind = "followup"
            if best is None or score > best[0]:
                while start < stop and text[start].isspace():
                    start += 1
                while stop > start and text[stop - 1].isspace():
                    stop -= 1
                best = (
                    score,
                    {"kind": kind, "quote": text[start:stop], "start": start, "end": stop},
                )
    return best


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
            found.append((-score, i, {"ref": t["id"], **meta}))
    return [v for _, _, v in sorted(found)[:6]]
