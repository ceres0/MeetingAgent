"""Bind the pre-existing deterministic sampler to entirely separate input manifests."""

import argparse
from contextlib import contextmanager
from unittest.mock import patch

from scripts.public_eval import route_inputs as original
from scripts.public_eval import route_pdf, route_web, transfer_pdf
from scripts.public_eval.blind_sample import norm
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha

HOME = transfer_pdf.HOME
SAMPLE = PUBLIC / "transfer-sample.json"
WEB = PUBLIC / "transfer-web.json"
WEB_PINS = PUBLIC / "transfer-web-archive.json"


@contextmanager
def web_sources():
    # Use exactly the prior extractor, with a new, non-overlapping manifest.
    old = route_web.LAYOUT | set(route_web.source_ids())
    with patch.multiple(route_web, LAYOUT=old, HOME=HOME, URLS=WEB, PINS=WEB_PINS):
        yield


def excluded():
    codes, names, history, seen, links, earlier = original.prior_issuers()
    raw = route_web.HOME / "test.json"
    if sha(raw.read_bytes()) != load(original.SAMPLE_FILE)["input"]:
        raise ValueError("earlier inputs changed")
    manifests = {"pdf": route_pdf.archive(), "web": load(route_web.PINS)}
    for _, kind, h, _, _, code, _, text in load(raw):
        ident = next(k for k, v in manifests[kind].items() if v == h)
        info, options = (route_pdf.pdf_options if kind == "pdf" else original.web_options)(ident, h)
        if info[0] != code or not any(answer == text for _, answer in options):
            raise ValueError("cannot bind prior issuer")
        names.add(info[1])
        codes.add(code)
        earlier.append(norm(text))
    for m in manifests.values():
        seen.update(m.values())
    return codes, names, history, seen, links, earlier


def collect():
    prior = excluded()
    with (
        web_sources(),
        patch.multiple(
            original,
            route_pdf=transfer_pdf,
            HOME=HOME,
            SAMPLE_FILE=SAMPLE,
            prior_issuers=lambda: prior,
        ),
    ):
        original.collect()
    if {r[5] for r in load(HOME / "test.json")} & prior[0]:
        raise ValueError("reused issuer")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--web", choices=("first", "fetch"))
    opts = p.parse_args()
    if opts.web:
        with web_sources():
            route_web.fetch(opts.web == "first")
    else:
        collect()
