"""Read a fixed list of public text pages. No browser, script execution or embedded assets."""

import argparse
import re
import time
from collections import Counter
from urllib import robotparser
from urllib.parse import urlsplit

import httpx

from scripts.public_eval.anchor_index import HOME
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.field_archive import client
from scripts.public_eval.semantic_runner import save

INDEX = PUBLIC / "anchor-panels.json"
OUT = PUBLIC / "anchor-panel-archive.json"
PROGRESS = HOME / "public-pages"
PIN = "cc214744a9232cd89173c85327264971b5de20db34b9613a7655a674ad26d094"
LIMIT = 3_000_000
ALLOW = re.compile(
    r"https://(?:auto\.gasgoo\.com/(?:News|news)|(?:finance|tech)\.sina\.com\.cn/[a-z0-9_-]+|www\.yantai\.gov\.cn/art)/[a-zA-Z0-9_/-]+\.s?html?"
)
ERRORS = {"missing", "changed", "http", "network", "oversize", "policy", "type"}


def urls():
    require(sha(INDEX.read_bytes()) == PIN, "panel registry changed")
    data = load(INDEX)
    require(
        len(set(data)) == len(data) == 160
        and data == sorted(data)
        and all(ALLOW.fullmatch(v) for v in data),
        "not a listed public transcript",
    )
    return data


def archive():
    value = load(OUT)
    require(
        value["register"] == PIN
        and len(value["digests"]) == len(urls())
        and all(h in ERRORS or re.fullmatch("[0-9a-f]{64}", h) for h in value["digests"]),
        "incomplete panel acquisition",
    )
    return value["digests"]


def read(index):
    key = archive()[index]
    if key in ERRORS:
        return None
    f = PROGRESS / (key + ".html")
    require(not f.is_symlink() and f.stat().st_size <= LIMIT, "invalid cache file")
    raw = f.read_bytes()
    require(sha(raw) == key, "unexpected local page")
    return raw


def robots(session, domain):
    site = "https://" + domain + "/robots.txt"
    session.cookies.clear()
    try:
        with session.stream("GET", site, auth=None) as resp:
            if resp.status_code in (404, 410):
                return None
            if resp.status_code != 200:
                return False
            policy = bytearray()
            for v in resp.iter_bytes(16384):
                policy.extend(v)
                if len(policy) > 300000:
                    return False
        lines = policy.decode("utf-8-sig", "replace").splitlines()
        # Parse every line, including an empty file or a site's generic
        # fallback text. A successful response can contain no directives.
        # Failed retrieval and explicit refusal remain fail-closed.
        info = robotparser.RobotFileParser(site)
        info.parse(lines)
        return info
    except httpx.HTTPError:
        return False


def retrieve(session, url, site):
    agent = session.headers["User-Agent"]
    if site is False or (site and not site.can_fetch(agent, url)):
        return "policy", False
    wait = max(2.7, (site.crawl_delay(agent) or 0) if site else 0)
    if site and (rate := site.request_rate(agent)) and rate.requests:
        wait = max(wait, rate.seconds / rate.requests)
    time.sleep(wait)
    session.cookies.clear()
    body = bytearray()
    try:
        with session.stream("GET", url, auth=None) as resp:
            if resp.status_code in (401, 403, 429):
                return "policy", True
            if resp.status_code in (404, 410):
                return "missing", False
            if resp.status_code != 200:
                return "http", False
            if "html" not in resp.headers.get("content-type", "").lower():
                return "type", False
            for chunk in resp.iter_bytes(chunk_size=65536):
                if len(body) + len(chunk) > LIMIT:
                    return "oversize", False
                body += chunk
    except httpx.HTTPError:
        return "network", False
    if b"<html" not in body[:4096].lower() or b"\0" in body:
        return "type", False
    key = sha(body)
    dest = PROGRESS / (key + ".html")
    if not dest.exists():
        with dest.open("xb") as f:
            f.write(body)
    require(not dest.is_symlink() and dest.read_bytes() == body, "cache mismatch")
    return key, False


def fetch(register=False):
    records = urls()
    if register:
        require(not OUT.exists(), "cannot re-register")
    expected = None if register else archive()
    PROGRESS.mkdir(mode=0o700, parents=True, exist_ok=True)
    states = PROGRESS / "cursor.json"
    state = load(states) if states.is_file() else {"register": PIN, "codes": [], "blocked": []}
    codes = state["codes"]
    require(
        state["register"] == PIN and len(codes) <= len(records), "cache belongs to another study"
    )
    domains = {v: False for v in state["blocked"]}
    with client() as session:
        for i, url in enumerate(records):
            if i < len(codes):
                continue
            host = urlsplit(url).hostname
            if expected and expected[i] in ERRORS:
                key = expected[i]
            else:
                if host not in domains:
                    domains[host] = robots(session, host)
                key, block = retrieve(session, url, domains[host])
                if block:
                    domains[host] = False
                    state["blocked"].append(host)
            require(
                expected is None or expected[i] == key, "document no longer matches the archive"
            )
            codes.append(key)
            # The receipts are immutable. Only the local progress cursor advances.
            temp = PROGRESS / ("cursor-" + str(i) + ".json")
            save(temp, state)
            temp.replace(states)
            if (i + 1) % 8 == 0:
                print(i + 1, Counter(v if v in ERRORS else "ok" for v in codes), flush=True)
    if register:
        save(OUT, dict(register=PIN, digests=codes))
    require(codes == archive(), "different response codes")
    for i in range(len(records)):
        read(i)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    x = p.add_mutually_exclusive_group()
    x.add_argument("--register", action="store_true")
    x.add_argument("--fetch", action="store_true")
    a = p.parse_args()
    if a.fetch or a.register:
        fetch(a.register)
    print("public panel records", Counter(v if v in ERRORS else "ok" for v in archive()))
