"""In-memory meeting-local ranking. No cross-meeting state, no text leaves the process."""

import math
import re
from collections import Counter, defaultdict

from meeting_agent.studio import timed_evidence

_WORDS = re.compile(r"[A-Za-z0-9]+(?:'[A-Za-z]+)?|[\u3400-\u9fff]+")
_EN_STOP = set(
    """
a an the of for to at with in from on as is are was were do does did has have had
would will could can may should might must what why when how by and or be this that
these those it i me he she they we her him his their them you our your about any who
whom which where also both during between discuss discussion discussions discussion's
discussed regarding summarise summarize summary summaries tell explain describe
described meeting meetings transcript question answer think thought thinks say said
says regards whether according were some more if please regarding mentioned being
asked there been than then into but so just now like only yeah okay really uh um
disfmarker vocalsound pause
""".split()
)
_ZH_STOP = set(
    """
什么 哪些 还是 这个 这里 这样 我们 我想 你们 有没有 可以 一下 以及 他们 这些 怎么 为何 请问 想问 通过
多少 目前 方面 有没有 记者 朋友 请您 介绍 可能 进行 希望 问题 为什么 有关 已经 回答 谢谢 今天 是否 情况
这个 大家 相关 这次 关于 会议 具体 主要 如何 一个 刚才 还有 哪些 需要 负责
""".split()
)
_SINGLE = re.compile(r"[一-鿿]")
_EN_PARSE = re.compile(r"(?<!\w)[A-Z](?!\w)")
_ZH_PREFIX = re.compile(
    r"^(?:(?:请问|请|能否|这次|这场|本次|会议|帮我|给我|找一下|告诉我|关于|一下|说一下|说说|总结|概括|列出|介绍一下|这份|这些|具体|主要))+"
)
_ZH_SUFFIX = re.compile(
    r"(?:的情况|的内容|是什么|有哪些|是哪些|怎么样|是什么时候|什么时候|谁负责|是多少|如何|多少|吗|呢|了|是|的|请说明|谢谢|[?？。！!，, ])+$"
)


def stem(term):
    term = term.lower().removesuffix("'s")
    if not term.isalpha() or len(term) < 4:
        return term
    if len(term) > 5 and term.endswith("ies"):
        return term[:-3] + "y"
    if len(term) > 5 and term.endswith(("sses", "shes", "ches", "xes", "zes")):
        return term[:-2]
    if len(term) > 4 and term.endswith("s") and not term.endswith(("ss", "us", "is")):
        return term[:-1]
    if len(term) > 5 and term.endswith(("ing", "ed")):
        root = term[:-3] if term.endswith("ing") else term[:-2]
        if len(root) > 3 and root[-1] == root[-2] and root[-1] not in "lsz":
            root = root[:-1]
        return root
    return term


def terms(text):
    for match in _WORDS.finditer(text):
        word = match.group()
        if _SINGLE.match(word):
            for i in range(len(word) - 1):
                pair = word[i : i + 2]
                if pair not in _ZH_STOP:
                    yield pair
        elif word.casefold() not in _EN_STOP and len(word) > 1:
            yield stem(word)


def focused_text(question):
    return _ZH_SUFFIX.sub("", _ZH_PREFIX.sub("", question.strip())).strip()


def _speaker_query(question, turns):
    # Match a name or role using a boundary. A short user-supplied initial
    # only resolves against a unique one-letter suffix in a speaker label.
    names = {t["speaker"] for t in turns if t.get("speaker")}
    selected = set()
    for name in names:
        if len(name) > 1 and name.casefold() in question.casefold():
            if not name.isascii() or re.search(
                r"(?<!\w)" + re.escape(name) + r"(?!\w)", question, re.I
            ):
                selected.add(name)
    for initial in _EN_PARSE.findall(question):
        if initial in {"I"}:
            continue
        matches = [name for name in names if name.endswith(" " + initial) or name == initial]
        if len(matches) == 1:
            selected.add(matches[0])
    return selected


def query_in_text(question, text):
    query = focused_text(question)
    return bool(query and query.casefold() in text.casefold())


_RESPONSE_START = re.compile(
    r"^(?:(?:感谢|谢谢).{0,12}(?:关注|提问|问题)|谢谢[。，]|(?:这个问题|关于.{1,10}的问题)|我来回答)"
)


def answer_runs(turns):
    """Small paragraph groups within a single speaker and recording."""
    sections = []
    size = 0
    for i, t in enumerate(turns):
        if (
            not i
            or _RESPONSE_START.search(t["text"])
            or t.get("speaker") != turns[i - 1].get("speaker")
            or t.get("part") != turns[i - 1].get("part")
            or size >= 3200
        ):
            sections.append([])
            size = 0
        sections[-1].append(i)
        size += len(t["text"])
    return sections


class EvidenceIndex:
    def __init__(self, turns):
        self.turns = turns
        self.tf = [Counter(terms(t["text"])) for t in turns]
        self.length = [sum(tf.values()) for tf in self.tf]
        self.average = max(1, sum(self.length) / max(1, len(turns)))
        self.postings = defaultdict(list)
        for i, tf in enumerate(self.tf):
            for key in tf:
                self.postings[key].append(i)
        self.size = len(turns)

    def weights(self, q):
        return {
            k: math.log(
                1 + (self.size - len(self.postings[k]) + 0.5) / (len(self.postings[k]) + 0.5)
            )
            for k in dict.fromkeys(terms(q))
            if k in self.postings
        }

    def scores(self, question, *, context=0, phrases=0, people=0):
        n = self.size
        names = _speaker_query(question, self.turns)
        query = focused_text(question) or question.strip()
        weights = self.weights(query)
        frequency = [0.0] * n
        for key, weight in weights.items():
            for i in self.postings[key]:
                f = self.tf[i][key]
                norm = 1.4 * (0.38 + 0.62 * self.length[i] / self.average)
                frequency[i] += weight * (2.4 * f) / (f + norm)
        scores = frequency[:]
        lower = query.casefold()
        for i, turn in enumerate(self.turns):
            if lower and lower in turn["text"].casefold():
                scores[i] += max(1.5, sum(weights.values()) * 0.4)
            if turn.get("speaker") in names:
                scores[i] += people * max(1.0, frequency[i] * 0.6)
                if not weights:
                    scores[i] += 1.0
        if context:
            # Neighboring statements provide topical support; text from another
            # file never lends weight to the beginning of a new recording.
            for i, t in enumerate(self.turns):
                if not scores[i]:
                    continue
                bonus = 0.0
                for direction in (-1, 1):
                    distance = 0
                    for j in range(i + direction, i + direction * 7, direction):
                        if not 0 <= j < n or t.get("part") != self.turns[j].get("part"):
                            break
                        distance += len(self.turns[j]["text"])
                        if distance > 1400:
                            break
                        bonus += frequency[j] / (1 + abs(j - i) * 0.55 + distance / 380)
                scores[i] += context * bonus
        if phrases:
            ordered = list(terms(query))
            pairs = set(zip(ordered, ordered[1:], strict=False))
            for i, turn in enumerate(self.turns):
                if not frequency[i] or not pairs:
                    continue
                words = list(terms(turn["text"]))
                found = pairs.intersection(zip(words, words[1:], strict=False))
                scores[i] += phrases * sum(
                    (weights.get(a, 0) + weights.get(b, 0)) / 2 for a, b in found
                )
        return scores

    def support(self, question, order):
        """Check evidence mass, including missing query words in the denominator.

        A single high BM25 score may just be a shared background word. Give
        60% of the weight to the strongest individual passage, 40% to the
        whole meeting. This is a lexical guard, not a probability.
        """
        query = focused_text(question) or question
        keys = set(terms(query))
        if not order:
            return 0.0
        if query.casefold() in self.turns[order[0]]["text"].casefold():
            return 1.0
        names = _speaker_query(question, self.turns)
        if any(n.casefold() == query.casefold() for n in names):
            return 1.0
        if not keys:
            return 0.0
        weight = {
            key: 1 + min(2, math.log((self.size + 1) / (1 + len(self.postings.get(key, ())))))
            for key in keys
        }
        present = sum(weight[k] for k in keys if k in self.postings)
        speaker_terms = set(terms(" ".join(names)))
        best = max(
            sum(
                weight[k]
                for k in keys
                if k in self.tf[i] or (self.turns[i].get("speaker") in names and k in speaker_terms)
            )
            for i in order[:5]
        )
        return (0.6 * best + 0.4 * present) / sum(weight.values())

    def _answer_order(self, question, order, scored):
        # Only activate on multi-answer speech. Keep eligibility and the raw
        # evidence IDs unchanged, and use a weak second-level contribution.
        if len(order) < 2 or len(question) < 30:
            return order
        if sum(bool(_RESPONSE_START.search(t["text"])) for t in self.turns) < 2:
            return order
        groups = answer_runs(self.turns)
        idx = EvidenceIndex(
            [{"text": " ".join(self.turns[i]["text"] for i in group)} for group in groups]
        )
        group_scores = idx.scores(question, phrases=0.2)
        peak = max(group_scores)
        if not peak:
            return order
        before = scored[order[0]]
        support = {i: group_scores[g] / peak for g, group in enumerate(groups) for i in group}
        # Secondary signals only reorder the original top five. Broad
        # context must never displace a directly matching fifth passage.
        return (
            sorted(order[:5], key=lambda i: -(0.75 * scored[i] / before + 0.25 * support[i]))
            + order[5:]
        )

    def _distinct_lead(self, question, order, scored, mass):
        """A long question can contain more background than its actual request.

        Promote just one quotation, never its weaker neighbors. Require a
        meaningful margin and several terms exclusive to the leading passage.
        A repeated question alone is not a response.
        """
        if self.size < 5 or len(order) < 2 or mass < 0.18:
            return False
        best = order[0]
        if scored[order[1]] > 0.45 * scored[best]:
            return False
        turn = self.turns[best]["text"]
        if re.search(r"[？?](?:[。！!\s]|谢谢)*$", turn):
            return False
        keys = set(terms(question))
        if len(keys) < 20:
            return False
        rare = {
            t
            for t in keys & self.tf[best].keys()
            if _SINGLE.match(t) and len(self.postings[t]) == 1
        }
        # Four overlapping bigrams can all be the same name. Remove the
        # strongest continuous Chinese phrase before counting corroboration.
        if len(rare) < 5:
            return False

        def independent(text):
            strongest = max(
                (len(rare & set(terms(clause))) for clause in re.findall(r"[一-鿿]{2,}", text)),
                default=0,
            )
            return len(rare) - strongest >= 4

        return independent(question) or independent(turn)

    def candidates(self, question, limit=6, reranker=None):
        rows, enough, _ = self.lookup(question, limit, reranker)
        return rows, enough

    def lookup(self, question, limit=6, reranker=None, *, allow_lead=False, use_clock=False):
        self.other_times = []
        chinese = bool(_SINGLE.search(question))
        # Short replies benefit from speaker cues; long topical turns benefit
        # more from the adjacent discussion. Never use source identity here.
        context = 0.08 if chinese else 0.5 if self.average > 25 else 0.15
        scored = self.scores(question, people=1, phrases=0.2 if chinese else 0.45, context=context)
        order = [i for i in sorted(range(len(scored)), key=lambda j: -scored[j]) if scored[i] > 0]
        support = self.support(question, order)
        enough = support >= (0.27 if chinese else 0.35)
        if (
            allow_lead
            and not enough
            and chinese
            and reranker is None
            and self._distinct_lead(question, order, scored, support)
        ):
            return [self.turns[order[0]]], True, True
        if enough and reranker is not None:
            order = reranker.reorder(question, self.turns, order, scored)
        elif enough and chinese:
            order = self._answer_order(question, order, scored)
        if enough and not chinese and self.average < 20 and len(order) > 1:
            # Do not expand or discard the evidence shortlist. A brief
            # repetition of the question rarely contains the answer.
            def substance(i):
                text = self.turns[i]["text"]
                contiguous = query_in_text(question, text)
                length = 0.5 + 0.5 * min(1.0, self.length[i] / 15)
                return scored[i] * (
                    1.0 if contiguous else length * (0.78 if text.rstrip().endswith("?") else 1.0)
                )

            if reranker is None:
                initial = sorted(order[:5], key=lambda i: -substance(i))
                if (
                    use_clock
                    and timed_evidence.eligible(self.turns, question)
                    and not _speaker_query(question, self.turns)
                    and not query_in_text(question, self.turns[initial[0]]["text"])
                ):
                    alternate = timed_evidence.reorder(self, question, order, scored, initial[0])
                    if timed_evidence.distinct(self.turns, initial, alternate[:5]):
                        self.other_times = [self.turns[i] for i in alternate[:limit]]
                # A wider time spread can lose relevant results. Always keep the
                # initial answer unless the reader explicitly switches views.
                order[:5] = initial
        return [self.turns[i] for i in order[:limit]], enough, False

    def search(self, question, limit=6, *, reranker=None):
        ranked, enough = self.candidates(question, limit, reranker)
        return ranked if enough else []


def excerpt_for_question(turn, question, budget=320):
    """Keep the displayed passage anchored even if the hit is beyond the first screen."""
    text = turn["text"]
    if len(text) <= budget:
        return text
    search = set(terms(question))
    best, at = (-1, -1), 0
    starts = {0, len(text) - budget}
    starts.update(range(0, max(1, len(text) - budget), max(1, budget // 5)))
    starts.update(
        m.end()
        for m in re.finditer(r"(?<=[。？！])|(?<=[.?!])\s+", text)
        if m.end() <= len(text) - budget
    )
    for start in sorted(starts):
        fragment = text[start : start + budget]
        score = (
            len(search & set(terms(fragment))),
            int(start == 0 or text[start - 1] in "。！？.?! "),
        )
        if score > best:
            best = score
            at = start
    return ("…" if at else "") + text[at : at + budget] + ("…" if at + budget < len(text) else "")
