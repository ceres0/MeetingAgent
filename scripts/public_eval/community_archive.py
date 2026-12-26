"""Validate fixed public minute files. No external links or attachments are followed."""

import argparse
import hashlib
import json
import re
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from scripts.public_eval.field_archive import HOME, PUBLIC, client

ROOT = HOME / "community"
MANIFEST = PUBLIC / "community-files.json"
SOURCES = {
    "harmony": ("openharmony/community", 561),
    "eulertc": ("openeuler-mirror/tc", 98),
    "release": ("openeuler-mirror/release-management", 5),
    "compass": ("oss-compass/community", 7),
}


@dataclass(frozen=True)
class Entry:
    source: str
    index: int
    revision: str
    path: str
    blob: str
    size: int

    @property
    def key(self):
        return f"{self.source}-{self.index:03d}"

    @property
    def local(self):
        return ROOT / "documents" / self.source / (self.blob + Path(self.path).suffix.lower())

    @property
    def url(self):
        return (
            f"https://raw.githubusercontent.com/{SOURCES[self.source][0]}/{self.revision}/"
            + quote(self.path, safe="/-._")
        )

    @property
    def collection(self):
        return (
            self.source in {"compass", "release"}
            or "Consolidated_" in self.path
            or "年度纪要汇总" in self.path
        )

    @property
    def sidecar(self):
        return self.path.endswith("/ActionItems.md")

    @property
    def split(self):
        if self.source == "harmony":
            return "external"
        year = int(re.search(r"/(202\d)", self.path)[1])
        return (
            "dev"
            if year
            <= {"compass": 2023, "release": 2022, "eulertc": 2021 if self.collection else 2023}[
                self.source
            ]
            else "test"
        )

    def verify(self, data):
        header = b"blob " + str(len(data)).encode() + b"\0"
        if len(data) != self.size or hashlib.sha1(header + data).hexdigest() != self.blob:
            raise ValueError("unexpected public blob " + self.key)

    def text(self):
        data = self.local.read_bytes()
        self.verify(data)
        return data.decode("utf-8-sig")


def entries():
    manifest = json.loads(MANIFEST.read_text("utf-8"))
    if set(manifest) != set(SOURCES):
        raise ValueError("source mismatch")
    for k, (repo, count) in SOURCES.items():
        group = manifest[k]
        files = group["files"]
        rev = group["revision"]
        if group["repo"] != repo or len(files) != count or not re.fullmatch("[0-9a-f]{40}", rev):
            raise ValueError("changed repository")
        seen = set()
        for i, (name, digest, size) in enumerate(files):
            if (
                not 0 <= size <= 500000
                or not re.fullmatch("[a-f0-9]{40}", digest)
                or not name.lower().endswith((".txt", ".md"))
                or not re.search(r"meeting|minutes", name, re.I)
                or any(p in {".", "..", ""} for p in name.split("/"))
                or name in seen
            ):
                raise ValueError("unexpected file")
            seen.add(name)
            yield Entry(k, i, rev, name, digest, size)


def acquire(entry, session):
    if entry.local.exists():
        return
    time.sleep(1.25)
    with session.stream("GET", entry.url) as response:
        response.raise_for_status()
        data = bytearray()
        for chunk in response.iter_bytes(65536):
            if len(data) + len(chunk) > entry.size:
                raise ValueError("unexpected size")
            data.extend(chunk)
    entry.verify(data)
    entry.local.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
    with entry.local.open("xb") as f:
        f.write(data)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--sources", nargs="+", choices=sorted(SOURCES), default=list(SOURCES))
    p.add_argument("--fetch", action="store_true")
    p.add_argument("--collections", action="store_true")
    args = p.parse_args()
    counts = Counter()
    seen = set()
    with client() as session:
        for entry in entries():
            if entry.source not in args.sources or args.collections and not entry.collection:
                continue
            if args.fetch:
                acquire(entry, session)
            if entry.local.is_symlink():
                raise ValueError("unexpected symbolic link")
            contents = entry.text()
            counts.update(
                paths=1,
                empty=int(not contents.strip()),
                repeated=int(entry.blob in seen),
                collections=int(entry.collection),
                sidecars=int(entry.sidecar),
            )
            seen.add(entry.blob)
    print(json.dumps(counts))


if __name__ == "__main__":
    main()
