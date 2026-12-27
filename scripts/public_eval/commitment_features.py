"""Content-only ranking features for human-review leads. No owner or calendar inference."""

import re

from meeting_agent.studio import spoken_work as rules

_ACTION = re.compile(
    r"寄送|寄给|发给|发送|发出|发函|送出|送交|通知|写信|传给|提交|交付|上传|上网|联系|联络|提供|回传|回[复覆]|"
    r"安排|邀请|邀集|指派|召集|召开|出席|汇报|印发|确认|确定|制作|拟定|起草|协调|检讨|回报|处理|宣传|跟进|"
    r"研拟|研议|说明|讨论|报告|回复|调整|公开|发布|公布|公告|建置|上线|盘点|整理|收集|搜集|蒐集|汇整|"
    r"汇总|制作|编修|提报|配合|协助|补充|更新|补上|修正|修改|修订|整合|办理|开会|参与|申请|完成|主笔|"
    r"审议|规划|交流|改版|回去|跟踪|设计|检查|训练|培训|拜会|检验|回应|推动|办理|补在|强化|加强"
)
_TENSE = re.compile(
    r"(?:将(?:由|在|依|以|于|会)?|(?<![发员协会部社会])会(?![场议员计展])|要|再|拟|预[定计]|计划|准备|负责)"
)
_SEND = re.compile(
    r"寄|传真|上传|联系|回覆|回复|提供|联络|发给|发送|送出|发出|送交|发函|提交|交付|通知|公布|发布|回传|印发|公开"
)
_AFTER = re.compile(r"会后|会议结束|会议之后|开完会|接下来会|后续|回去|事后|下次|之后会")
_TALK = re.compile(r"补充|报告|说明|介绍|讨论|分享|回答|发言|简报|参加|回应|讲一下|长话短说")
_EVIDENCE = re.compile(
    r"公文|电话|资料|文件|表格|文章|逐字|纪[录要]|手册|流程|讲义|更新|报告|草稿|表单|简报|方案|公[告开]|课程|链接|连结|信件|报告|邮件|决定|意[见向]|文[字件]|会议通知|名单"
)
_NOW = re.compile(
    r"当场|现在|今天|等一?下|正在|目前|刚才|刚刚|现场|待会|活动当天|开始|接下来|这边说明|先介绍|这张|第.{1,3}页|麦克风"
)
_ROUTINE = re.compile(
    r"每[一个天月年周次]|通常|经常|平常|定期|一律|以前|一般[来性]|照常|例行|一直|固定|负责的|业务|从事|平时|日常|其实都有|现行|职责|以往"
)
_DOUBT = re.compile(r"是不是|有没有|是否|能不能|可不可以|吗|可以.{0,2}吗|会不会|何时|请问|[?？]")
_FACT = re.compile(
    r"已[经于在將将有]|过去|先前|去年|昨天|之前[就有曾]|当初|上次|曾[经于]|[有曾]请|已[办做发]|(完成|办理|提供|通知)了|当时|日前"
)
_SPECIFIC = re.compile(
    r"明天|后天|下(?:个)?(?:周|月|礼拜|星期)|本(?:月|周)|(?:月底|月中|工作天)|尽快|最迟|(?:月|日|点|周[一二三四五六日])以?前"
)
_FIRM = re.compile(
    r"我(?:们|这边)?(?:就|一定|到时|也|后续|另外|再)?(?:会(?!议|员)|来(?!自)|将|负责|下(?:周|个)|明天|回去)"
)
_CUE = re.compile(
    r"^(?:然后|再|接着|并|也会|并会|让|给|交给|把|将|提报|跟|依据|送|上传|发给|寄|请|向|在|预计在)"
)


def vector(sentence, unit, lead, window, context):
    prior, after = window
    future = _TENSE.search(lead)
    talk = _TALK.search(unit)
    send = _SEND.search(unit)
    marker = _AFTER.search(context)
    date = _SPECIFIC.search(context)
    person = _FIRM.search(unit)
    req = rules._REQUEST.search(unit)
    fixed = rules._TIME.search(unit)
    timepoint = fixed or rules._TIME.search(prior)
    item = _EVIDENCE.search(context)
    return [
        float(bool(v))
        for v in (
            marker,
            _AFTER.search(unit),
            date,
            fixed,
            timepoint,
            person,
            _FIRM.search(prior),
            req,
            rules._DELEGATE.search(unit),
            future,
            send,
            _SEND.search(context),
            _ACTION.search(prior),
            _ACTION.search(after),
            item,
            rules._RECIPIENT.search(unit),
            rules._MATERIAL.search(unit),
            rules._CONCRETE.search(unit),
            _DOUBT.search(sentence),
            rules._CAUTION.search(context),
            rules._BROAD.search(context),
            _FACT.search(unit),
            _FACT.search(prior),
            _ROUTINE.search(context),
            talk,
            _NOW.search(unit),
            _NOW.search(prior + after),
            rules._DENIED.search(context),
            re.search(r"申请|例子|将来|大概|假设|觉得|希望|认为", unit),
            re.search(r"之前|之后|完成|结束", context),
            re.search(r"会再|会把|会在|要把|会请|要请|会跟", unit),
            re.search(
                r"当场|议程|开场|说明一下|以下|现在请|接下来请|接着请|大家好|请教|刚刚|在场|稍等|等一下|页",
                context,
            ),
            len(unit) < 8,
            len(unit) > 24,
            person and send,
            person and talk and not marker,
            req and talk,
            (date or timepoint) and future,
            marker and send,
            marker and item,
            person and item,
            re.search(
                r"办理|修改|发布|修正|制作|安排|邀请|举行|协助|调查|调整|计划|会议通知|汇整|整理|建置",
                unit,
            ),
        )
    ]


def features(text):
    mapped = text.translate(rules._SIGNALS)
    best = None
    for sent in rules._CLAUSE.finditer(mapped):
        chunks = list(rules._units(sent[0]))
        for i, (left, right) in enumerate(chunks):
            v = sent[0][left:right]
            if len(v) < 4 or not (m := _ACTION.search(v)):
                continue
            prior = sent[0][chunks[i - 1][0] : left - 1] if i else ""
            after = sent[0][right + 1 : chunks[i + 1][1]] if i + 1 < len(chunks) else ""
            if rules._DENIED.search(v) or re.search(r"^[^，。]{0,8}以上(?:是我的)?报告", v):
                continue
            context = prior + "，" + v + "，" + after
            flag = bool(_FIRM.search(v) or rules._REQUEST.search(v) or rules._DELEGATE.search(v))
            late = bool(_AFTER.search(context) or _SPECIFIC.search(context))
            mark = bool(_TENSE.search(v[: m.start()]) or _FIRM.search(prior))
            if not (flag or late or mark):
                continue
            if not (
                flag
                or late
                or _SEND.search(v)
                or rules._TIME.search(context)
                or _EVIDENCE.search(v)
            ):
                continue
            a = sent.start() + left
            b = sent.start() + right
            if (
                i
                and len(prior) < 60
                and (
                    rules._CAUTION.search(prior)
                    or _SPECIFIC.search(prior)
                    or _FIRM.search(prior)
                    or _AFTER.search(prior)
                    or len(v) < 10
                )
            ):
                a = sent.start() + chunks[i - 1][0]
            if after and len(after) < 60 and (_CUE.match(after) or len(v) < 10):
                b = sent.start() + chunks[i + 1][1]
            if b - a > 200:
                continue
            priority = (
                3 * flag
                + 2 * late
                + 2 * mark
                + 3 * bool(_SEND.search(v))
                + 2 * bool(_EVIDENCE.search(v))
                - 4 * bool(_NOW.search(v) or _FACT.search(v))
                - 2 * bool(_TALK.search(v))
            )
            if best is None or best[0] < priority:
                best = (priority, vector(sent[0], v, v[: m.start()], (prior, after), context), a, b)
    return best
