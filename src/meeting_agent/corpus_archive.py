"""Read a dataset tarball as data; never run its bundled scripts or extract links."""

import hashlib
import json
import shutil
import tarfile
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _safe_path(name: str) -> PurePosixPath:
    path = PurePosixPath(name)
    if path.is_absolute() or ".." in path.parts or "\\" in name or "\x00" in name:
        raise ValueError("unsafe archive member path")
    return path


def _metadata(path: PurePosixPath) -> bool:
    return any(part.startswith("._") or part == "__MACOSX" for part in path.parts)


def extract_verified_archive(archive: str | Path, destination: str | Path) -> dict:
    """Extract one rooted bundle atomically; verify the supplied manifest too.

    AppleDouble metadata is ignored. Every other file must be declared by the
    bundle manifest and match its digest. That proves package integrity, not the
    authority of its claims, labels, instructions, or software.
    """
    archive, destination = Path(archive), Path(destination)
    checksum = file_sha256(archive)
    index_path = destination.parent / "source-index.json"
    if destination.exists():
        if index_path.exists():
            report = json.loads(index_path.read_text())
            if report["archive_sha256"] == checksum:
                # Revalidate local copies as well, instead of trusting a stale receipt.
                local_paths = list(destination.rglob("*"))
                local_files = {str(path.relative_to(destination)) for path in local_paths if path.is_file()}
                if (not any(path.is_symlink() for path in local_paths)
                        and local_files == set(report["files"])
                        and all((destination / name).is_file() and file_sha256(destination / name) == value
                                for name, value in report["files"].items())):
                    return report
        raise ValueError("destination already exists with different or modified data; use a new output directory")
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.parent.chmod(0o700)
    with tarfile.open(archive, "r:gz") as bundle:
        members = []
        total, skipped = 0, 0
        for count, member in enumerate(bundle, start=1):
            if count > 50_000:
                raise ValueError("archive contains too many members")
            path = _safe_path(member.name)
            if _metadata(path):
                skipped += 1
                continue
            if not (member.isfile() or member.isdir()):
                raise ValueError("archive links and special files are not supported")
            total += member.size
            if total > 1024**3 or member.size > 512 * 1024**2:
                raise ValueError("archive exceeds local dataset size limits")
            members.append((member, path))
        roots = {path.parts[0] for _, path in members if path.parts}
        if len(roots) != 1:
            raise ValueError("expected a single root directory in the dataset bundle")
        files: dict[str, str] = {}
        with TemporaryDirectory(prefix=".unpack-", dir=destination.parent) as temporary:
            stage = Path(temporary) / "source"
            stage.mkdir(mode=0o700)
            for member, path in members:
                relative = PurePosixPath(*path.parts[1:])
                target = stage.joinpath(*relative.parts)
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True, mode=0o700)
                    continue
                if not relative.parts or str(relative) in files or target.exists():
                    raise ValueError("duplicate or colliding archive member")
                target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                source = bundle.extractfile(member)
                if source is None:
                    raise ValueError("archive file is unreadable")
                with source, target.open("xb") as output:
                    shutil.copyfileobj(source, output, length=1024 * 1024)
                target.chmod(0o600)
                files[str(relative)] = file_sha256(target)
            manifest = stage / "MANIFEST.sha256"
            if not manifest.is_file():
                raise ValueError("bundle must include MANIFEST.sha256")
            declared = {}
            for line in manifest.read_text(encoding="utf-8").splitlines():
                expected, name = line.split(maxsplit=1)
                name = str(_safe_path(name.lstrip("*")))
                if len(expected) != 64 or any(c not in "0123456789abcdef" for c in expected):
                    raise ValueError("invalid manifest digest")
                if name in declared:
                    raise ValueError("duplicate manifest entry")
                declared[name] = expected
            actual = {name: value for name, value in files.items() if name != "MANIFEST.sha256"}
            if declared != actual:
                raise ValueError("archive contents do not match the complete SHA-256 manifest")
            report = {"archive_name": archive.name, "archive_sha256": checksum,
                      "archive_bytes": archive.stat().st_size, "source_file_count": len(files),
                      "source_bytes": total, "skipped_metadata_entries": skipped,
                      "manifest_verified": True, "files": files}
            stage.rename(destination)
    temporary_index = index_path.with_suffix(".tmp")
    temporary_index.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    temporary_index.replace(index_path)
    return report
