"""Evidence alignment across a bounded, chronological window.

For each consecutive piece of a claim, compare coverage with and without a
particular speaker or cited set. Match local spans independently so a change
of topic order is harmless. Store no text in public annotations or caches.
"""

import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass
from math import log1p

from meeting_agent.studio.meaning import _FOLD

# One-to-one folds preserve provenance. Never use indices in a normalized
# string to slice the original UI text.
FORMS = str.maketrans(
    "麼兩讓為說發應時設開術過資訊帶經國內從鴻裡這會還樣來沒別嗎電聯們隻條個関認員動產業臺關機際統維聲況傾貴編題導藉實專則處辦體結達據價調頁試後變門陽創續廣給點準確營與寫優總傳將當銷謝簡義務網場議風險負責團減單購費運學計爭財該屬對無執權現織萬請構於項驗評響間類職語進許層師尋線園銀農規連選攜願績雲練講決狀勞撥諮歸質製問鎖繫擔擴訂見幫錯額脈論數衝測檢區種覺離詞車適卻眾須託階識媽艙爲協彙愛預換擊係備隊貿趨麗幣飯錢護異圖報",
    "么两让为说发应时设开术过资讯带经国内从鸿里这会还样来没别吗电联们只条个关认员动产业台关机际统维声况倾贵编题导借实专则处办体结达据价调页试后变门阳创续广给点准确营与写优总传将当销谢简义务网场议风险负责团减单购费运学计争财该属对无执权现织万请构于项验评响间类职语进许层师寻线园银农规连选携愿绩云练讲决状劳拨咨归质制问锁系担扩订见帮错额脉论数冲测检区种觉离词车适却众须托阶识妈舱为协汇爱预换击系备队贸趋丽币饭钱护异图报",
)
FORMS.update(str.maketrans("戶帳淨閱檔廠嚴戰標", "户账净阅档厂严战标"))
LETTER = re.compile(r"[a-z0-9一-鿿%]")
PUNCT = re.compile("[,。!?;:\n]")
GENERIC = set(
    "我们 你们 他们 这个 那个 大家 公司 本公 司的 以及 通过 未来 目前 相关 方面 一个 可以 主要 需要 这是 进行 就是 所以 因为 有些 关于 人员 项目 以后 现在 有一 已经 这样 可能 如果 时候 还有 还是 什么 刚才 应该 不会 有的 情况 对于 其中 其他 信息 发展 工作 具有 问题 业务 企业 自己 怎么 这些 怎么 认为 提到 表示 介绍 说明 直接 针对 希望 关注 提问 回答 回复 答复 领导 如果 是否 讨论 没有 例如".split()
)


def folded(s):
    return (
        unicodedata.normalize("NFKC", s)
        .casefold()
        .translate(_FOLD)
        .translate(FORMS)
        .replace("计画", "计划")
    )


@dataclass(frozen=True)
class Surface:
    text: str
    positions: list[int]
    part: list[int]

    def span(self, lo, hi):
        return self.positions[lo], self.positions[hi - 1] + 1


def surface(text):
    letters = []
    locations = []
    clauses = []
    part = 0
    for i, orig in enumerate(text):
        for ch in folded(orig):
            if LETTER.fullmatch(ch):
                # Fold a plan as a word, never all occurrences of painting.
                if (
                    ch == "画"
                    and letters
                    and letters[-1] == "计"
                    and clauses[-1] == part
                    and i == locations[-1] + 1
                ):
                    ch = "划"
                letters.append(ch)
                locations.append(i)
                clauses.append(part)
            elif PUNCT.fullmatch(ch):
                part += 1
    return Surface("".join(letters), locations, clauses)


def shingles(view):
    for i in range(len(view.text) - 1):
        if view.part[i] == view.part[i + 1]:
            yield i, view.text[i : i + 2]


@dataclass(frozen=True)
class Match:
    turn: int
    covered: int
    weight: float
    longest: int
    start: int
    end: int

    def ratio(self, total):
        return self.weight / max(total, 0.1)


@dataclass(frozen=True)
class Ranking:
    values: list[Match]
    total: float

    def top(self, allowed):
        return next((v for v in self.values if v.turn in allowed), None)


class Alignment:
    def __init__(self, turns, cited):
        self.turns = turns
        self.windows = [surface(t["text"]) for t in turns]
        self.speakers = [folded(t.get("speaker") or "").strip() for t in turns]
        self.cited = frozenset(i for i, t in enumerate(turns) if t["id"] in cited)
        self.context = frozenset(range(len(turns))) - self.cited
        self.occurrences = defaultdict(lambda: defaultdict(list))
        for i, row in enumerate(self.windows):
            for p, word in shingles(row):
                self.occurrences[word][i].append(p)

    def rank(self, clause):
        query = surface(clause)
        unique = set()
        places = defaultdict(list)
        weights = Counter()
        total = 0.0
        for p, word in shingles(query):
            links = self.occurrences.get(word)
            if not links:
                continue
            for i, locations in links.items():
                if len(locations) <= 12:
                    places[i].extend((p, k) for k in locations)
            if word in unique:
                continue
            unique.add(word)
            factor = 0.12 if word in GENERIC or not re.search("[一-鿿a-z]", word) else 1.0
            value = factor * log1p(len(self.turns) / len(links))
            total += value
            for i in links:
                weights[i] += value
        ranked = []
        for i, positions in places.items():
            a = self.windows[i]
            # Dynamic programming over aligned bigrams. Punctuation ends a run.
            runs = {}
            best = (0, 0)
            for p, k in positions:
                size = runs.get((p - 1, k - 1), 1) + 1
                runs[p, k] = size
                if size > best[0]:
                    best = size, k + 2
            size, stop = best
            lo, hi = a.span(stop - size, stop)
            count = len({p for p, k in positions if query.text[p : p + 2] not in GENERIC})
            ranked.append(Match(i, count, float(weights[i]), size, lo, hi))
        ranked.sort(key=lambda v: (-v.weight, -v.longest, v.turn))
        return Ranking(ranked, total)

    def mark(self, m, kind="anchor"):
        return {
            "ref": self.turns[m.turn]["id"],
            "start": m.start,
            "end": m.end,
            "kind": kind,
            "cited": m.turn in self.cited,
        }
