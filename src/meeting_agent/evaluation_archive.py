"""Append-only evaluation archives with separate private evidence and public summaries.

An archive records evidence, not a quality approval. Missing reviews and failed runs
remain visible. Only explicitly selected files enter an archive; no workspace or
runtime-directory traversal is performed.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import re
import shutil
import sys
import tempfile
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from meeting_agent.evaluation_review import canonical_sha256, summarize_report

_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,119}$")
_SOURCE_SUFFIXES = {".py", ".yaml", ".yml"}
_ATTACHMENT_SUFFIXES = {".json", ".jsonl", ".md"}
_SCORING_SOURCE = {
    f"scoring-source/{name.rsplit('.', 1)[-1]}.py": Path(sys.modules[name].__file__).read_bytes()
    for name in ["meeting_agent.evaluation_review", "meeting_agent.model_evaluation",
                 "meeting_agent.schemas"] if name in sys.modules
}
_SCORING_SOURCE["scoring-source/evaluation_archive.py"] = Path(__file__).read_bytes()


def _json(value: object) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2,
                       allow_nan=False) + "\n").encode()


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _safe_relative(value: str, suffixes: set[str]) -> Path:
    path = Path(value)
    if (not value or path.is_absolute() or "\\" in value
            or any(part in {".", ".."} or part.startswith(".") for part in path.parts)
            or path.suffix not in suffixes):
        raise ValueError("Only explicit relative allowlisted file paths are accepted")
    return path


def _read_file(path: str | Path, suffixes: set[str]) -> bytes:
    path = Path(path)
    if (path.is_symlink() or path.suffix not in suffixes or path.name.startswith(".")
            or not path.is_file()):
        raise ValueError("Input must be a regular allowlisted file, never .env or symlink")
    return path.read_bytes()


def _source_files(report: dict, snapshot, selected) -> tuple[dict[str, bytes], str]:
    declared = report.get("source_sha256") or {}
    if not isinstance(declared, dict):
        raise ValueError("source_sha256 must map explicit source paths to hashes")
    for name, digest in declared.items():
        _safe_relative(name, _SOURCE_SUFFIXES)
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("Invalid declared source hash")
    if snapshot is None:
        if selected:
            raise ValueError("source_files requires source_snapshot")
        return {}, "unavailable"
    root = Path(snapshot).resolve()
    if not root.is_dir():
        raise ValueError("source_snapshot must be a frozen source directory")
    names = list(selected if selected is not None else declared)
    if not names:
        raise ValueError("Explicit source_files or report source hashes are required")
    result = {}
    for name in names:
        relative = _safe_relative(name, _SOURCE_SUFFIXES)
        candidate = root / relative
        if not candidate.is_file() and len(relative.parts) == 1:
            candidate = root / "src" / "meeting_agent" / relative
        if not candidate.resolve().is_relative_to(root):
            raise ValueError("Source file escapes source_snapshot")
        raw = _read_file(candidate, _SOURCE_SUFFIXES)
        expected = declared.get(name)
        if expected is not None and _sha(raw) != expected:
            raise ValueError(f"Source snapshot does not match evaluated source: {name}")
        result[f"source/{relative.as_posix()}"] = raw
    included = {name.removeprefix("source/") for name in result}
    return result, "verified" if declared and set(declared) <= included else "partial"


def _directory(root: Path, path: Path):
    if path.is_symlink() or not path.resolve().is_relative_to(root):
        raise ValueError("Archive directories cannot be symlinks or escape their root")
    path.mkdir(parents=True, exist_ok=True, mode=0o700)


def _verify_revision(path: Path, manifest: dict):
    for name, metadata in manifest["artifacts"].items():
        file = path / name
        if (file.is_symlink() or not file.resolve().is_relative_to(path.resolve())
                or not file.is_file() or _sha(file.read_bytes()) != metadata["sha256"]):
            raise ValueError("Sealed archive integrity check failed")


def _failures(report: dict, annotations: list[dict]) -> list[dict]:
    by_id: dict[str, list] = {}
    for item in annotations:
        by_id.setdefault(item["evaluation_id"], []).append(item)
    result = []
    observed = {r["evaluation_id"] for r in report["cases"]}
    for row in report["cases"]:
        reviews = by_id.get(row["evaluation_id"], [])
        categories = []
        if row.get("status") == "failed":
            categories.append("runtime_failure")
        if row.get("audit", {}).get("automatic_passed") is not True:
            categories.append("automatic_check_not_passed")
        if not reviews:
            categories.append("semantic_review_pending")
        for review in reviews:
            if review["overall"] != "full":
                categories.append(f"{review['reviewer_type']}_{review['overall']}")
            if any(f.get("covered") is False for f in review["facts"]):
                categories.append("missing_required_facts")
            if any(c.get("correct") is False for c in review["claims"]):
                categories.append("incorrect_claims")
            if any(c.get("grounded") is False for c in review["claims"]):
                categories.append("unsupported_claims")
            if any(c.get("entails") is False for c in review["citations"]):
                categories.append("insufficient_citation_support")
            if review.get("status_appropriate") is False:
                categories.append("inappropriate_status")
        if categories:
            result.append({"evaluation_id": row["evaluation_id"], "case_id": row["case_id"],
                           "retrieval_mode": row.get("retrieval_mode"), "status": row.get("status"),
                           "categories": sorted(set(categories)), "question": row.get("question"),
                           "audit": row.get("audit"), "reviews": reviews})
    for plan in report.get("planned_evaluations", []):
        if plan["evaluation_id"] not in observed:
            result.append({"evaluation_id": plan["evaluation_id"], "case_id": plan["case_id"],
                           "retrieval_mode": plan.get("retrieval_mode"), "status": "unrun",
                           "categories": ["unrun"]})
    return result


def _status(report: dict, failure_reason: str | None) -> str:
    rows = report["cases"]
    failed = sum(row.get("status") == "failed" for row in rows)
    if failure_reason or (rows and failed == len(rows)):
        return "failed"
    if report.get("complete") and len(rows) == report["planned_runs"]:
        return "completed_with_failures" if failed else "completed"
    if not rows and report.get("stop_reason") == "plan_only":
        return "planned"
    return "partial"


def _atomic(path: Path, raw: bytes):
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".index-", delete=False) as handle:
        temporary = Path(handle.name)
        handle.write(raw)
    temporary.replace(path)


def _markdown(manifest: dict) -> str:
    totals = manifest["metrics"]["overall"]
    lines = [f"# 测评归档 {manifest['round_id']} / {manifest['revision_id']}", "",
             f"执行状态：{manifest['status']}；语义审核：{manifest['review_status']}。", "",
             f"执行类型：{manifest.get('evaluation_mode', 'unknown')}；fake 仅验证工程流程。", "",
             "## 本轮改动", "", manifest["change_note"], "", "## 测评结果", "",
             f"计划 {totals['planned_runs']} 次，已记录 {totals['observed_runs']} 次，"
             f"未运行 {totals['missing_runs']} 次，运行失败 {totals['failed_runs']} 次。",
             f"自动检查通过 {totals['automatic']['passed']}/{totals['planned_runs']}。", ""]
    lines += ["用量和耗时均为本报告累计记录；多个归档版本不得相加作为新消费。"
              "归档操作本身新增生成调用 0 次，补充审核版本也不会重新生成。", ""]
    if manifest.get("evaluation_mode") == "historical_rescore":
        lines += ["本轮仅重评历史输出：归档内 usage 和 latency 均复用旧生成记录。"
                  "本轮新增生成调用 0 次、输入/输出 token 0，不计为新增 API 用量；历史实际记录保持原值。", ""]
    for kind, label in [("human", "人工"), ("agent", "代理")]:
        metric = totals["semantic"][kind]
        lines.append(f"{label}审核 {metric['reviewed_runs']}/{totals['planned_runs']}，"
                     f"严格完成 {metric['complete_task_runs']}/{totals['planned_runs']}"
                     f"（{metric['metric_status']}；未审核不能算成功）。")
    lines += ["", "## 改进效果", "", manifest["effect_note"], "",
              "对照文件状态：" + manifest["comparison_status"] + "。", "",
              "## 失败及待核验 Case", "", "| Case | 策略 | 状态 | 类别 |",
              "|---|---|---|---|"]
    for item in manifest["failure_cases"]:
        fields = [item["case_id"], item["retrieval_mode"], item["status"],
                  ", ".join(item["categories"])]
        lines.append("| " + " | ".join(str(v).replace("|", "\\|").replace("\n", " ")
                                       for v in fields) + " |")
    if not manifest["failure_cases"]:
        lines.append("| 无已记录失败 | — | — | 仍以审核范围为准 |")
    lines += ["", "完整会议、模型输出、审核理由与对照细节仅保存在本地私有归档。",
              "源码快照状态：" + manifest["source_snapshot_status"] + "。",
              "这是不可覆盖的版本；追加审核或恢复运行会创建下一版。", ""]
    return "\n".join(lines)


def archive_evaluation(report_path: str | Path, dataset_path: str | Path, *,
                       round_id: str, change_note: str,
                       archive_root: str | Path = "data/local/evaluation-archives",
                       summary_root: str | Path = "reports/evaluation-rounds",
                       source_snapshot: str | Path | None = None, source_files=None,
                       annotations_path: str | Path | None = None,
                       comparison_path: str | Path | None = None,
                       review_summary_path: str | Path | None = None,
                       attachments: dict[str, str | Path] | None = None,
                       effect_note: str | None = None, failure_reason: str | None = None) -> dict:
    """Seal one revision; identical inputs are idempotent and never overwrite history.

    Round identity freezes dataset, declared configuration/source hashes and plan.
    Resume or additional review creates another revision. A source/config/data change
    requires a new round_id. effect_note/change_note are explicitly public text.
    Imported normalized annotations are validated against the exact frozen report.
    """
    if not _ID.fullmatch(round_id) or round_id in {".", ".."}:
        raise ValueError("Invalid round_id")
    if not change_note.strip():
        raise ValueError("A nonblank public change_note is required")
    report_raw = _read_file(report_path, {".json"})
    dataset_raw = _read_file(dataset_path, {".json"})
    report, dataset = json.loads(report_raw), json.loads(dataset_raw)
    if report.get("dataset_sha256") != _sha(dataset_raw):
        raise ValueError("Dataset SHA256 does not match the evaluated input")
    configuration = report.get("configuration", {})
    historical_rescore = report.get("provenance", {}).get("historical_rescore_only") is True
    if report.get("config_sha256") != canonical_sha256(configuration):
        raise ValueError("Configuration SHA256 does not match the evaluated configuration")
    if report.get("dataset_id") != dataset.get("dataset_id"):
        raise ValueError("Dataset identity does not match report")
    if report.get("complete") and len(report.get("cases", [])) != report.get("planned_runs"):
        raise ValueError("Refusing to archive a falsely completed report")
    files = {"report.json": report_raw, "dataset.json": dataset_raw,
             "configuration.json": _json(configuration), **_SCORING_SOURCE}
    annotations = []
    for name, path in [("annotations.json", annotations_path), ("comparison.json", comparison_path),
                       ("supplied-review-summary.json", review_summary_path)]:
        if path is not None:
            raw = _read_file(path, {".json"})
            value = json.loads(raw)
            files[name] = raw
            if name == "annotations.json":
                annotations = value
    # Recompute metrics from validated annotations; a supplied summary is evidence,
    # never an authority that can promote pending or agent review to human review.
    metrics = summarize_report(report, annotations)
    sources, snapshot_status = _source_files(report, source_snapshot, source_files)
    files.update(sources)
    for name, path in (attachments or {}).items():
        safe = _safe_relative(name, _ATTACHMENT_SUFFIXES)
        files[f"attachments/{safe.as_posix()}"] = _read_file(path, _ATTACHMENT_SUFFIXES)
    failures = _failures(report, annotations)
    files["failure-cases.json"] = _json(failures)
    files["semantic-summary.json"] = _json(metrics)
    if failure_reason:
        files["attempt-error.json"] = _json({"failure_reason": failure_reason})
    status = _status(report, failure_reason)
    semantic = metrics["overall"]["semantic"]
    review_status = ("human_review_complete" if semantic["human"]["metric_status"] == "review_complete"
                     else "agent_review_complete" if semantic["agent"]["metric_status"] == "review_complete"
                     else "review_incomplete")
    effect_note = effect_note or ("本轮尚无已核验的改进效果结论；自动检查不代表语义质量。"
                                  if not comparison_path else
                                  "已保存对照材料；归档工具不认证对照可比性或推断质量提升。")
    identity = {key: report.get(key) for key in
                ["dataset_id", "dataset_sha256", "config_sha256", "source_sha256",
                 "planned_runs", "planned_evaluations"]}
    identity_sha = canonical_sha256(identity)
    input_sha = canonical_sha256({"files": {name: _sha(raw) for name, raw in files.items()},
                                  "change_note": change_note, "effect_note": effect_note,
                                  "status": status, "snapshot_status": snapshot_status})
    private_root, public_root = Path(archive_root).resolve(), Path(summary_root).resolve()
    if private_root.is_relative_to(public_root) or public_root.is_relative_to(private_root):
        raise ValueError("Private archive and public summary roots must be separate")
    private_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    public_root.mkdir(parents=True, exist_ok=True)
    with (private_root / ".archive.lock").open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        private_round, public_round = private_root / round_id, public_root / round_id
        if private_round.is_symlink() or public_round.is_symlink():
            raise ValueError("Archive round directories cannot be symlinks")
        revisions = private_round / "revisions"
        _directory(private_root, revisions)
        existing = sorted(revisions.glob("[0-9][0-9][0-9][0-9]"))
        for entry in existing:
            if entry.is_symlink():
                raise ValueError("Archive revision cannot be a symlink")
            previous = json.loads((entry / "manifest.json").read_text())
            if previous["identity_sha256"] != identity_sha:
                raise ValueError("Round inputs changed; use a new round_id")
            if previous["input_sha256"] == input_sha:
                _verify_revision(entry, previous)
                _publish(public_root, previous)
                return _result(private_root, public_root, previous, created=False)
        if len(existing) >= 9999:
            raise ValueError("Round revision limit reached; use a new round_id")
        revision_id = f"{len(existing) + 1:04d}"
        public_failures = [{key: row[key] for key in
                            ["evaluation_id", "case_id", "retrieval_mode", "status", "categories"]}
                           for row in failures]
        manifest = {"schema_version": 1, "round_id": round_id, "revision_id": revision_id,
                    "archived_at": datetime.now(UTC).isoformat(), "status": status,
                    "review_status": review_status, "execution_complete": bool(report.get("complete")),
                    "evaluation_mode": ("historical_rescore" if historical_rescore
                                        else "fake_workflow_only" if configuration.get("fake") is True
                                        else "real_model" if configuration.get("fake") is False
                                        else "unknown"),
                    "generation_accounting": {
                        "archive_operation_generation_calls": 0,
                        "usage_aggregation_scope": "cumulative_for_report",
                        "usage_and_latency_scope": ("reused_historical_generation" if historical_rescore
                                                    else "reported_evaluation_generation"),
                        "new_generation_calls": 0 if historical_rescore else None,
                        "new_input_tokens": 0 if historical_rescore else None,
                        "new_output_tokens": 0 if historical_rescore else None,
                        "historical_records_preserved": historical_rescore,
                    },
                    "identity_sha256": identity_sha, "input_sha256": input_sha,
                    "dataset_sha256": _sha(dataset_raw), "report_sha256": _sha(report_raw),
                    "report_canonical_sha256": canonical_sha256(report),
                    "config_sha256": report["config_sha256"],
                    "source_sha256": report.get("source_sha256", {}),
                    "source_snapshot_status": snapshot_status,
                    "scoring_source_sha256": {name: _sha(raw) for name, raw in _SCORING_SOURCE.items()},
                    "artifacts": {name: {"sha256": _sha(raw), "bytes": len(raw)}
                                  for name, raw in files.items()},
                    "change_note": change_note, "effect_note": effect_note,
                    "comparison_status": "attached_unverified" if comparison_path else "not_available",
                    "metrics": metrics, "failure_cases": public_failures,
                    "failure_category_counts": dict(Counter(c for r in failures for c in r["categories"]))}
        temporary = Path(tempfile.mkdtemp(prefix=".revision-", dir=revisions))
        try:
            for name, raw in {**files, "manifest.json": _json(manifest)}.items():
                target = temporary / name
                target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                target.write_bytes(raw)
                target.chmod(0o600)
            temporary.rename(revisions / revision_id)
        finally:
            if temporary.exists():
                shutil.rmtree(temporary)
        _publish(public_root, manifest)
        return _result(private_root, public_root, manifest, created=True)


def _publish(root: Path, manifest: dict):
    """Recover publication after interruption, without modifying sealed versions."""
    round_dir = root / manifest["round_id"]
    target = round_dir / "revisions" / manifest["revision_id"]
    _directory(root, target.parent)
    if target.is_symlink():
        raise ValueError("Public revision cannot be a symlink")
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = Path(tempfile.mkdtemp(prefix=".revision-", dir=target.parent))
        try:
            (temporary / "manifest.json").write_bytes(_json(manifest))
            (temporary / "CHANGELOG.md").write_text(_markdown(manifest))
            temporary.rename(target)
        finally:
            if temporary.exists():
                shutil.rmtree(temporary)
    elif json.loads((target / "manifest.json").read_text()) != manifest:
        raise ValueError("Existing public revision differs; refusing to overwrite")
    # Pointers and indexes are disposable views; revision files are authoritative.
    versions = sorted((round_dir / "revisions").glob("[0-9][0-9][0-9][0-9]"))
    latest = json.loads((versions[-1] / "manifest.json").read_text())
    _atomic(round_dir / "latest.json", _json({key: latest[key] for key in
                                            ["round_id", "revision_id", "status", "review_status"]}))
    _atomic(round_dir / "README.md", (f"# {manifest['round_id']}\n\n" + "\n".join(
        f"- [{p.name}](revisions/{p.name}/CHANGELOG.md)" for p in versions) + "\n").encode())
    rounds = sorted(path for path in root.iterdir() if path.is_dir() and (path / "latest.json").is_file())
    _atomic(root / "README.md", ("# 测评归档索引\n\n" + "\n".join(
        f"- [{path.name}]({path.name}/README.md)" for path in rounds) + "\n").encode())


def _result(private_root: Path, public_root: Path, manifest: dict, *, created: bool) -> dict:
    parts = (manifest["round_id"], "revisions", manifest["revision_id"])
    private, public = private_root.joinpath(*parts), public_root.joinpath(*parts)
    return {"round_id": manifest["round_id"], "revision_id": manifest["revision_id"],
            "status": manifest["status"], "review_status": manifest["review_status"],
            "archive_dir": str(private), "summary_dir": str(public),
            "manifest_path": str(public / "manifest.json"),
            "summary_path": str(public / "CHANGELOG.md"), "created": created}
