"""Compare retrieval and optionally test explicit reference-selected evidence.

The oracle call is a controlled diagnostic, never a replacement benchmark score.
Only explicit public/synthetic fixtures are accepted; no proposal is executed.
"""

import argparse
import hashlib
import json
from pathlib import Path

from meeting_agent.config import Settings
from meeting_agent.provider import ModelError, make_model
from meeting_agent.retrieval import chunk_transcript, retrieve
from meeting_agent.validation import validate_draft


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("case_id")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--oracle-call", action="store_true")
    args = parser.parse_args()
    if args.output.exists():
        raise SystemExit("Refusing to overwrite a diagnostic report.")
    dataset = json.loads(args.dataset.read_bytes())
    report = json.loads(args.report.read_bytes())
    original_config = report.get("configuration", report)
    case = next(c for c in dataset["cases"] if c["case_id"] == args.case_id)
    original = next(c for c in report["cases"] if c["case_id"] == args.case_id)
    meeting = next(m for m in dataset["meetings"] if m["meeting_id"] == case["meeting_id"])
    if meeting.get("visibility") not in {"public", "synthetic"}:
        raise SystemExit("Public/synthetic data only.")
    chunks = chunk_transcript(meeting["meeting_id"], meeting["transcript"])
    gold = case["expected"]["gold_quotes"]

    def coverage(selected):
        return {"gold_quotes_present": [any(quote in chunk["text"] for chunk in selected) for quote in gold],
                "context_chars": sum(len(c["text"]) for c in selected),
                "ordinals": [c["ordinal"] for c in selected]}

    raw_query = [c.model_dump() for c in retrieve(chunks, [case["question"]],
        max_chars=original_config["max_context_chars"])]
    oracle = [c.model_dump() for c in chunks if any(quote in c.text for quote in gold)]
    if not all(coverage(oracle)["gold_quotes_present"]):
        raise SystemExit("This diagnostic requires whole gold quotes mapped to source chunks.")
    result = {"case_id": case["case_id"], "kind": "reference_selected_evidence_diagnostic",
              "dataset_sha256": hashlib.sha256(args.dataset.read_bytes()).hexdigest(),
              "original_report_sha256": hashlib.sha256(args.report.read_bytes()).hexdigest(),
              "production_plan": original["result"].get("plan"),
              "production_context": coverage(original["result"].get("evidence", [])),
              "raw_question_context": coverage(raw_query),
              "oracle_context": coverage(oracle),
              "limitations": ["Oracle chunks are selected using known reference evidence; this is label leakage by design for diagnosis only.",
                              "A successful oracle call does not change the original end-to-end failure or prove a production fix."]}
    if args.oracle_call:
        settings = Settings()
        if (not settings.is_real_provider
                or settings.provider != original_config.get("provider")
                or settings.effective_model != original_config.get("model")):
            raise SystemExit("Diagnostic must use the original real model.")
        if sum(len(c["text"]) for c in oracle) > settings.max_context_chars:
            raise SystemExit("Oracle context exceeds the existing context budget.")
        result["provider"] = settings.provider
        result["model"] = settings.effective_model
        result["max_output_tokens"] = settings.effective_max_output_tokens
        result["provider_package_versions"] = settings.provider_package_versions
        try:
            draft, usage = make_model(settings).complete("draft", {
                "question": case["question"], "mode": case.get("mode", "qa"),
                "evidence": oracle, "errors": [], "previous_draft": None,
            })
            result["oracle_result"] = {"draft": draft, "usage": usage,
                                       "validation_errors": validate_draft(draft, oracle, mode=case.get("mode", "qa")),
                                       "evidence": oracle, "semantic_review_status": "pending"}
        except ModelError as exc:
            result["oracle_result"] = {"error_code": exc.code, "usage": exc.usage}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({key: value for key, value in result.items() if key not in {"oracle_result", "production_plan"}}, ensure_ascii=False))


if __name__ == "__main__":
    main()
