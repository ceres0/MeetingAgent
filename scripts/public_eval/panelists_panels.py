"""Cross-company panels and team discussions, registered before page collection."""

import argparse
import re
from collections import Counter
from contextlib import contextmanager
from unittest.mock import patch
from urllib.parse import urlsplit

from scripts.public_eval import anchor_panels as prior
from scripts.public_eval import scope_index
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require

HOME = scope_index.HOME.parent / "panelists-v1"

INDEX = PUBLIC / "panelists-panels.json"
OUT = PUBLIC / "panelists-panel-archive.json"
PROGRESS = HOME / "public-pages"
PIN = "476c164420b4e88ace8e4347e1af886ac77b18b83aec311a9284d23e3ed6ecd2"
ALLOW = re.compile(
    r"https://(?:www\.10000link\.com/news/(?:analysis|research|marketing)/[0-9]{9,18}|news\.d1cm\.com/20[12][0-9]{10,12}\.shtml|developer\.aliyun\.com/article/[1-9][0-9]{4,8}|www\.sohu\.com/a/[0-9]{6,12}_[0-9]{3,12}|www\.36kr\.com/p/[0-9]{6,18}|www\.gaiaworks\.cn/post/[A-Za-z0-9_-]+\.html|www\.autohome\.com\.cn/finance/20[12]\d{3}/\d+\.html)|"
    r"https://(?:www\.(?:autohome\.com\.cn/news/20[12]\d{3}/\d+\.html|chinaventure\.com\.cn/news/\d+-20[12]\d{5}-\d+\.html|thepaper\.cn/newsDetail_forward_\d+|huxiu\.com/article/\d+\.html|yicai\.com/news/\d+\.html|pingwest\.com/a/\d+|leiphone\.com/category/[a-zA-Z0-9_-]+/[a-zA-Z0-9_-]+\.html|eeo\.com\.cn/20[12]\d/\d{4}/\d+\.shtml|jiemian\.com/article/\d+\.html|nbd\.com\.cn/articles/20[12]\d-\d\d-\d\d/\d+\.html|tmtpost\.com/\d+\.html|donews\.com/news/detail/\d+/\d+\.html|ithome\.com/0/\d+/\d+\.htm|c114\.com\.cn/[a-z\d]+/\d+/[a-zA-Z0-9_-]+\.html|doit\.com\.cn/p/\d+\.html)|news\.pedaily\.cn/20[12]\d{3,5}/\d+\.shtml|(?:finance|tech|auto)\.sina\.com\.cn/[a-zA-Z0-9_/-]+/20[12]\d-\d\d-\d\d/(?:doc|detail)-[a-z0-9]+\.shtml|auto\.gasgoo\.com/[nN]ews/20[12]\d{3}/[a-zA-Z\d]+\.shtml|m\.ebrun\.com/[0-9]{5,7}\.html|www\.ebrun\.com/20[12]\d{5}/[0-9]{5,7}\.shtml|www\.foodaily\.com/articles/\d+|www\.woshipm\.com/[a-zA-Z0-9_-]+/[0-9]+\.html|www\.qbitai\.com/20(?:18|19|2[0-6])/[0-1]\d/\d+\.html|www\.geekpark\.net/news/\d+|auto\.gasgoo\.com/(?:News|news)/20[12]\d/[01]\d/[a-zA-Z0-9]+\.shtml|www\.tuoluo\.cn/article/detail-\d+\.html)"
)


def urls():
    require(sha(INDEX.read_bytes()) == PIN, "different page registry")
    data = load(INDEX)
    seen = {
        url.lower()
        for study in (
            "anchor",
            "balance",
            "scope",
            "round",
            "turns",
            "trio",
            "executive",
            "summit",
            "industry",
            "dialogues",
            "roundtables",
            "briefings",
            "operators",
        )
        for url in load(PUBLIC / (study + "-panels.json"))
    }
    seen.update(
        u.lower()
        for name in (
            "summit",
            "industry",
            "dialogues",
            "roundtables",
            "briefings",
            "operators",
            "panelists",
        )
        for u in re.findall(r"https://[^)>\s]+", (PUBLIC / (name + "-plan.md")).read_text())
    )
    require(
        len({u.lower() for u in data}) == len(data) == 366
        and data == sorted(data)
        and not any(v.lower() in seen for v in data)
        and all(ALLOW.fullmatch(v) for v in data)
        and max(Counter(urlsplit(u).hostname for u in data).values()) <= 80,
        "unlisted page",
    )
    return data


def access_screen(raw):
    """A successful HTTP status can still be a site refusal."""
    patterns = (
        "正在进行安全检测",
        "访问过于频繁",
        "请完成人机验证",
        "请完成安全验证",
        "当前访问受限",
        "您访问过于频繁",
        "请完成下方验证",
        "验证后继续访问",
        "请先完成安全验证",
        "检测到您的访问异常",
        "Just a moment...",
        "Attention Required! | Cloudflare",
    )
    return any(v.encode() in raw for v in patterns)


def limited(retrieve, folder):
    """Treat an explicit interstitial as a refusal for the entire origin."""

    def transfer(*args):
        digest, stop = retrieve(*args)
        if digest in prior.ERRORS:
            return digest, stop
        require(bool(re.fullmatch("[0-9a-f]{64}", digest)), "bad material reference")
        file = folder / (digest + ".html")
        require(
            file.is_file() and not file.is_symlink() and file.stat().st_size <= prior.LIMIT,
            "invalid page",
        )
        body = file.read_bytes()
        require(sha(body) == digest, "unexpected page")
        return ("policy", True) if access_screen(body) else (digest, stop)

    return transfer


@contextmanager
def reader():
    """Process-local, single threaded CLI. Do not modify the original study archive."""
    with patch.multiple(
        prior,
        INDEX=INDEX,
        OUT=OUT,
        PROGRESS=PROGRESS,
        PIN=PIN,
        urls=urls,
        retrieve=limited(prior.retrieve, PROGRESS),
    ):
        yield prior


def archive():
    with reader() as r:
        return r.archive()


def read(index):
    with reader() as r:
        return r.read(index)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group()
    g.add_argument("--fetch", action="store_true")
    g.add_argument("--register", action="store_true")
    a = p.parse_args()
    if a.register or a.fetch:
        with reader() as r:
            r.fetch(a.register)
    print(len(archive()), "page receipts")
