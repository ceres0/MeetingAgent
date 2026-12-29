"""Fresh enterprise records. Reuse the pinned, rate-limited PDF collector."""

import argparse
from functools import lru_cache

from scripts.public_eval import confirm_pdf, exchange_pdf
from scripts.public_eval.blind_sources import PUBLIC, ROOT, load, sha

URLS = PUBLIC / "cross-pdf.json"
PINS = PUBLIC / "cross-pdf-archive.json"
RETRY = PUBLIC / "cross-recovered.json"
HOME = ROOT / "data/local/cross-v1"
CACHE = HOME / "pdf"
REFERENCE = HOME / "reference"
INDEX_SHA = "79333bed7abc8cbee3286a2fcf5792136d5c929d9f8e8438196e2b51005eb440"


@lru_cache(maxsize=1)
def excluded():
    return exchange_pdf.prior_ids() | frozenset(
        exchange_pdf.identity(u)[1] for u in exchange_pdf.urls()
    )


def urls():
    if sha(URLS.read_bytes()) != INDEX_SHA:
        raise ValueError("new roster")
    items = load(URLS)
    ids = {exchange_pdf.identity(u)[1] for u in items}
    if len(items) != len(ids) or len(ids) != 300 or ids & excluded():
        raise ValueError("duplicate, missing or known document")
    return items


def reader():
    mod = confirm_pdf.isolated_reader()
    mod.HOME, mod.CACHE, mod.REFERENCE = HOME, CACHE, REFERENCE
    mod.URLS, mod.PINS, mod.PROGRESS = URLS, PINS, CACHE / "retrieved.json"
    mod.INDEX_SHA, mod.LINK, mod.urls = INDEX_SHA, exchange_pdf.LINK, urls
    archive = mod.archive

    def effective():
        data = archive()
        if RETRY.exists():
            retry = load(RETRY)
            if set(retry) != {k for k, v in data.items() if v == "ConnectTimeout"}:
                raise ValueError("unregistered second request")
            data.update(retry)
        return data

    mod.archive = effective
    return mod


def recover():
    """A single later attempt only where no connection was established."""
    import json

    import httpx

    mod = reader()
    if RETRY.exists():
        raise ValueError("preserve first retry")
    failed = [u for u, h in mod.archive().items() if h == "ConnectTimeout"]
    out = {}
    with mod.client() as c:
        c.event_hooks = {"request": [mod.Throttle()]}
        for u in failed:
            try:
                out[u] = mod.one(c, u, None)
            except (httpx.HTTPError, ValueError) as exc:
                out[u] = type(exc).__name__
    with RETRY.open("x") as f:
        json.dump(out, f, sort_keys=True, indent=2)
        f.write("\n")
    print("recovered", sum(len(v) == 64 for v in out.values()), "of", len(out))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    src = p.add_mutually_exclusive_group()
    for name in ("first", "recover", "fetch", "reference", "check"):
        src.add_argument("--" + name, action="store_true")
    p.add_argument("--follow", action="store_true")
    a = p.parse_args()
    if a.recover:
        recover()
    elif a.first or a.fetch:
        reader().fetch(a.first)
    elif a.reference or a.check:
        reader().scan(a.reference, a.follow)
    else:
        print("held-out disclosures", len(urls()))
