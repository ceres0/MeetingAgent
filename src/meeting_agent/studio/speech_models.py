"""Pinned optional weights. No implicit downloads and no model repository code."""

import hashlib
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urljoin, urlsplit


@dataclass(frozen=True)
class File:
    name: str
    size: int
    digest: str

    def verify(self, path: Path):
        if path.is_symlink() or not path.is_file() or path.stat().st_size != self.size:
            raise ValueError("speech_files")
        with path.open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != self.digest:
                raise ValueError("speech_digest")


@dataclass(frozen=True)
class Pack:
    directory: str
    credit: str
    source: str
    revision: str
    files: tuple[File, ...]

    def check(self, root: Path):
        directory = root / self.directory
        if directory.is_symlink():
            raise ValueError("speech_files")
        for item in self.files:
            item.verify(directory / item.name)
        return directory


SENSE = Pack(
    "sense",
    "SenseVoiceSmall · Alibaba / FunAudioLLM · sherpa-onnx int8 · FunASR Model License 1.1",
    "csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17",
    "2365baeacb507f821a0c8120fcee3d484dba7a07",
    (
        File("LICENSE", 71, "221c6df10b0931a5629adad671ea48fb7747e034c414b6d2bfa275bc3dd4ea17"),
        File(
            "tokens.txt", 315894, "f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc"
        ),
        File(
            "model.int8.onnx",
            239233841,
            "c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51",
        ),
    ),
)
PARAKEET = Pack(
    "parakeet",
    "Parakeet TDT 0.6B v2 · NVIDIA · sherpa-onnx int8 · CC BY 4.0",
    "csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8",
    "c71fb9dd741f3f98f5149db796c59affd29341f3",
    (
        File(
            "tokens.txt", 9384, "ec182b70dd42113aff6c5372c75cac58c952443eb22322f57bbd7f53977d497d"
        ),
        File(
            "decoder.int8.onnx",
            7257753,
            "4d097bae3bac5c96018d5293ba39f1b657296102b142affda40378f38b020f41",
        ),
        File(
            "joiner.int8.onnx",
            1739080,
            "77a29f3e5ac7d37074e0af465391b80f314015d5b97f0f90c6c7767f1d56f428",
        ),
        File(
            "encoder.int8.onnx",
            652282309,
            "928beda4b0aeebed5f577a60d7047a798228073fc3d32782ed3e7526f5760353",
        ),
    ),
)


def allowed_url(address):
    url = urlsplit(address)
    host = url.hostname or ""
    return (
        url.scheme == "https"
        and url.port in (443, None)
        and url.username is None
        and url.password is None
        and (host == "huggingface.co" or host.endswith((".huggingface.co", ".hf.co")))
    )


def download(client, pack, item, dest):
    address = f"https://huggingface.co/{pack.source}/resolve/{pack.revision}/{item.name}"
    for _ in range(6):
        if not allowed_url(address):
            raise ValueError("speech_download")
        with client.stream("GET", address) as response:
            if response.is_redirect:
                address = urljoin(address, response.headers.get("location", ""))
                continue
            if (
                response.status_code != 200
                or response.headers.get("content-encoding", "identity") != "identity"
            ):
                raise ValueError("speech_download")
            with tempfile.TemporaryDirectory(dir=dest.parent) as temp:
                part = Path(temp) / "file"
                with part.open("xb") as f:
                    for chunk in response.iter_bytes(65536):
                        if f.tell() + len(chunk) > item.size:
                            raise ValueError("speech_digest")
                        f.write(chunk)
                item.verify(part)
                # Create only if absent, even if another setup process just won.
                os.link(part, dest)
            return
    raise ValueError("speech_download")


def install(root, pack, *, fetch=False):
    """Plain verification is read-only, including when the pack is missing."""
    if fetch:
        import httpx

        directory = root / pack.directory
        if directory.is_symlink():
            raise ValueError("speech_files")
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            with httpx.Client(
                trust_env=False,
                follow_redirects=False,
                timeout=60,
                headers={"Accept-Encoding": "identity"},
            ) as client:
                for item in pack.files:
                    dest = directory / item.name
                    if dest.exists() or dest.is_symlink():
                        item.verify(dest)
                    else:
                        download(client, pack, item, dest)
        except httpx.HTTPError:
            raise ValueError("speech_download") from None
    pack.check(root)
    return {
        "model": pack.credit,
        "revision": pack.revision,
        "bytes": sum(f.size for f in pack.files),
    }
