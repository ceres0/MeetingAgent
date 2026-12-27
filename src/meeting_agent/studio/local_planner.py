"""Optional local MLX tool chooser. Only server-generated options can be selected."""

import hashlib

REV = "3b1b1768f8f8cf8351c712464f906e86c2b8269e"
ASSETS = {
    "model.safetensors": "0e86d9677e519323849eac1bc272caae88567a481ff188c431f70be543d9995f",
    "tokenizer_config.json": "253153d0738ceb4c668d2eff957714dd2bea0b56de772a9fdccd96cbf517e6a0",
    "special_tokens_map.json": "76862e765266b85aa9459767e33cbaf13970f327a0e88d1c65846c2ddd3a1ecd",
    "config.json": "507a6701220524eb8b283425bf0856a9ae4f21f4052e563896ddd668994b1dc7",
    "tokenizer.json": "aeb13307a71acd8fe81861d94ad54ab689df773318809eed3cbe794b4492dae4",
    "model.safetensors.index.json": "1e3058d4ba4b04e4de35b74467725cbef90ff022198404218e48f21adc9cfa15",
}


def checked_model(root):
    if not root.is_dir() or {f.name for f in root.iterdir()} != ASSETS.keys():
        raise ValueError("expected the complete six-file Qwen directory")
    for name, expected in ASSETS.items():
        path = root / name
        if path.is_symlink() or not path.is_file():
            raise ValueError("unexpected model asset")
        with path.open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != expected:
                raise ValueError("local model fingerprint mismatch")
    from mlx_lm import load

    return load(
        str(root.resolve()), tokenizer_config={"trust_remote_code": False, "local_files_only": True}
    )
