"""Stratified, text-only sample of real meeting lines. No prediction feeds the selector."""

import hashlib
import json
import re
from collections import Counter, defaultdict

from scripts.public_eval.field_archive import PUBLIC
from scripts.public_eval.heading_archive import DEST, REV, sources

RULES = {
    "follow": r"(?:會議後|會後|開完會|散會後|會議結束|會議之後|會議結束後|下次會議|下一次會議|會後再)",
    "self": r"(?<![我])我(?:這邊|本人|回去|再|後續|之後|可能|到時候|稍後|接下來|也|可以|馬上|就)?(?:會|負責|來|承諾|將)(?!議|員|計)",
    "group": r"(?:我們|本部|本會|本局|這邊|團隊)(?:這邊|再|回去|之後|後續|再來|可能|稍後|接下來|也|可以|就)?(?:會|負責|承諾|將)(?!議|員|計)",
    "request": r"請.{0,16}(?:提供|整理|負責|回覆|補充|辦理|協助|處理|處理|研議|確認|交付)",
    "duty": r"由.{1,10}(?:負責|辦理|協助|協調|處理)|負責.{0,8}(?:辦理|整理|提交|撰寫|提供|確認)",
    "delivery": r"寄給|傳給|發給|交給|提供給|送給|開給|回傳|給各位|給大家|給你們|給您|給你看",
    "deadline": r"(?:(?:本|下|這)(?:個)?(?:週|禮拜|月)|明天|後天|月底|[\d]{1,2}月[\d]{1,2}日前).{0,18}(?:完成|上線|提供|交付|送出|討論|處理|確認|發送)",
}
RULES = {k: re.compile(v) for k, v in RULES.items()}
SEED = "spoken-work-v1"
LABELS = PUBLIC / "spoken-work-labels.json"
RICH = re.compile(
    r"(?:我(?:們|這邊)?(?:可以|再|這邊|之後|後續|再來|還|回去|也|就)?(?:會|來|負責|將)|"
    r"會後|會議後|會議結束|回去|後續|請.{1,8}(?:再|協助|負責))"
    r"[^。！？]{0,32}(?:整理|寄|傳|發給|寫|補充|提供|處理|回覆|回應|確認|調整|聯絡|聯繫|公告|通知|"
    r"送|下載|更新|給各位|給大家|公布|收集|彙整|上傳|修正|製作|修訂|報告|辦理|邀請)"
)
KNOWN = {"5170c72": 245, "4542851": 766, "103297e": 1081, "dea30fa": 478}


def token(oid, line):
    return hashlib.sha256(f"{SEED}/{REV}/{oid}/{line}".encode()).hexdigest()


def eligible(text):
    for index, raw in enumerate(text.splitlines(), 1):
        if raw.strip() and not raw.startswith((">", "#")):
            yield index, raw


def sample():
    counts = defaultdict(Counter)
    pools = defaultdict(lambda: defaultdict(list))
    for split, oid, body in sources(Counter()):
        for index, raw in eligible(body):
            group = next((k for k, r in RULES.items() if r.search(raw)), "ordinary")
            counts[split][group] += 1
            if KNOWN.get(oid[:7]) == index:
                counts[split]["previously_seen"] += 1
                continue
            row = (token(oid, index), oid, index)
            pools[split][group].append(row)
            if RICH.search(raw):
                pools[split]["specific"].append(row)
    chosen = {}
    for split, groups in pools.items():
        used = set()
        for group in (*RULES, "ordinary", "specific"):
            n = 32 if group == "ordinary" else 50 if group == "specific" else 24
            files = set()
            for key, oid, line in sorted(groups[group]):
                if key in used or oid in files:
                    continue
                used.add(key)
                files.add(oid)
                chosen[key] = (split, group, oid, line)
                if len(files) == n:
                    break
            if len(files) != n:
                raise ValueError(f"insufficient {split} {group} {len(files)}/{n}")
    if len(chosen) != 500:
        raise ValueError("invalid sample count")
    return chosen, dict(counts)


def inventory():
    selected, counts = sample()
    DEST.mkdir(parents=True, exist_ok=True)
    path = DEST / "commitment-sample.json"
    text = (
        json.dumps(
            {"source": REV, "counts": counts, "picked": selected}, ensure_ascii=False, indent=2
        )
        + "\n"
    )
    if path.exists() and path.read_text() != text:
        raise ValueError("sample changed")
    path.write_text(text)
    return selected, counts


if __name__ == "__main__":
    choices, counts = inventory()
    for split, stats in counts.items():
        print(split, len({o for s, g, o, i in choices.values() if s == split}), stats)
