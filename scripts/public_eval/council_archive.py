"""Read only listed Chinese meeting records. No headers, cookies or URL lists from PDFs."""

import argparse
import json
import re
import time

import httpx

from scripts.public_eval.blind_sources import PUBLIC, WORK, load, sha

CANDIDATES = PUBLIC / "council-selection.json"
MANIFEST = PUBLIC / "council-archive.json"
ROOT = WORK / "un-documents"
LIMIT = 5_000_000


def path(code, record):
    if not re.fullmatch(r"\d{4,5}", code) or not re.fullmatch(r"\d{7}", record):
        raise ValueError("invalid id")
    return f"/record/{record}/files/S_PV.{code}-ZH.pdf"


def write_download(client, fragment, target, expected):
    origin = "https://digitallibrary.un.org"
    url = origin + fragment
    for i in range(2):
        time.sleep(2.1)
        with client.stream("GET", url) as response:
            if not i and response.status_code in {301, 302, 303, 307, 308}:
                url = response.headers.get("location", "")
                endpoint = origin + "/nanna" + fragment
                if url.split("?")[0] != endpoint:
                    raise ValueError("unexpected redirection")
                continue
            response.raise_for_status()
            raw = bytearray()
            for piece in response.iter_bytes(65536):
                raw.extend(piece)
                if len(raw) > LIMIT:
                    raise ValueError("file limit")
            if not raw.startswith(b"%PDF-") or b"%%EOF" not in raw[-2048:]:
                raise ValueError("not a PDF")
            if expected and sha(raw) != expected:
                raise ValueError("changed record")
            with target.open("xb") as out:
                out.write(raw)
            return
    raise ValueError("missing file")


def archive(download):
    inputs = load(CANDIDATES)
    if len(inputs) != len(dict(inputs)) or len(inputs) > 87 or "9717" in dict(inputs):
        raise ValueError("invalid cohort")
    ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
    prior = load(MANIFEST) if MANIFEST.is_file() else None
    if not prior and not download:
        raise ValueError("first retrieval needs --fetch")
    records = {}
    errors = {}
    with httpx.Client(
        trust_env=False,
        follow_redirects=False,
        timeout=25,
        headers={
            "User-Agent": "MeetingStudioEvaluation/1.0 (local academic study)",
            "Accept-Encoding": "identity",
        },
    ) as client:
        for code, record in inputs:
            frag = path(code, record)
            if prior and code not in prior["files"]:
                errors[code] = prior["skipped"][code]
                continue
            target = ROOT / (code + ".pdf")
            expected = prior["files"][code] if prior else None
            try:
                if not target.exists() and download:
                    write_download(client, frag, target, expected)
                if target.stat().st_size > LIMIT:
                    raise ValueError("changed file size")
                digest = sha(target.read_bytes())
                if expected and digest != expected:
                    raise ValueError("changed file")
                records[code] = digest
                if len(records) % 10 == 0:
                    print("verified", len(records), flush=True)
            except (ValueError, httpx.HTTPError) as err:
                if prior:
                    raise
                errors[code] = type(err).__name__
                print("skipped", code, errors[code], flush=True)
    data = {"files": records, "skipped": errors, "input": sha(CANDIDATES.read_bytes())}
    if prior:
        if data != prior:
            raise ValueError("changed source cohort")
    else:
        with MANIFEST.open("x") as output:
            output.write(json.dumps(data, indent=2, sort_keys=True) + "\n")
    print("files", len(records), "skipped", len(errors), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true")
    archive(parser.parse_args().fetch)
