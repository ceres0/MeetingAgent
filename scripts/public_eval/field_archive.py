"""Read only explicitly listed public transcripts. Offline verification by default."""

import argparse
import hashlib
import json
import re
import time

import httpx

from scripts.public_eval.collect import ROOT, sha

HOME = ROOT / "data/local/studio-next-20261226"
CACHE = HOME / "sources"
OUT = HOME / "runs"
PUBLIC = ROOT / "docs/studio/field-validation"
KIND = {
    "history": r"https://www\.stats\.gov\.cn/sj/sjjd/202302/t202302\d\d_\d+\.html",
    "media": r"https://www\.info\.gov\.hk/gia/general/202[3-6]\d\d/\d\d/P\d{13}\.htm",
    "hk2": r"https://www\.info\.gov\.hk/gia/general/202[3-6]\d\d/\d\d/P\d{13}\.htm",
    "hk": r"https://www\.info\.gov\.hk/gia/general/202[3-6]\d\d/\d\d/P\d{13}\.htm",
    "earlier": r"https://www\.gwytb\.gov\.cn/xwdt/xwfb/xwfbh/202[012]\d\d/t\d{8}_\d+\.htm",
    "apa": r"https://www\.w3\.org/202[123]/[01]\d/[0-3]\d-apa-minutes\.html",
    "i18n": r"https://www\.w3\.org/202[123]/[01]\d/[0-3]\d-i18n-minutes\.html",
    "fed": r"https://www\.federalreserve\.gov/mediacenter/files/FOMCpresconf20(?:19|2[0-5])\d{4}\.pdf",
    "ir": r"https://static\.cninfo\.com\.cn/finalpage/202[456]-\d\d-\d\d/\d{10}\.[Pp][Dd][Ff]",
    "briefing": r"https://www\.gwytb\.gov\.cn/xwdt/xwfb/xwfbh/202[3456]\d\d/t\d{8}_\d+\.htm",
}


def path_for(source, url):
    if re.fullmatch(KIND[source], url) is None:
        raise ValueError("unexpected archive URL")
    name = url.split("/")[-1]
    if source in {"i18n", "apa"}:
        name = "-".join(url.split("/")[-3:])
    return CACHE / source / name


def fetch(client, source, url, expected=None):
    path = path_for(source, url)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.exists():
        digest = sha(path)
    else:
        limit = 8_000_000 if source in {"fed", "ir"} else 2_000_000
        time.sleep(2.2)
        body = bytearray()
        with client.stream("GET", url) as response:
            response.raise_for_status()
            for chunk in response.iter_bytes(chunk_size=65536):
                if len(body) + len(chunk) > limit:
                    raise ValueError("document too large")
                body.extend(chunk)
        if source in {"fed", "ir"}:
            if not body.startswith(b"%PDF-") or b"%%EOF" not in body[-2048:]:
                raise ValueError("invalid PDF response")
        elif b"<html" not in body[:4000].lower() or b"\0" in body:
            raise ValueError("invalid HTML response")
        digest = hashlib.sha256(body).hexdigest()
        if not expected or expected == digest:
            with path.open("xb") as dest:
                dest.write(body)
    if expected and digest != expected:
        raise ValueError("public document changed")
    return digest


def client():
    return httpx.Client(
        trust_env=False,
        follow_redirects=False,
        timeout=35,
        headers={
            "User-Agent": "MeetingStudioEvaluation/1.0 (noncommercial local research)",
            "Accept-Encoding": "identity",
        },
    )


def pinned(source, split=None):
    entries = json.loads((PUBLIC / f"{source}.json").read_text(encoding="utf-8"))
    seen = set()
    for entry in entries["files"]:
        if split and split != entry["split"]:
            continue
        path = path_for(source, entry["url"])
        if path in seen or sha(path) != entry["sha256"]:
            raise ValueError(f"duplicate or modified source: {path.name}")
        seen.add(path)
        yield entry, path


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source", choices=sorted(KIND), nargs="+")
    p.add_argument("--fetch", action="store_true")
    args = p.parse_args()
    for source in args.source:
        if args.fetch:
            manifest = json.loads((PUBLIC / f"{source}.json").read_text(encoding="utf-8"))
            with client() as c:
                for row in manifest["files"]:
                    fetch(c, source, row["url"], row["sha256"])
        print(source, len(list(pinned(source))))
