"""Verify pinned public corpora offline. Only --fetch enables anonymous public downloads.

No model inference, credentials, dataset scripts, notebooks or workspaces.
Use --sources qmsum vcsum for a small start. Optional local model weights are
explicit choices, never part of the default inventory.
"""

import argparse
import hashlib
import json
import re
import tempfile
import time
from pathlib import Path
from urllib.parse import urlparse
from zipfile import ZipFile

import httpx

from scripts.public_eval import mrda
from scripts.public_eval.collect import BANK_REVISION, HOME, QMSUM_REVISION, ROOT, sha
from scripts.public_eval.sources import BANK_ORIGINAL, DATA, DOMAINS, VCSUM, inventory

PUBLIC = ROOT / "docs/studio/real-validation"
VCSUM_REVISION = "8e51d72e4e6f3af4074fd5b260b6f6d2e75e86c7"
E5_REVISION = "761b726dd34fb83930e26aab4e9ac3899aa1fa78"
DEFAULT = ["qmsum", "vcsum", "bank", "mot", "opendev", "debian", "w3c", "mrda", "series"]
HOSTS = {
    "mot": "www.mot.gov.cn",
    "opendev": "meetings.opendev.org",
    "outofsample": "meetings.opendev.org",
    "press": "www.stats.gov.cn",
    "environment": "www.mee.gov.cn",
    "debian": "meetbot.debian.net",
    "series": "meetbot.debian.net",
    "w3c": "www.w3.org",
}


def load(name):
    return json.loads((PUBLIC / f"{name}.json").read_text(encoding="utf-8"))


def history():
    data = load("inventory")["corpora"]
    for name in ["debian", "w3c"]:
        data.update(load(name)["source"])
    return data


def checkout(client, url, path, expected, cap):
    if path.exists():
        if path.is_symlink() or (expected and sha(path) != expected):
            raise ValueError(f"Refusing to replace unexpected data in {path.name}")
        return False
    if client is None:
        raise FileNotFoundError(f"Missing {path.name}. See --fetch and --sources.")
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        staged = Path(temp) / "download"
        # Do not pass ambient tokens or cookies. Only the model hub requires redirects.
        client.cookies.clear()
        with client.stream(
            "GET", url, follow_redirects=url.startswith("https://huggingface.co/")
        ) as r:
            if r.status_code != 200:
                raise ValueError(f"Cannot retrieve {path.name} (HTTP {r.status_code})")
            with staged.open("xb") as f:
                for chunk in r.iter_bytes(65_536):
                    if f.tell() + len(chunk) > cap:
                        raise ValueError("Unexpected size")
                    f.write(chunk)
        if expected and sha(staged) != expected:
            raise ValueError(f"Source drift in {path.name}")
        staged.chmod(0o600)
        path.hardlink_to(staged)
    return True


def qmsum(client):
    if all((DATA / "QMSum/data" / name).is_dir() for name in DOMAINS.values()):
        return
    url = f"https://codeload.github.com/Yale-LILY/QMSum/zip/{QMSUM_REVISION}"
    archive = DATA / "qmsum.zip"
    checkout(client, url, archive, None, 100_000_000)
    allowed = re.compile(
        r"data/(?:Academic|Committee|Product)/(?:train|val|test)/[a-zA-Z0-9_.-]+\.json"
    )
    with ZipFile(archive) as z:
        for info in z.infolist():
            relative = info.filename.partition("/")[2]
            if not allowed.fullmatch(relative):
                continue
            if info.file_size > 2_000_000:
                raise ValueError("Oversize QMSum item")
            data = z.read(info)
            json.loads(data)
            target = DATA / "QMSum" / relative
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            if target.exists():
                if hashlib.sha256(data).hexdigest() != sha(target):
                    raise ValueError("QMSum files differ")
            else:
                with target.open("xb") as f:
                    f.write(data)


def archive_files(client, name):
    manifest = load("archives")[name] if name in {"mot", "opendev"} else load(name)["files"]
    for row in manifest:
        url = row["url"]
        if not url.startswith("https://") or urlparse(url).netloc != HOSTS[name]:
            raise ValueError("unexpected archive origin")
        file = Path(row["path"])
        if file.parent != Path("stats" if name == "press" else name) or not re.fullmatch(
            "[A-Za-z0-9_.-]+", file.name
        ):
            raise ValueError("unexpected archive filename")
        if name == "series" and not (DATA / file).exists():
            original = DATA / "debian" / file.name
            if original.is_file() and sha(original) == row["sha256"]:
                (DATA / file).parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                with (DATA / file).open("xb") as f:
                    f.write(original.read_bytes())
        if checkout(client, url, DATA / file, row["sha256"], 2_000_000):
            time.sleep(2.2)


def weights(name):
    if name == "e5":
        from meeting_agent.studio.semantic import TOKENIZER, WEIGHTS

        return (
            "Xenova/multilingual-e5-small",
            E5_REVISION,
            {"onnx/model_quantized.onnx": WEIGHTS, "tokenizer.json": TOKENIZER},
        )
    if name == "cross":
        from meeting_agent.studio.semantic import CROSS_REVISION, CROSS_TOKENIZER, CROSS_WEIGHTS

        return (
            "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1",
            CROSS_REVISION,
            {"onnx/model_qint8_arm64.onnx": CROSS_WEIGHTS, "tokenizer.json": CROSS_TOKENIZER},
        )
    if name == "qwen":
        return (
            "mlx-community/Qwen3-1.7B-4bit",
            "3b1b1768f8f8cf8351c712464f906e86c2b8269e",
            {
                "model.safetensors": "0e86d9677e519323849eac1bc272caae88567a481ff188c431f70be543d9995f",
                "tokenizer_config.json": "253153d0738ceb4c668d2eff957714dd2bea0b56de772a9fdccd96cbf517e6a0",
                "special_tokens_map.json": "76862e765266b85aa9459767e33cbaf13970f327a0e88d1c65846c2ddd3a1ecd",
                "config.json": "507a6701220524eb8b283425bf0856a9ae4f21f4052e563896ddd668994b1dc7",
                "tokenizer.json": "aeb13307a71acd8fe81861d94ad54ab689df773318809eed3cbe794b4492dae4",
                "model.safetensors.index.json": "1e3058d4ba4b04e4de35b74467725cbef90ff022198404218e48f21adc9cfa15",
            },
        )
    raise ValueError("unrecognized optional model")


def verify(client, source):
    if source in ("e5", "cross", "qwen"):
        repo, revision, files = weights(source)
        for name, key in files.items():
            url = f"https://huggingface.co/{repo}/resolve/{revision}/{name}"
            checkout(client, url, HOME / "models" / source / Path(name).name, key, 1_100_000_000)
        return
    if source == "environment":
        from scripts.public_eval.environment import check

        archive_files(client, source)
        listed = load("environment")
        actual = check(listed["files"])
        if any(listed[k] != actual[k] for k in ("counts", "signature", "files")):
            raise ValueError("unexpected meeting inputs")
        return
    if source == "press":
        from scripts.public_eval.press import check

        archive_files(client, source)
        listed = load("press")
        actual = check(
            [
                {"path": row["path"], "sha256": row["sha256"], "url": row["url"]}
                for row in listed["files"]
            ]
        )
        if any(listed[k] != actual[k] for k in ("counts", "signature", "files")):
            raise ValueError("question and response boundaries changed")
        return
    if source == "outofsample":
        archive_files(client, source)
        return
    if source == "series":
        archive_files(client, source)
        available = {f.name for f in (DATA / source).glob("debconf-*.log.txt")}
        if available != {Path(r["path"]).name for r in load("series")["files"]}:
            raise ValueError("unexpected series log")
        return
    if source == "mrda":
        checkout(client, mrda.URL, mrda.FILE, mrda.CHECKSUM, 62_000_000)
        if mrda.prepare() != load("mrda"):
            raise ValueError("ICSI annotation drift")
        return
    if source == "qmsum":
        qmsum(client)
    elif source == "vcsum":
        for name, checksum in load("inventory")["vcsum_files"].items():
            if not re.fullmatch("[a-z_]+[.]txt", name):
                raise ValueError("unexpected VCSum name")
            url = f"https://raw.githubusercontent.com/hahahawu/VCSum/{VCSUM_REVISION}/vcsum_data/{name}"
            checkout(client, url, VCSUM / name, checksum, 25_000_000)
    elif source == "bank":
        for name, checksum in BANK_ORIGINAL.items():
            url = f"https://huggingface.co/datasets/huuuyeah/meetingbank/resolve/{BANK_REVISION}/{name}.json"
            checkout(client, url, DATA / f"meetingbank-{name}.json", checksum, 100_000_000)
    else:
        archive_files(client, source)
    actual = inventory(DOMAINS if source == "qmsum" else [source])
    pinned = history()
    for name, result in actual.items():
        if result != pinned[name]:
            raise ValueError(
                f"Partition sizes or transcript/annotation hashes do not match in {name}"
            )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--fetch",
        action="store_true",
        help="Download missing inputs from the public sources subject to their terms.",
    )
    p.add_argument(
        "--sources",
        nargs="+",
        choices=[*DEFAULT, "outofsample", "press", "environment", "e5", "cross", "qwen"],
        default=DEFAULT,
    )
    args = p.parse_args()
    with httpx.Client(
        trust_env=False,
        timeout=httpx.Timeout(90, connect=20),
        headers={"User-Agent": "MeetingStudioEvaluation/1.0 (noncommercial local research)"},
    ) as client:
        for source in args.sources:
            verify(client if args.fetch else None, source)
            print("verified", source, flush=True)


if __name__ == "__main__":
    main()
