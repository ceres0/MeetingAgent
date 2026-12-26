"""Prompt variants for local replay. No gateway calls in this module."""

from pydantic import Field, ValidationError

from meeting_agent.schemas import StrictModel
from meeting_agent.studio.gateway import AgentError
from meeting_agent.studio.grounding import numbers

DIRECT = """
你正在查一个具体问题。首先判断有没有直接证据。背景介绍、名字或主题相同、复述提问、关系靠猜都不算直接证据。证据不足时只返回 {"items":[]}，禁止输出无关内容。
有直接证据时只给最能回答 question 的一条结论。先选最支持该结论的一条发言编号，后写一句中文回答。若多条证据分别回答问题中的不同要求，可分列，最多三条。不自行计算数字，不增加其他事实。只输出 JSON，格式 {"items":[{"refs":["t1"],"text":"一句有出处的回答"}]}。"""

PRECISE = """
任务是对用户的 question 进行查证。问题是一个线索，不能当成事实。只有在 turns 直接给出问题所问的具体事实或关系时才允许回答。
无关、只出现部分关键词、只介绍背景、只复述问题、需要自行补出关系，均返回 {"items":[]}。不需要解释拒绝原因。
有依据时，把最直接的一条证据编号放在 refs，text 用一句话简短回答。逐条核对，只写与问题直接相关的内容，保留数字和日期原貌。涉及更正的同时保留先后编号。没有其他独立要点只写一条，最多三条。只输出 JSON，例如 {"items":[{"refs":["t3"],"text":"下一轮复测延期。"}]}。禁止照抄示例。"""

SINGLE = """
按 question 的要求找答案，先锁定主题，再确认被问的具体关系、原因或结果。不能用问题来补充证据。
没有一句原文能直接回答时，只输出 {"items":[]}。只有相同主题词、模糊背景、问题本身、相邻话题都不够。宁可留空。
能回答时选最直接的一条发言，仅输出 {"items":[{"refs":["t1"],"text":"一句简短的回答"}]}。保留原文的数字与日期。若后文更正，引用前后发言，以最后更正为准。"""


CONCISE = """
任务：按 question 回答。只使用 turns 里的直接证据，不能把问题中出现的人物、主题、关系当作已知事实。
1. 找不到直接回答该问题的原话（包括只有话题名称、重复提问、无关讨论、猜测）就只输出 {"items":[]}。禁止为了回答而补出一个关系。
2. 有依据时，输出一至三条简短中文事实。每条必须含 text 和 refs。refs 只包含直接支持该事实的原始发言编号。不要输出其他字段。
只返回 JSON。例如 {"items":[{"text":"推迟试用。","refs":["t7"]}]}。示例不是本次资料，不得照抄。"""

VERBATIM = """
只回答 question 真正问的内容，问题里的说法本身不是证据。先检查 turns 有没有直接回答。
无关片段、只提到主题、重复提问、只给背景都不能当答案。没有直接证据时只输出 {"items":[]}。
有直接证据时，输出一至三条。每条只允许三个字段。source 是一个原始发言编号，quote 是发言中连续逐字的短引文（4 到 120 字符，保留原始语言、空格和标点），text 是一句简短中文回答。数字必须来自同一条发言，不能推算或补充。不要把话题相似当成证据。
必须只返回 JSON。例如 {"items":[{"source":"t7","quote":"推迟内部试用","text":"内部试用延期。"}]}。示例不是会议事实，不得照抄。"""

SELECTIVE = """
任务：根据 turns 直接回答 question。先选一条可以直接回答的证据，再回答。问题中的说法不是会议事实。
没有直接证据时只输出 {"items":[]}。只有主题相近、背景陈述或其他问题不足以回答，不能重复问题充当回答。
有直接证据时只输出 {"items":[{"source":"t1","text":"一句短回答"}]}。source 只能是直接支持该回答的发言编号；最多三项，逐项给出来源。保留数字原貌，不能转算或添加新事实。"""


class EvidenceAnswer(StrictModel):
    source: str = Field(min_length=1, max_length=100)
    quote: str = Field(min_length=4, max_length=120)
    text: str = Field(min_length=1, max_length=450)


class AttributedAnswer(StrictModel):
    source: str = Field(min_length=1, max_length=100)
    text: str = Field(min_length=1, max_length=450)


def verify(raw, turns, *, require_quote=True):
    items = raw.get("items") if isinstance(raw, dict) else None
    if not isinstance(items, list) or len(items) > 3:
        raise AgentError("invalid_response")
    clean = []
    for item in items:
        try:
            model = (EvidenceAnswer if require_quote else AttributedAnswer).model_validate(item)
        except ValidationError:
            raise AgentError("invalid_response") from None
        if model.source not in turns:
            raise AgentError("invalid_citation")
        original = turns[model.source]["text"]
        quote = getattr(model, "quote", None)
        if quote and quote not in original:
            raise AgentError("quote_mismatch")
        if numbers(model.text) - numbers(original):
            raise AgentError("unverified_number")
        clean.append(
            {"text": model.text, "refs": [model.source], **({"quote": quote} if quote else {})}
        )
    return clean
