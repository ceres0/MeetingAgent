"""CLI entry points, using the same application service as HTTP."""

import json
import re
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import Annotated
from uuid import uuid4

import typer
from pydantic import ValidationError

from meeting_agent.config import Settings
from meeting_agent.hybrid_retrieval import RetrievalService
from meeting_agent.provider import FakeModel, make_model
from meeting_agent.schemas import (
    ApprovalRequest,
    MeetingInput,
    ProposalCancelRequest,
    ProposalEditRequest,
    RetrievalFilters,
    RunRequest,
)
from meeting_agent.storage import Conflict, Forbidden, NotFound, Store
from meeting_agent.workflow import Workflow

app = typer.Typer(help="DecisionOps：会议证据与人工审批 Agent", no_args_is_help=True,
                  pretty_exceptions_show_locals=False)


def emit(value):
    typer.echo(json.dumps(value, ensure_ascii=False, indent=2, default=str))


@contextmanager
def service(data_dir: Path | None = None, fake: bool = False, retrieval: str | None = None):
    settings = Settings()
    if data_dir is not None:
        settings = settings.model_copy(update={"data_dir": data_dir})
    if retrieval is not None:
        if retrieval not in {"bm25", "dense", "hybrid"}:
            raise typer.BadParameter("retrieval must be bm25, dense or hybrid")
        settings = settings.model_copy(update={"retrieval_mode": retrieval})
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    with ExitStack() as resources:
        store = Store(settings.data_dir / "business.db")
        resources.callback(store.close)
        retriever = RetrievalService(settings)
        resources.callback(retriever.close)
        flow = Workflow(store, FakeModel() if fake else make_model(settings),
                        settings.data_dir / "checkpoints.db",
                        max_context_chars=settings.max_context_chars, retriever=retriever,
                        **settings.workflow_options)
        resources.callback(flow.close)
        try:
            yield store, flow
        except (Conflict, Forbidden, NotFound) as exc:
            code = getattr(exc, "code", type(exc).__name__.lower())
            code = code if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,79}", code) else "conflict"
            emit({"error": type(exc).__name__.upper(), "code": code})
            raise typer.Exit(1) from None
        except (ValidationError, json.JSONDecodeError):
            emit({"error": "INVALID_REQUEST"})
            raise typer.Exit(2) from None


@app.command()
def ingest(path: Path, data_dir: Path | None = None):
    """导入 JSON 会议（不会调用模型，也不会自动创建待办）。"""
    settings = Settings()
    root = data_dir or settings.data_dir
    root.mkdir(parents=True, exist_ok=True)
    try:
        meeting = MeetingInput.model_validate_json(path.read_text(encoding="utf-8"))
    except ValidationError:
        emit({"error": "INVALID_REQUEST"})
        raise typer.Exit(2) from None
    store = Store(root / "business.db")
    try:
        emit(store.create_meeting("local", meeting))
    finally:
        store.close()


@app.command()
def run(meeting_id: str, question: str, actions: bool = False, fake: bool = False,
        key: str | None = None, data_dir: Path | None = None, retrieval: str | None = None,
        speaker: str | None = None, topic: str | None = None,
        timestamp_start: float | None = None, timestamp_end: float | None = None,
        scope: str = "auto", task_type: str | None = None):
    """执行检索与提案；--actions 进入行动模式，暂停等待独立审批。"""
    with service(data_dir, fake, retrieval) as (_, flow):
        filters = None
        if any(value is not None for value in (speaker, topic, timestamp_start, timestamp_end)):
            filters = RetrievalFilters(speaker=speaker, topic=topic,
                                       timestamp_start=timestamp_start, timestamp_end=timestamp_end)
        emit(flow.start("local", RunRequest(meeting_id=meeting_id, question=question,
                                            mode="actions" if actions else "qa",
                                            scope=scope, task_type=task_type,
                                            retrieval_filters=filters,
                                            idempotency_key=key or uuid4().hex)))


@app.command()
def show(run_id: str, data_dir: Path | None = None):
    """查看持久状态，无需模型密钥。"""
    with service(data_dir, fake=True) as (_, flow):
        emit(flow.get("local", run_id))


@app.command()
def approve(run_id: str, proposal_hash: str, reject: bool = False,
            data_dir: Path | None = None, revision: int | None = None):
    """批准所显示的提案哈希；--reject 拒绝。审批不会再次调用模型。"""
    with service(data_dir, fake=True) as (_, flow):
        emit(flow.resume("local", run_id, ApprovalRequest(proposal_hash=proposal_hash,
                                                          decision="reject" if reject else "approve",
                                                          revision=revision), actor_id="local-cli"))


@app.command()
def proposal(run_id: str, history: bool = False, data_dir: Path | None = None):
    """查看当前提案或 --history 不可变历史（字段来源、选择项和差异）。"""
    with service(data_dir, fake=True) as (store, _):
        value = (store.list_proposal_versions("local", run_id) if history
                 else store.get_proposal("local", run_id))
        if value is None:
            raise NotFound()
        emit(value)


@app.command("edit-proposal")
def edit_proposal(run_id: str, request_file: Path, data_dir: Path | None = None):
    """按 JSON 请求发布新提案版本；文件需含 base_revision/base_hash/patches/reason。"""
    with service(data_dir, fake=True) as (_, flow):
        request = ProposalEditRequest.model_validate_json(request_file.read_text(encoding="utf-8"))
        emit(flow.edit_proposal("local", run_id, request, actor_id="local-cli"))


@app.command()
def cancel(run_id: str, proposal_hash: str, revision: int, reason: str,
           data_dir: Path | None = None):
    """取消当前待审批版本；取消后不能再创建任务。"""
    with service(data_dir, fake=True) as (_, flow):
        request = ProposalCancelRequest(base_revision=revision, base_hash=proposal_hash, reason=reason)
        emit(flow.cancel("local", run_id, request, actor_id="local-cli"))


@app.command()
def retry(run_id: str, fake: bool = False, data_dir: Path | None = None):
    """在同一 run 的检查点继续失败流程。provider 应与原 run 一致。"""
    with service(data_dir, fake) as (_, flow):
        emit(flow.retry("local", run_id, actor_id="local-cli"))


@app.command()
def tasks(data_dir: Path | None = None):
    """列出经审批创建的本地任务。"""
    with service(data_dir, fake=True) as (store, _):
        emit(store.list_tasks("local"))


@app.command()
def demo(data_dir: Path = Path("runtime/demo")):
    """纯离线演示：生成合成提案、重建 Workflow、审批、重试，核对只有两条任务。"""
    fixture = Path(__file__).resolve().parents[2] / "data/examples/launch-review.json"
    meeting = MeetingInput.model_validate_json(fixture.read_text(encoding="utf-8"))
    with service(data_dir, fake=True) as (store, flow):
        saved = store.create_meeting("local", meeting)
        first = flow.start("local", RunRequest(meeting_id=saved["meeting_id"],
                                               question="请整理已确认行动、负责人和截止时间", mode="actions"))
        if first["status"] != "awaiting_approval":
            emit(first)
            raise typer.Exit(1)
        digest = first["result"]["proposal_hash"]
    with service(data_dir, fake=True) as (store, flow):
        approval = ApprovalRequest(proposal_hash=digest, decision="approve")
        final = flow.resume("local", first["run_id"], approval)
        repeated = flow.resume("local", first["run_id"], approval)
        run_tasks = [t for t in store.list_tasks("local") if t["run_id"] == first["run_id"]]
        success = final["status"] == repeated["status"] == "completed" and len(run_tasks) == 2
        emit({"demo": "offline; deterministic fixture, not LLM evaluation", "success": success,
              "run_id": first["run_id"], "before_restart": first["status"],
              "after_restart_and_approval": final["status"],
              "tasks_after_repeated_approval": len(run_tasks), "result": final["result"]})
        if not success:
            raise typer.Exit(1)


@app.command("eval")
def evaluate(output: Path = Path("reports/retrieval-eval.json"), data: Path | None = None):
    """同预算比较检索和全文头部截断；不调用模型。"""
    from meeting_agent.evaluation import evaluate as evaluate_retrieval

    result = evaluate_retrieval(output_path=output, data_path=data)
    emit(result)


@app.command("prepare-corpus")
def prepare_dataset(archive: Path, output: Path = Path("data/local/meeting-corpus")):
    """校验归档、归并重复会议、保留来源/位置/参考标注；不调用模型。"""
    from meeting_agent.corpus import prepare_corpus

    report = prepare_corpus(archive, output)
    emit({key: value for key, value in report.items() if key not in {"artifact_sha256", "source_sha256"}})


@app.command("corpus-info")
def dataset_info(corpus: Path = Path("data/local/meeting-corpus")):
    """查看准备好的本地语料统计，不输出内部会议正文。"""
    report = json.loads((corpus / "prepared/manifest.json").read_text(encoding="utf-8"))
    emit({key: value for key, value in report.items() if key not in {"artifact_sha256", "source_sha256"}})


@app.command("import-corpus")
def import_dataset(corpus: Path = Path("data/local/meeting-corpus"),
                   source: str | None = None, split: str = "train", limit: int | None = None,
                   include_private: bool = False, record_id: str | None = None,
                   data_dir: Path | None = None, source_topics: bool = False):
    """原子、幂等导入会议输入，返回源ID到运行ID的映射；不导入参考答案。"""
    from meeting_agent.corpus import import_corpus

    root = data_dir or Settings().data_dir
    root.mkdir(parents=True, exist_ok=True)
    store = Store(root / "business.db")
    try:
        result = import_corpus(store, corpus, source_corpus=source, split=split, limit=limit,
                               include_private=include_private, record_id=record_id,
                               source_topics=source_topics)
    finally:
        store.close()
    emit(result)


@app.command("index-meeting")
def index_meeting(meeting_id: str, data_dir: Path | None = None, force: bool = False):
    """使用本机BGE-M3构建Qdrant索引，完成前不标ready；无需调用生成模型。"""
    settings = Settings()
    if data_dir is not None:
        settings = settings.model_copy(update={"data_dir": data_dir})
    store = Store(settings.data_dir / "business.db")
    retriever = RetrievalService(settings)
    try:
        emit(retriever.index_meeting("local", meeting_id, store.get_chunks("local", meeting_id), force=force))
    finally:
        retriever.close()
        store.close()


@app.command("ingest-ami-topics")
def ingest_ami_topics(source_meeting_id: str,
                      corpus_root: Path = Path("data/local/meeting-corpus/source"),
                      topic_level: int = 0, data_dir: Path | None = None):
    """精确对齐 AMI 原始议题／词时间后导入；不读取摘要或问答标签。"""
    from meeting_agent.ami_topics import align_ami_topics

    identifier = source_meeting_id.removeprefix("ami-")
    if not re.fullmatch(r"[A-Z]{2}\d{4}[a-d]", identifier) or topic_level < 0:
        raise typer.BadParameter("AMI ID must look like ES2005d and topic level must be nonnegative")
    transcript_path = corpus_root / "public/processed/ami" / identifier / "transcript.txt"
    transcript = transcript_path.read_text(encoding="utf-8")
    segments, audit = align_ami_topics(corpus_root / "public/raw/ami", identifier, transcript,
                                      topic_level=topic_level)
    if (audit["confidence"] != "exact" or audit["unaligned_transcript_chars"]
            or audit["unaligned_rendered_source_words"] or not any(segment.topic for segment in segments)):
        raise typer.BadParameter("Source topics must align exactly before this import; inspect adapter audit")
    directory = data_dir or Settings().data_dir
    store = Store(directory / "business.db")
    try:
        meeting, created = store.import_meeting("local",
            f"ami-source-topics-v1:{identifier}:{topic_level}:{audit['raw_source_sha256']}",
            MeetingInput(title=f"AMI {identifier} (source topics)", transcript=transcript, segments=segments))
    finally:
        store.close()
    emit({"meeting_id": meeting["meeting_id"], "created": created,
          "source_meeting_id": identifier, "alignment": {key: audit[key] for key in (
              "version", "topic_level", "confidence", "alignment_method", "raw_source_sha256",
              "transcript_sha256", "matched_source_words", "aligned_transcript_chars",
              "unaligned_transcript_chars", "source_words_without_rendered_act",
          )}, "topic_region_count": len(audit["reference_regions"]), "segment_count": len(segments)})


@app.command("retrieval-health")
def retrieval_health():
    """读取本地embedding模型身份与Qdrant状态，不读取或发送会议正文。"""
    import httpx

    settings = Settings()
    retriever = RetrievalService(settings)
    try:
        with httpx.Client(timeout=10, trust_env=False) as client:
            response = client.get(settings.qdrant_url)
            response.raise_for_status()
        emit({"embedding": retriever.embedder.info(), "qdrant": response.json(),
              "default_mode": settings.retrieval_mode})
    finally:
        retriever.close()


@app.command("retrieve-evidence")
def retrieve_evidence(meeting_id: str, question: str, data_dir: Path | None = None,
                      retrieval: str | None = None, pipeline: str | None = None,
                      packing: str | None = None):
    """只检索并显示原文证据与诊断；不会调用外部回答或规划模型。"""
    settings = Settings()
    updates = {}
    for name, value, choices in (
        ("retrieval_mode", retrieval, {"bm25", "dense", "hybrid"}),
        ("retrieval_pipeline", pipeline, {"standard", "aspect"}),
        ("context_packing", packing, {"parent", "coalesced", "coverage", "budget_whole", "budget_crop"}),
    ):
        if value is not None:
            if value not in choices:
                raise typer.BadParameter(f"{name} must be one of {sorted(choices)}")
            updates[name] = value
    if data_dir is not None:
        updates["data_dir"] = data_dir
    # Preserve which fields were explicitly supplied. Serializing every default
    # would turn them into overrides of the frozen chunking profile.
    settings = Settings(_env_file=None, **({name: getattr(settings, name)
                                          for name in settings.model_fields_set} | updates))
    with ExitStack() as resources:
        store = Store(settings.data_dir / "business.db")
        resources.callback(store.close)
        retriever = RetrievalService(settings)
        resources.callback(retriever.close)
        chunks = store.get_chunks("local", meeting_id)
        evidence, diagnostics = retriever.retrieve("local", meeting_id, chunks, question, [],
                                                   max_chars=settings.max_context_chars)
        emit({"evidence": [chunk.model_dump() for chunk in evidence], "diagnostics": diagnostics,
              "answer_model_called": False})


@app.command("eval-hybrid")
def eval_hybrid(dataset: Path = Path("data/local/meeting-corpus/evaluation/hybrid-qa-v1.json"),
                output: Path = Path("reports/hybrid-retrieval-v1.json"), split: str = "all",
                data_dir: Path = Path("runtime/hybrid-evaluation")):
    """固定原问题与证据预算，实测BM25/dense/hybrid；不调用生成模型。"""
    from meeting_agent.hybrid_evaluation import evaluate_hybrid

    config = Settings().model_copy(update={"data_dir": data_dir})
    report = evaluate_hybrid(dataset, output, config, split=split)
    emit({"report": str(output), "strategies": {name: value["summary"]
                                               for name, value in report["strategies"].items()}})
    if any(value["summary"]["error_count"] for value in report["strategies"].values()):
        raise typer.Exit(1)


@app.command("eval-chunking")
def eval_chunking(dataset: Path = Path("data/eval/chunking-v1.json"),
                  output: Path = Path("reports/chunking-ablation.json"), split: str = "all",
                  retrieval: str = "bm25", semantic_backend: str = "lexical",
                  data_dir: Path = Path("runtime/chunking-evaluation")):
    """分别对照返回粒度、子块切法、父块边界与overlap；不调用生成模型。"""
    from meeting_agent.chunking_evaluation import evaluate_chunking

    if retrieval not in {"bm25", "dense", "hybrid"}:
        raise typer.BadParameter("retrieval must be bm25, dense or hybrid")
    if semantic_backend not in {"lexical", "embedding"}:
        raise typer.BadParameter("semantic-backend must be lexical or embedding")
    config = Settings().model_copy(update={"data_dir": data_dir})
    report = evaluate_chunking(dataset, output, config, split=split, mode=retrieval,
                               semantic_backend=semantic_backend)
    emit({"report": str(output), "status": report["status"],
          "strategies": {name: value["summary"] for name, value in report["strategies"].items()}})
    if report["status"] != "completed":
        raise typer.Exit(1)


@app.command("studio-speech-setup")
def studio_speech_setup(
    directory: Path,
    parakeet: bool = typer.Option(False, "--parakeet", help="选择 NVIDIA Parakeet 英文模型"),
    fetch: bool = typer.Option(False, "--fetch", help="显式从固定公开源下载缺少的模型文件"),
):
    """核验本机语音模型。仅加 --fetch 时联网，已有文件不会被覆盖。"""
    from meeting_agent.studio.speech_models import PARAKEET, SENSE, install

    try:
        emit(install(directory, PARAKEET if parakeet else SENSE, fetch=fetch))
    except (ValueError, OSError) as exc:
        emit({"error": str(exc) if str(exc) in {"speech_download", "speech_digest", "speech_files"} else "speech_files",
              "hint": "请核对目录、剩余空间及模型文件指纹。确认来源后可加 --fetch 补齐文件。校验失败的文件不会被覆盖。"})
        raise typer.Exit(2) from None


@app.command("studio-transcribe")
def studio_transcribe(
    source: Path,
    speech_dir: Annotated[Path, typer.Option("--speech-dir")],
    output: Annotated[Path, typer.Option("--output", "-o", help="新建 JSON 文件，含时间戳与原始转写")],
    mode: str = typer.Option("auto", help="auto / zh / zh_raw / en / en_plus"),
):
    """离线转写本地录音，输出可复核草稿，不会直接写入会议库。"""
    from meeting_agent.studio.speech_file import transcribe_file
    from meeting_agent.studio.speech_import import LocalSpeech, SpeechError

    def report(current, total):
        typer.echo(f"已转写 {current:.1f} / {total:.1f} 秒", err=True)

    try:
        emit(transcribe_file(LocalSpeech(speech_dir), mode, source, output, report))
    except SpeechError as exc:
        tips = {
            "speech_destination": "请在现有目录选择全新的 .json 文件。",
            "speech_mode": "该模型目录不支持所选模式。英文专用模型请使用 en_plus。",
            "speech_length": "最长 3 小时，转写合计 850 KB。请按议题拆分后再试。",
            "speech_busy": "另一段录音正在处理，请稍后重试。",
            "no_speech": "没有识别到发言。请试听音量并核对语言与音轨。",
        }
        emit({"error": exc.code, "hint": tips.get(exc.code, "请核对本机 speech 可选依赖、模型与录音格式。")})
        raise typer.Exit(2) from None
    except (ImportError, OSError, ValueError, RuntimeError):
        emit({"error": "speech_file", "hint": "请核对本机模型、speech 可选依赖和文件。支持 WAV、FLAC、MP3、OGG、AIFF，最多 8 声道、2 GiB。"})
        raise typer.Exit(2) from None


@app.command("studio-import")
def studio_import(
    files: Annotated[list[Path], typer.Argument(help="按顺序合并的 UTF-8 转写、文字版 PDF 或 DOCX")],
    port: int = typer.Option(8000, min=1, max=65535),
    title: str | None = None,
    meeting_date: str | None = None,
    timezone: str | None = None,
    project_id: str | None = None,
    provider: str = "file",
    external_id: str | None = None,
    revision: str = "1",
    commit: bool = False,
    pdf_lines: bool = typer.Option(False, "--pdf-lines", help="保留 PDF 原行"),
    pdf_keep_margins: bool = typer.Option(False, "--pdf-keep-margins", help="保留重复页眉与页码"),
    pdf_skip_blank: bool = typer.Option(False, "--pdf-skip-blank", help="确认跳过无文字页"),
    markdown_speakers: bool = typer.Option(False, "--markdown-speakers", help="按 Markdown 三级标题给纯文本或 MD 发言分段"),
    word_questions: bool = typer.Option(False, "--word-questions", help="接受 DOCX 标题和编号建议的全部问答分组"),
    word_timed: bool = typer.Option(False, "--word-timed", help="将 DOCX 段首的姓名和时间作为录音位置"),
    word_allow_short: bool = typer.Option(False, "--word-allow-short", help="确认只读取含链接的短文档正文"),
):
    """预览或用 --commit 导入到已运行的本机工作台。不会调用模型或创建任务。"""
    import os

    import httpx

    from meeting_agent.studio.operations import intake_files, submit
    from meeting_agent.studio.pdf_import import PdfError
    from meeting_agent.studio.word_import import WordError

    try:
        packet = intake_files(
            files,
            provider=provider,
            external_id=external_id,
            revision=revision,
            title=title,
            meeting_date=meeting_date,
            timezone=timezone,
            project_id=project_id,
            pdf_lines=pdf_lines,
            pdf_keep_margins=pdf_keep_margins,
            pdf_skip_blank=pdf_skip_blank,
            word_timed=word_timed,
            word_questions=word_questions,
            markdown_speakers=markdown_speakers,
            word_allow_short=word_allow_short,
        )
        token = os.environ.get("MEETING_STUDIO_TOKEN")
        with httpx.Client(
            base_url=f"http://127.0.0.1:{port}",
            timeout=30,
            trust_env=False,
            follow_redirects=False,
            headers={"X-API-Key": token} if token else {},
        ) as client:
            emit(submit(client, packet, commit))
    except WordError as exc:
        hint = "文件可能只有录制入口。请另选逐字稿，或用 --word-allow-short 仅导入短文。" if exc.code == "word_short_link" else "请使用 8 MB 以内、无密码且无宏的 DOCX。复杂表格可先另存为纯文本。"
        if exc.code == "word_modes":
            hint = "段首录音时间和标题问答不能同时启用。请核对文档类型。"
        emit({"error": exc.code, "hint": hint})
        raise typer.Exit(2) from None
    except PdfError as exc:
        emit({"error": exc.code, "hint": "请核对文字版 PDF，单个文件最多 120 页、8 MB。空页可在网页补录，确认后可用 --pdf-skip-blank 跳过。"})
        raise typer.Exit(2) from None
    except (OSError, ValueError, httpx.HTTPError) as exc:
        code = str(exc) if re.fullmatch(r"HTTP_[0-9]{3}", str(exc)) else "IMPORT_FAILED"
        emit({"error": code, "hint": "请检查本地服务、工作区密钥、UTF-8 格式、日期与来源版本。"})
        raise typer.Exit(2) from None


def _studio_snapshot(source, destination, restore):
    import sqlite3

    from meeting_agent.studio.operations import snapshot

    try:
        emit(snapshot(source, destination, restore=restore))
    except (OSError, ValueError, sqlite3.Error) as exc:
        code = str(exc) if re.fullmatch(r"[a-z_]{1,40}", str(exc)) else "copy_failed"
        emit({"error": code, "hint": "请检查数据库、备份完整性和未完成任务，目标必须是新目录。"})
        raise typer.Exit(2) from None


@app.command("studio-backup")
def studio_backup(destination: Path, data_dir: Path | None = None):
    """备份本机业务库和检查点库。请先停止所有写入；备份包含敏感原文。"""
    _studio_snapshot(data_dir or Settings().data_dir, destination, False)


@app.command("studio-restore")
def studio_restore(backup: Path, destination: Path):
    """校验可信备份并恢复到全新目录，保留原目录。"""
    _studio_snapshot(backup, destination, True)


def _studio_models(planner_dir, rewrite_dir, nli_dir):
    """Load only the explicitly requested, verified offline models."""
    planner = None
    if planner_dir:
        from meeting_agent.studio.local_planner import LocalPlanner

        try:
            planner = LocalPlanner(planner_dir)
        except Exception:
            typer.echo("未能加载本地调查规划器。请核对 MLX 环境与模型目录。", err=True)
            raise typer.Exit(2) from None
    rewriter = None
    if rewrite_dir:
        from meeting_agent.studio.rewrite import LocalRewrite

        try:
            shared = planner if planner_dir and planner_dir.resolve() == rewrite_dir.resolve() else None
            rewriter = LocalRewrite(rewrite_dir, shared=shared)
        except Exception:
            typer.echo("未能加载本机单段压缩模型。请核对 MLX 环境与模型目录。", err=True)
            raise typer.Exit(2) from None
    verifier = None
    if nli_dir:
        from meeting_agent.studio.entailment import LocalEntailment

        try:
            verifier = LocalEntailment(nli_dir)
        except Exception:
            typer.echo("未能加载本地语义核验器。请核对模型指纹、分词器和可选依赖。", err=True)
            raise typer.Exit(2) from None
    return {"planner": planner, "rewriter": rewriter, "verifier": verifier}


@app.command("studio-tour")
def studio_tour(
    port: int = typer.Option(8002, min=1, max=65535),
    planner_dir: Path | None = None,
    rewrite_dir: Path | None = None,
    nli_dir: Path | None = None,
):
    """运行仅含合成材料的离线演练。关闭进程后清空临时工作区。"""
    from tempfile import TemporaryDirectory

    import uvicorn

    from meeting_agent.studio.tour import walkthrough

    tools = _studio_models(planner_dir, rewrite_dir, nli_dir)
    with TemporaryDirectory(prefix="meeting-studio-tour-") as folder:
        demo = walkthrough(Path(folder), **tools)
        typer.echo(f"会迹 · 临时演练 http://127.0.0.1:{port}/")
        typer.echo("合成会议仅保存在本机临时目录，正常停止服务后清除。请勿导入真实资料。")
        uvicorn.run(
            demo, host="127.0.0.1", port=port, workers=1, proxy_headers=False, access_log=False,
        )


@app.command()
def studio(
    port: int = typer.Option(8000, min=1, max=65535),
    data_dir: Path | None = None,
    offline: bool = False,
    mimo: bool = False,
    e5_dir: Path | None = None,
    cross_dir: Path | None = None,
    nli_dir: Path | None = None,
    planner_dir: Path | None = None,
    rewrite_dir: Path | None = None,
    speech_dir: Path | None = None,
):
    """启动会迹工作台。默认本地分析，可按次使用 Bohrium 或显式选择 MiMo。"""
    import uvicorn

    from meeting_agent.api import create_app

    options = {"data_dir": data_dir} if data_dir else {}
    settings = Settings(
        provider="fake",
        retrieval_mode="bm25",
        jev_mode="off",
        chunking_backend="lexical",
        model_reranker="none",
        **options,
    )
    gateway = None
    if mimo:
        from meeting_agent.studio.gateway import MiMoGateway

        if offline:
            typer.echo("--offline 与 --mimo 不能同时使用。", err=True)
            raise typer.Exit(2)
        try:
            gateway = MiMoGateway.from_settings(settings)
        except ValueError:
            typer.echo("会迹只支持 MiMo 官方端点，请检查 MIMO_BASE_URL。", err=True)
            raise typer.Exit(2) from None
        if not gateway.available:
            typer.echo("启用 MiMo 需要服务端 MIMO_API_KEY。", err=True)
            raise typer.Exit(2)
    semantic = None
    if e5_dir and cross_dir:
        typer.echo("请仅选择 --e5-dir 或 --cross-dir 中的一项。", err=True)
        raise typer.Exit(2)
    if e5_dir or cross_dir:
        from meeting_agent.studio.semantic import LocalCrossEncoder, LocalReranker

        try:
            semantic = LocalReranker(e5_dir) if e5_dir else LocalCrossEncoder(cross_dir)
        except (OSError, ValueError, ImportError, RuntimeError):
            typer.echo("未能加载本地语义模型。请检查可选依赖、权重与分词器指纹。", err=True)
            raise typer.Exit(2) from None
    tools = _studio_models(planner_dir, rewrite_dir, nli_dir)
    speech = None
    if speech_dir:
        from meeting_agent.studio.speech_import import LocalSpeech

        try:
            speech = LocalSpeech(speech_dir)
        except (OSError, ValueError, ImportError, RuntimeError):
            typer.echo("本机转写未启用。请核对 speech 可选依赖，使用 studio-speech-setup 校验模型目录。", err=True)
            raise typer.Exit(2) from None
    typer.echo(f"会迹工作台 http://127.0.0.1:{port}/")
    uvicorn.run(
        create_app(settings, offline=offline, gateway=gateway, semantic=semantic, speech=speech,
                   **tools),
        host="127.0.0.1",
        port=port,
        workers=1,
        proxy_headers=False,
        access_log=False,
    )


@app.command()
def serve(host: str = "127.0.0.1", port: int = 8000, fake: bool = False,
          offline: Annotated[bool, typer.Option(
              "--offline", help="使用规则模型和本机检索，禁用云网关和飞书投递。",
          )] = False):
    """单进程 API 与 /docs。--fake 仅替换生成模型。完全离线请用 --offline。"""
    import uvicorn

    from meeting_agent.api import create_app

    settings = Settings()
    if host not in {"127.0.0.1", "localhost", "::1"} and not settings.api_tokens:
        typer.echo("非本机监听需要配置 AGENT_API_TOKENS。", err=True)
        raise typer.Exit(2)
    if offline:
        settings = settings.model_copy(update={
            "provider": "fake", "jev_mode": "off", "retrieval_mode": "bm25",
            "chunking_backend": "lexical", "model_reranker": "none",
        })
        typer.echo("离线模式已关闭云网关和飞书投递。", err=True)
    elif fake:
        settings = settings.model_copy(update={"provider": "fake"})
        typer.echo("--fake 仅替换生成模型，已配置的云网关和飞书仍可经确认使用。"
                   "完全离线请用 serve --offline。", err=True)
    uvicorn.run(create_app(settings, offline=offline), host=host, port=port, workers=1,
                proxy_headers=False)


if __name__ == "__main__":
    app()
