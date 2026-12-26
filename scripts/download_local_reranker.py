"""Download public official model weights; no meeting input is accepted."""

import hashlib
import json
import os
from pathlib import Path

os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
os.environ["HF_HUB_DISABLE_XET"] = "1"
os.environ["DO_NOT_TRACK"] = "1"


def main():
    if Path("reports/reranker-v1/model-manifest.json").exists():
        raise FileExistsError(
            "Frozen model manifest exists; use the verified local model instead of replacing it"
        )
    from huggingface_hub import HfApi, snapshot_download

    repo = "BAAI/bge-reranker-v2-m3"
    revision = HfApi().model_info(repo).sha
    target = Path("runtime/models/bge-reranker-v2-m3")
    snapshot_download(
        repo_id=repo,
        revision=revision,
        local_dir=target,
        allow_patterns=[
            "config.json",
            "model.safetensors",
            "tokenizer.json",
            "tokenizer_config.json",
            "sentencepiece.bpe.model",
            "special_tokens_map.json",
        ],
        max_workers=3,
    )
    files = {}
    for path in sorted(target.iterdir()):
        if not path.is_file():
            continue
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(8 * 1024 * 1024), b""):
                digest.update(block)
        files[path.name] = {"sha256": digest.hexdigest(), "bytes": path.stat().st_size}
    manifest = {
        "repo_id": repo,
        "revision": revision,
        "files": files,
        "source": "https://huggingface.co/" + repo,
        "remote_code": False,
        "weights_format": "safetensors",
        "model_directory": str(target.resolve()),
    }
    with Path("reports/reranker-v1/model-manifest.json").open("x") as output:
        json.dump(manifest, output, indent=2)
        output.write("\n")
    print(json.dumps(manifest), flush=True)


if __name__ == "__main__":
    main()
