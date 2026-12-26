"""Data authoring after final profile freeze; exact original spans, never chunk/rank input."""

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

from meeting_agent.hybrid_evaluation import _load_dataset

ROOT = Path("data/local/meeting-corpus/evaluation")


def main():
    profile = Path("reports/aspect-recall-v1/final-profile.json")
    assert profile.exists()
    selection = json.loads((ROOT / "retrieval-next-holdout-v3.selection.json").read_text())
    meetings = []
    by = {}
    for row in selection["selected"]:
        prepared = json.loads(
            (Path("data/local/meeting-corpus/prepared") / row["meeting_file"]).read_text()
        )
        text = prepared["transcript"]
        assert hashlib.sha256(text.encode()).hexdigest() == row["transcript_sha256"]
        record = {
            "meeting_id": row["record_id"],
            "source_record_id": row["record_id"],
            "source_corpus": row["source_corpus"],
            "group_id": row["group_id"],
            "language": row["language"],
            "visibility": "public",
            "benchmark_split": "test",
            "title": prepared["title"],
            "meeting_date": prepared.get("meeting_date"),
            "transcript": text,
            "transcript_sha256": row["transcript_sha256"],
            "source_split": row["source_split"],
        }
        meetings.append(record)
        by[row["record_id"]] = record
    cases = []

    def interval(mid, start, end):
        text = by[mid]["transcript"]
        while end > start and text[end - 1] in "\r\n":
            end -= 1
        return {"char_start": start, "char_end": end, "quote": text[start:end]}

    def phrase(mid, start, end=None):
        text = by[mid]["transcript"]
        assert text.count(start) == 1, start
        a = text.index(start)
        b = a + len(start) if end is None else text.index(end, a) + len(end)
        return interval(mid, a, b)

    def add(mid, suffix, question, facts, spans):
        cases.append(
            {
                "case_id": "retrieval-holdout-v3-" + mid + "-" + suffix,
                "meeting_id": mid,
                "question": question,
                "mode": "qa",
                "benchmark_split": "test",
                "language": by[mid]["language"],
                "source_corpus": by[mid]["source_corpus"],
                "annotation_provenance": "agent-authored/source-checked after algorithm freeze",
                "human_verified": False,
                "tags": ["new-source", "two-information-items"]
                if facts
                else ["new-source", "missing-information"],
                "expected": {
                    "type": "answer" if facts else "abstain",
                    "required_facts": facts,
                    "gold_spans": spans,
                    "gold_quotes": [s["quote"] for s in spans],
                },
            }
        )

    mid = "ami-ES2013a"
    add(
        mid,
        "unit-margin-volume",
        "What per-unit production cost and margin did the manager specify, and how many sales did the team finally calculate for the fifty-million-Euro profit target?",
        [
            "Production was to cost EUR12.50 per item, leaving EUR12.50 at a EUR25 selling price.",
            "The team settled on four million sales.",
        ],
        [interval(mid, 7501, 7768), interval(mid, 9834, 9909)],
    )
    add(
        mid,
        "buttons-menus",
        "What usability criticism did the UI Designer make of existing remotes, and what menu-based approach did Marketing suggest?",
        [
            "The UI Designer did not know what many buttons on the existing remote did.",
            "Marketing suggested an iPod-like interface with everything in menus.",
        ],
        [interval(mid, 12510, 12627), interval(mid, 13275, 13434)],
    )
    add(
        mid,
        "supplier-contract-absent",
        "Which manufacturing supplier was selected, and what signed contract number was stated?",
        [],
        [],
    )
    mid = "ami-ES2015a"
    add(
        mid,
        "lost-buttons",
        "What remedies were suggested for remotes getting lost and for clutter from rarely used buttons?",
        [
            "A tracking signal or alarm, potentially triggered by a wall button, was suggested to find a missing remote.",
            "A hidden panel was suggested for buttons not normally used except for programming.",
        ],
        [interval(mid, 17808, 18102), interval(mid, 18626, 18809)],
    )
    add(
        mid,
        "novelty-followup",
        "What commercial warning did Industrial Design give about novelty, and what follow-up work was assigned to Marketing?",
        [
            "A broadly accepted product was needed for large profits; novelty products might sell only a few units.",
            "Marketing was to provide user requirements.",
        ],
        [interval(mid, 20541, 20840), interval(mid, 22600, 22775)],
    )
    add(
        mid,
        "battery-capacity-absent",
        "What exact battery capacity in mAh was approved for the remote?",
        [],
        [],
    )
    mid = "vcsum-205336505"
    add(
        mid,
        "breadth-curriculum",
        "陈老师指出基础教育的科技创新教育存在哪两类不足？他建议开发什么样的课程？",
        ["参与面不够广，而且教育的深度不够。", "应开发适合推广、面向普及的科技教育课程。"],
        [
            phrase(mid, "第一个的，面不够广", "它的深度还是不够。"),
            phrase(
                mid,
                "然后还要一个重要的方面开发了适合于推广的面向普及的这种科技教育的课程",
                "这一点可能也很重要，谢谢大家。",
            ),
        ],
    )
    add(
        mid,
        "geography-practice",
        "张凯老师希望平台如何扩大服务地域，并怎样加强青少年的动手实践？",
        [
            "平台不应只面向深圳和广州等大城市，还应逐步向周边小城市和其他区域扩散。",
            "除了算法机会，还应提供真正动手做东西的机会，例如机器人实验室和物流机器人相关实践。",
        ],
        [
            phrase(mid, "所以不仅仅是深圳广州大城市是吧", "扩散到其他的区域去。"),
            phrase(
                mid,
                "所以我觉得我们这个平台也除了这些算法这方面提供这样的机会",
                "我们也有那个物流机器人了。",
            ),
        ],
    )
    add(
        mid,
        "approved-budget-date-absent",
        "论坛最终批准了多少万元的年度预算，并确定了哪一天正式开课？",
        [],
        [],
    )
    mid = "vcsum-208364976"
    add(
        mid,
        "tier1-two-directions",
        "传统Tier 1应如何兼顾原有优势和新的软件服务能力，以应对供应链变化？",
        [
            "继续做好硬件、基础软件及智能制造等传统优势，为汽车厂客户服务。",
            "提升软件开发、生态整合和智能服务推送能力，融入新的软件服务。",
        ],
        [
            phrase(mid, "继续把我们的硬件和基础软件", "为我们的汽车厂客户提供好的服务。"),
            phrase(
                mid,
                "那我们 tione 是不是可以在这个过程中来提升我们的软件的开发能力",
                "提供一些智能的服务的推送的能力。",
            ),
        ],
    )
    add(
        mid,
        "supply-research",
        "嘉宾提出了什么办法应对供应商断供？对汽车芯片的中长期研发支持又有什么建议？",
        [
            "设计时为物料准备两到三种不同供应商的备用零件。",
            "政府可设立针对汽车电子的中长期科技项目。",
        ],
        [
            phrase(mid, "任何的一个物料我们都会有两到三种备用的可选的供应商的不同的零件。"),
            phrase(mid, "政府是可以设立一些比如说针对汽车电子相关的一些中长期的一些科技项目的。"),
        ],
    )
    add(
        mid,
        "fab-investment-date-absent",
        "本次论坛最终敲定的新晶圆厂投资金额和投产日期分别是多少？",
        [],
        [],
    )
    data = {
        "dataset_id": "retrieval-next-holdout-v3",
        "version": 1,
        "annotation_provenance": "agent-authored/source-checked after final profile freeze",
        "human_verified": False,
        "created_at": datetime.now(UTC).isoformat(),
        "profile_sha256": hashlib.sha256(profile.read_bytes()).hexdigest(),
        "review_notes": "Single agent read original transcripts after freeze and checked exact source spans, without chunk boundaries or retrieval outputs. No human blind review; no claim of exhaustive equivalent evidence.",
        "meetings": meetings,
        "cases": cases,
    }
    path = ROOT / "retrieval-next-holdout-v3.json"
    with path.open("x") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    _, checksum = _load_dataset(path)
    print(
        {
            "cases": len(cases),
            "answerable": sum(bool(c["expected"]["gold_spans"]) for c in cases),
            "gold_spans": sum(len(c["expected"]["gold_spans"]) for c in cases),
            "sha256": checksum,
        }
    )


if __name__ == "__main__":
    main()
