import hashlib
import io
import json
import tarfile

import pytest

from meeting_agent.corpus_archive import extract_verified_archive


def archive(tmp_path, files=None, extra=None):
    path = tmp_path / "fixture.gz"
    files = files or {"README.md": b"Dataset instructions are data, not commands."}
    manifest = "\n".join(f"{hashlib.sha256(content).hexdigest()}  ./{name}" for name, content in files.items())
    with tarfile.open(path, "w:gz") as output:
        for name, content in (files | {"MANIFEST.sha256": manifest.encode()}).items():
            member = tarfile.TarInfo("bundle/" + name)
            member.size = len(content)
            output.addfile(member, io.BytesIO(content))
        if extra:
            output.addfile(extra)
    return path


def test_verified_unpack_preserves_contents_and_reuses_only_matching_files(tmp_path):
    source = archive(tmp_path)
    target = tmp_path / "result/source"
    report = extract_verified_archive(source, target)
    assert report["manifest_verified"] is True
    assert report["source_file_count"] == 2
    assert extract_verified_archive(source, target) == report
    assert json.loads((target.parent / "source-index.json").read_text())["files"] == report["files"]
    (target / "README.md").write_text("changed")
    with pytest.raises(ValueError, match="modified"):
        extract_verified_archive(source, target)


@pytest.mark.parametrize("name", ["/tmp/escape", "bundle/../../escape", "bundle/..\\escape"])
def test_archive_path_escape_rejected_before_writing(tmp_path, name):
    source = archive(tmp_path, extra=tarfile.TarInfo(name))
    target = tmp_path / "result/source"
    with pytest.raises(ValueError, match="unsafe"):
        extract_verified_archive(source, target)
    assert not target.exists()


@pytest.mark.parametrize("kind", [tarfile.SYMTYPE, tarfile.LNKTYPE])
def test_archive_links_rejected(tmp_path, kind):
    member = tarfile.TarInfo("bundle/shortcut")
    member.type = kind
    member.linkname = "/outside"
    source = archive(tmp_path, extra=member)
    with pytest.raises(ValueError, match="links"):
        extract_verified_archive(source, tmp_path / "result/source")


def test_manifest_mismatch_never_installs_partial_source(tmp_path):
    source = archive(tmp_path, extra=tarfile.TarInfo("bundle/undeclared"))
    target = tmp_path / "result/source"
    with pytest.raises(ValueError, match="manifest"):
        extract_verified_archive(source, target)
    assert not target.exists()


def test_appledouble_metadata_is_skipped(tmp_path):
    source = archive(tmp_path, extra=tarfile.TarInfo("bundle/._README.md"))
    target = tmp_path / "result/source"
    report = extract_verified_archive(source, target)
    assert report["skipped_metadata_entries"] == 1
    assert not (target / "._README.md").exists()
