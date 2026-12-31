"""Versioned HTML receipts and explicit paragraph boundaries. No browser execution."""

import re
from html.parser import HTMLParser

from scripts.public_eval import panelists_inputs as prior
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.panelists_panels import access_screen

HOME = prior.HOME.parent / "coverage-v1"
REGISTER = PUBLIC / "coverage-sources.json"
SAMPLE = PUBLIC / "coverage-sample.json"
DATA = HOME / "sample.json"


class Paragraphs(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.skip = []
        self.text = []
        self.lines = []

    def flush(self):
        line = re.sub(r"\s+", " ", "".join(self.text)).strip()
        if line:
            self.lines.append(line)
        self.text = []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript", "template", "svg", "iframe"):
            self.skip.append(tag)
        if not self.skip and tag in (
            "br",
            "p",
            "div",
            "h1",
            "h2",
            "h3",
            "li",
            "title",
            "section",
            "blockquote",
            "hr",
        ):
            self.flush()

    def handle_endtag(self, tag):
        if self.skip and self.skip[-1] == tag:
            self.skip.pop()
        if not self.skip and tag in (
            "p",
            "div",
            "h1",
            "h2",
            "h3",
            "li",
            "title",
            "section",
            "blockquote",
        ):
            self.flush()

    def handle_data(self, data):
        if not self.skip:
            self.text.append(data)


def paragraphs(digest):
    require(bool(re.fullmatch("[a-f0-9]{64}", digest)), "unregistered page")
    path = HOME / "pages" / (digest + ".html")
    require(not path.is_symlink() and path.stat().st_size <= 3000000, "invalid page")
    raw = path.read_bytes()
    require(sha(raw) == digest and not access_screen(raw), "source changed")
    parser = Paragraphs()
    try:
        body = raw.decode("utf-8-sig")
    except UnicodeError:
        body = raw.decode("gb18030")
    parser.feed(body)
    parser.close()
    parser.flush()
    return parser.lines


HOSTS = frozenset(
    """auto.ifeng.com chejiahao.autohome.com.cn finance.sina.com.cn m.leiphone.com
m.linkshop.com news.d1cm.com news.pedaily.cn wetuc.com www.10000link.com www.36kr.com
www.autohome.com.cn www.brandstar.com.cn www.chinaventure.com.cn www.cyzone.cn
www.geekpark.net www.iyiou.com www.pingwest.com www.tripvivid.com""".split()
)
TAG = re.compile(r"^([^：:\n]{1,36})[：:](.*)$")
MEDIA = re.compile(r"^(?:记者|媒体|提问|问|Q|记者问)\s*[0-9]*$")


def extract(lines, bounds):
    require(
        5 <= len(bounds) <= 9
        and sorted(set(bounds)) == bounds
        and 0 <= bounds[0]
        and bounds[-1] < len(lines),
        "boundaries",
    )
    names = []
    turns = []
    for a, b in zip(bounds, bounds[1:], strict=False):
        name, head = TAG.match(lines[a]).groups()
        name = re.sub(r"\s+", "", name)
        if MEDIA.fullmatch(name):
            name = "媒体提问"
        if name not in names:
            names.append(name)
        body = (head + "".join(lines[a + 1 : b])).strip()
        require(
            0 < len(body) <= 650 and not re.search(r"https?://|1[3-9]\d{9}|@|<\|", body),
            "invalid speech",
        )
        turns.append(["发言人" + chr(65 + names.index(name)), body])
    count = sum(len(x[1]) for x in turns)
    require(
        500 <= count <= 1420 and (len(names) >= 3 or len(names) == 2 and len(turns) >= 6), "excerpt"
    )
    return names, turns


def key(url):
    return sha(("coverage-21/" + url).encode())


def make_row(url, turns, kind):
    return [key(url), "panel", sha(canonical(turns)), [], [0, False, False, False, kind], turns]


def check(local=False):
    from urllib.parse import urlsplit

    archive = load(REGISTER)
    spec = load(SAMPLE)
    require(spec["register"] == sha(REGISTER.read_bytes()), "registry drift")
    old = {u.lower() for f in PUBLIC.glob("*-panels.json") for u in load(f) if isinstance(u, str)}
    urls = set()
    for url, digest in archive:
        require(
            urlsplit(url).hostname in HOSTS
            and re.fullmatch(r"https://[a-z0-9.-]+/[A-Za-z0-9_./-]+", url)
            and ".." not in url
            and url.lower() not in urls | old
            and re.fullmatch("[a-f0-9]{64}|missing|network|policy|type|http|oversize", digest),
            "bad registry",
        )
        urls.add(url.lower())
    ids = spec["entries"]
    require(
        len(ids) == len({x["page"] for x in ids})
        and [r["kind"] for r in ids] == [i % 2 for i in range(len(ids))]
        and ids == sorted(ids, key=lambda x: key(archive[x["page"]][0])),
        "schedule",
    )
    data = []
    for item in ids:
        url, digest = archive[item["page"]]
        bounds = item["bounds"]
        require(
            0 <= item["page"] < len(archive)
            and re.fullmatch("[a-f0-9]{64}", digest)
            and len(bounds) == len(item["lengths"]) + 1 == len(item["seats"]) + 1
            and 5 <= len(bounds) <= 9
            and bounds == sorted(set(bounds))
            and min(bounds) >= 0
            and all(0 < n <= 650 for n in item["lengths"])
            and 500 <= sum(item["lengths"]) <= 1420
            and 2012 <= item["year"] <= 2026
            and 1 <= item["group"] <= len(ids),
            "bad receipt",
        )
        if local:
            lines = paragraphs(digest)
            _, turns = extract(lines, bounds)
            row = make_row(url, turns, item["kind"])
            require(
                sha(canonical(lines)) == item["page_text"]
                and row[2] == item["speech"]
                and [len(t) for _, t in turns] == item["lengths"]
                and [s[-1] for s, _ in turns] == item["seats"],
                "source drift",
            )
            data.append(row)
    if local:
        require(load(DATA) == data and sha(DATA.read_bytes()) == spec["material"], "pair drift")
    return spec


if __name__ == "__main__":
    import argparse

    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--local", action="store_true")
    entries = check(cli.parse_args().local)["entries"]
    print(len(entries), "meetings", sum(len(x["seats"]) for x in entries), "turns")
