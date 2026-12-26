"""Rebuild the frozen main table from a full clone and verified local inputs.

No network or downloads. Only fixed, already present public product revisions are
read from git. The evaluator and the tracked example manifests come from this tree.
"""

import argparse
import hashlib
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from scripts.public_eval.bootstrap import PUBLIC, verify
from scripts.public_eval.collect import HOME, ROOT, sha
from scripts.public_eval.summarize import generate, load, write

REVISIONS = {
    "baseline": "cc8cd4195af1d7690b9825ad3d551f25ae8517d3",
    "candidate": "d97e9d33f76bb5552f698c9aca1895654570cfa8",
}
PRIMARY = ["academic", "committee", "mot", "vcsum", "scenario", "opendev", "bank"]


def check_inputs():
    cfg = load(PUBLIC / "freeze.json")
    for folder, key in [(PUBLIC, "hashes"), (ROOT / "scripts/public_eval", "evaluator")]:
        for name, checksum in cfg[key].items():
            if sha(folder / name) != checksum:
                raise ValueError(f"source drift: {name}")
    return cfg


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def snapshot(temp, revision, expected):
    src = temp / "src"
    names = git("ls-tree", "-r", "--name-only", revision, "src/meeting_agent").decode().splitlines()
    for name in names:
        if not (name.endswith(".py") or name.startswith("src/meeting_agent/web/")):
            continue
        path = temp / name
        if not path.resolve().is_relative_to(src.resolve()):
            raise ValueError("unexpected path")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(git("show", revision + ":" + name))
    checksum = hashlib.sha256(
        b"".join(p.read_bytes() for p in sorted((src / "meeting_agent/studio").glob("*.py")))
    ).hexdigest()
    if checksum != expected:
        raise ValueError("wrong studio revision")
    return src


def launch(product, mode, *args):
    env = {
        "PATH": os.environ["PATH"],
        "PYTHONPATH": str(product),
        "HOME": str(product.parent),
        "PYTHONUTF8": "1",
        "PYTHONNOUSERSITE": "1",
        "HF_HUB_OFFLINE": "1",
        "TRANSFORMERS_OFFLINE": "1",
    }
    if "STUDIO_DATASETS" in os.environ:
        env["STUDIO_DATASETS"] = os.environ["STUDIO_DATASETS"]
    if "STUDIO_VCSUM" in os.environ:
        env["STUDIO_VCSUM"] = os.environ["STUDIO_VCSUM"]
    subprocess.run(
        [sys.executable, "-m", f"scripts.public_eval.{mode}", *args], cwd=ROOT, env=env, check=True
    )


def deterministic(obj):
    """Remove machine-dependent measurements only."""
    if isinstance(obj, dict):
        return {
            k: deterministic(v) for k, v in obj.items() if k != "python" and not k.endswith("_ms")
        }
    return obj


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--name", default="replay")
    p.add_argument("--workers", default=3, choices=range(1, 7), type=int)
    p.add_argument("--dev-only", action="store_true")
    args = p.parse_args()
    if not args.name.isalnum():
        p.error("choose an alphanumeric name")
    runs = HOME / "runs"
    paths = [runs / (args.name + k) for k in ("Base", "New")]
    out = runs / (args.name + "Comparison.json")
    if out.exists() or any(p.exists() for p in paths):
        p.error("choose a fresh --name to preserve the earlier run")
    config = check_inputs()
    splits = ["dev"] if args.dev_only else ["train", "dev", "test"]
    for key in ("qmsum", "vcsum", "mot", "bank", "opendev", "debian", "w3c"):
        verify(None, key)
    for (arm, revision), folder in zip(REVISIONS.items(), paths, strict=True):
        expected = config[arm]["code"]
        with tempfile.TemporaryDirectory(prefix="meeting-replay-") as stage:
            src = snapshot(Path(stage), revision, expected)
            prefix = ["--run", folder.name, "--frozen", expected]
            for domains, parts in (
                (PRIMARY, splits),
                (["debian", "w3c"], [s for s in splits if s != "train"]),
            ):
                launch(
                    src,
                    "score",
                    *prefix,
                    "--workers",
                    str(args.workers),
                    "--corpora",
                    *domains,
                    "--splits",
                    *parts,
                )
            for split in splits:
                launch(src, "intake", *prefix, "--split", split)
                if split != "train":
                    launch(src, "negative_controls", *prefix, "--split", split)
    aggregate = generate(*paths, splits)
    write(out, aggregate)
    if not args.dev_only and deterministic(aggregate) != deterministic(
        load(PUBLIC / "paired.json")
    ):
        raise SystemExit("Replay differs. Retained the new comparison for inspection.")
    print("verified", out.name)


if __name__ == "__main__":
    main()
