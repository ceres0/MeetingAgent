"""CLI entry points, using the same application service as HTTP."""

import json
from contextlib import ExitStack, contextmanager
from pathlib import Path
from uuid import uuid4

import typer

from meeting_agent.config import Settings
from meeting_agent.hybrid_retrieval import RetrievalService
from meeting_agent.provider import FakeModel, make_model
from meeting_agent.schemas import ApprovalRequest, MeetingInput, RunRequest
from meeting_agent.storage import Store
from meeting_agent.workflow import Workflow

app = typer.Typer(help="DecisionOps：会议证据与人工审批 Agent", no_args_is_help=True)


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
                        max_context_chars=settings.max_context_chars, retriever=retriever)
        resources.callback(flow.close)
        yield store, flow


@app.command()
def ingest(path: Path, data_dir: Path | None = None):
    """导入 JSON 会议（不会调用模型，也不会自动创建待办）。"""
    settings = Settings()
    root = data_dir or settings.data_dir
    root.mkdir(parents=True, exist_ok=True)
    meeting = MeetingInput.model_validate_json(path.read_text(encoding="utf-8"))
    emit(Store(root / "business.db").create_meeting("local", meeting))


@app.command()
def run(meeting_id: str, question: str, actions: bool = False, fake: bool = False,
        key: str | None = None, data_dir: Path | None = None, retrieval: str | None = None):
    """执行检索与提案；--actions 进入行动模式，暂停等待独立审批。"""
    with service(data_dir, fake, retrieval) as (_, flow):
        emit(flow.start("local", RunRequest(meeting_id=meeting_id, question=question,
                                            mode="actions" if actions else "qa",
                                            idempotency_key=key or uuid4().hex)))


@app.command()
def show(run_id: str, data_dir: Path | None = None):
    """查看持久状态，无需模型密钥。"""
    with service(data_dir, fake=True) as (_, flow):
        emit(flow.get("local", run_id))


@app.command()
def approve(run_id: str, proposal_hash: str, reject: bool = False,
            data_dir: Path | None = None):
    """批准所显示的提案哈希；--reject 拒绝。审批不会再次调用模型。"""
    with service(data_dir, fake=True) as (_, flow):
        emit(flow.resume("local", run_id, ApprovalRequest(proposal_hash=proposal_hash,
                                                          decision="reject" if reject else "approve")))


@app.command()
def retry(run_id: str, fake: bool = False, data_dir: Path | None = None):
    """在同一 run 的检查点继续失败流程。provider 应与原 run 一致。"""
    with service(data_dir, fake) as (_, flow):
        emit(flow.retry("local", run_id))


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
                   data_dir: Path | None = None):
    """原子、幂等导入会议输入，返回源ID到运行ID的映射；不导入参考答案。"""
    from meeting_agent.corpus import import_corpus

    root = data_dir or Settings().data_dir
    root.mkdir(parents=True, exist_ok=True)
    store = Store(root / "business.db")
    try:
        result = import_corpus(store, corpus, source_corpus=source, split=split, limit=limit,
                               include_private=include_private, record_id=record_id)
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


@app.command()
def serve(host: str = "127.0.0.1", port: int = 8000, fake: bool = False):
    """单 worker HTTP API 与 /docs；配置服务端 API key 后才能绑定外网。"""
    import uvicorn

    from meeting_agent.api import create_app

    settings = Settings()
    if host not in {"127.0.0.1", "localhost", "::1"} and not settings.api_tokens:
        typer.echo("非本机监听需要配置 AGENT_API_TOKENS。", err=True)
        raise typer.Exit(2)
    if fake:
        settings = settings.model_copy(update={"provider": "fake"})
    uvicorn.run(create_app(settings), host=host, port=port, workers=1, proxy_headers=False)


if __name__ == "__main__":
    app()
