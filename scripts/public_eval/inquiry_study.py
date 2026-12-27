"""Read public-only replay stores. Keep IDs, URLs, text and per-case traces local."""

import argparse
import json
import math
import statistics
import time
from collections import Counter
from pathlib import Path

from meeting_agent.storage import Store
from meeting_agent.studio.continuity import Agenda, brief
from meeting_agent.studio.inquiry import Inquiry, Investigation, investigate
from scripts.public_eval.brief_issues import mentions, prompt
from scripts.public_eval.inquiry_archive import WORK
from scripts.public_eval.sources import digest


class Fixed(Investigation):
    """An exhaustive task checklist or a deterministic topic checklist."""

    def next_link(self):
        return next(iter(sorted(set(self.references) - self.visited)), None)

    def run(self):
        actions = (
            ["recent_topic", "history", "follow_link"]
            if self.primary_topic
            else ["open_tasks", "read_origins", "search_records", "search_titles", "check_replies"]
        )
        for tool in actions[: self.request.max_steps]:
            if tool == "follow_link" and not self.next_link():
                continue
            self.execute(tool)
            self.done.add(tool)
            self.trace.append({"tool": tool, "selected_by": "fixed"})


def names(text):
    return {prompt(key) for key in mentions(text)}


def score_topics(store, arm, split, model, *, strategy=None, limit=3):
    data = json.loads((WORK / "topics.json").read_text())
    docs = data["documents"]
    groups = {(family, ticket): mids for family, ticket, mids in data["topics"][split]}
    for (family, topic), mids in groups.items():
        seconds = set()
        for mid in mids:
            for text in docs[mid].values():
                markers = names(text)
                if topic in markers:
                    seconds.update(markers - {topic})
        related = {k: set(groups[family, k]) - set(mids) for k in seconds}
        possible = any(related.values())
        if not seconds and len(mids) == 1:
            continue
        project = data["projects"][family]
        space = data["workspace"]
        q = Inquiry(
            project_id=project,
            subject=topic,
            planner="model" if model else "local",
            goal="核对最早和最近的来源，追查关联工单在其他场次的独立记录",
            max_steps=limit,
        )
        flags = Counter(
            questions=1,
            endpoints=int(len(mids) > 1),
            linked=int(bool(related)),
            possible=int(possible),
            multiple=int(len(related) > 1),
        )
        tick = time.perf_counter()
        if arm == "brief":
            result = brief(
                store, space, Agenda(project_id=project, topics=[topic], include_history=True)
            )
            evidence = result["topics"][0]["evidence"]
            follow = []
            trace = []
        else:
            result = investigate(
                store,
                space,
                q,
                model,
                strategy=strategy or (Fixed if arm in {"fixed", "ordered"} else Investigation),
            )
            evidence = result["evidence"]
            follow = result["related"]
            trace = result["trace"]
            flags.update(
                steps=len(trace),
                model_calls=result["planner"]["calls"],
                fallback=int(result["planner"]["fallback"]),
                documents=result["coverage"]["documents_read"],
                limited=int(result["state"] == "partial"),
            )
        dt = time.perf_counter() - tick
        covered = set()
        short = False
        for v in evidence:
            m = v["meeting_id"]
            if m in mids and topic in names(docs[m][v["ref"]]) and topic in names(v["text"]):
                covered.add(m)
            else:
                short = True
        joint = False
        found_targets = set()
        weak = False
        invalid = False
        for chain in follow:
            via = chain["via"]
            target = chain["subject"]
            first = via["meeting_id"]
            anchored = (
                first in mids
                and {topic, target} <= names(docs[first][via["ref"]])
                and {topic, target} <= names(via["text"])
            )
            for item in chain["evidence"]:
                second = item["meeting_id"]
                grounded = (
                    anchored
                    and second != first
                    and target in names(docs[second][item["ref"]])
                    and target in names(item["text"])
                )
                if not grounded:
                    invalid = True
                elif second in related.get(target, set()):
                    joint = True
                    found_targets.add(target)
                else:
                    weak = True
        flags.update(
            matched=int(len(mids) > 1 and {mids[0], mids[-1]} <= covered),
            independent=int(joint),
            repeated_pair=int(weak),
            chain_mismatch=int(invalid),
            direct_mismatch=int(short),
            no_eligible=int(not possible),
            no_follow=int(not possible and not follow),
        )
        if strategy:
            flags.update(
                target_count=sum(bool(v) for v in related.values()),
                targets_displayed=len(found_targets),
                cards=len(evidence) + sum(1 + len(c["evidence"]) for c in follow),
                success=int(
                    {mids[0], mids[-1]} <= covered
                    and (joint if possible else not follow)
                    and not invalid
                    and not weak
                    and not short
                ),
                prefilter=result["coverage"]["text_prefilter"],
                passes=result["coverage"]["filter_passes"],
                characters=result["decoded"],
                indexed=result["index_chars"],
            )
        yield digest(family + "|" + topic), flags, dt, [s["tool"] for s in trace]


def score_tasks(store, arm, split, model):
    group = "i18n" if split == "dev" else "apa"
    data = json.loads((WORK / "tasks.json").read_text())[group]
    for code, tid, day, history in data["tasks"]:
        q = Inquiry(project_id=data["pid"], task_id=tid, max_steps=5)
        tick = time.perf_counter()
        result = investigate(
            store,
            "local",
            q,
            model,
            strategy=Fixed if arm in {"fixed", "ordered"} else Investigation,
        )
        elapsed = time.perf_counter() - tick
        (finding,) = result["findings"]
        if finding["task_id"] != tid or finding["version"] != 1 or not result["read_only"]:
            raise ValueError("task scope")
        origins = [v for v in finding["evidence"] if v["kind"] == "origin"]
        notes = [v for v in finding["evidence"] if v["kind"] == "notice"]
        latest = notes[0] if notes else {}
        linked = bool(
            history
            and finding["identity"] == "ACTION-" + code
            and latest.get("meeting_date") == history[-1][0]
            and latest.get("signal") == history[-1][1]
            and "action-" + code in latest.get("text", "").lower()
        )
        counts = Counter(
            questions=1,
            with_event=int(bool(history)),
            without_event=int(not history),
            origin=int(bool(origins and origins[0]["meeting_date"] == day)),
            event=int(linked),
            wrong=int(bool(notes) and not linked),
            no_event_ok=int(not notes and not history),
            inferred_done=int(finding["verdict"] == "reported"),
            limited=int(result["state"] == "partial"),
            conflicts=int(finding["verdict"] == "conflict"),
            steps=result["coverage"]["steps"],
            documents=result["coverage"]["documents_read"],
        )
        yield digest(group + ":" + code), counts, elapsed, [v["tool"] for v in result["trace"]]


def evaluate(source, split, arm, planner=None):
    handler = score_tasks if source == "tasks" else score_topics
    file = "notices/business.db" if source == "tasks" else "topics.sqlite"
    store = Store(WORK / file)

    def state():
        with store._connection() as db:
            return db.execute("SELECT count(*),sum(version) FROM task_progress").fetchone()[
                :
            ], db.execute("SELECT count(*) FROM tasks").fetchone()[0]

    try:
        before = state()
        totals = Counter()
        timings = []
        rows = {}
        for key, flags, elapsed, trace in handler(store, arm, split, planner):
            if key in rows:
                raise ValueError("non-unique key")
            totals.update(flags)
            timings.append(elapsed * 1000)
            rows[key] = [dict(flags), trace]
        if before != state():
            raise ValueError("unexpected task writes")
    finally:
        store.close()
    stats = {
        "counts": dict(totals),
        "keys": digest("|".join(sorted(rows))),
        "task_state_unchanged": True,
        "p50_ms": round(statistics.median(timings), 2),
        "p95_ms": round(sorted(timings)[math.ceil(len(timings) * 0.95) - 1], 2),
    }
    report = {"summary": stats, "cases": rows}
    print(source, split, arm, stats, flush=True)
    return report


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source", choices=("tasks", "topics"))
    p.add_argument("split", choices=("dev", "test"))
    p.add_argument(
        "arms",
        nargs="+",
        choices=("brief", "fixed", "first", "adaptive", "model", "final", "ordered"),
    )
    p.add_argument("--model-dir", type=Path)
    a = p.parse_args()
    for arm in a.arms:
        if a.source == "tasks" and arm in ("model", "brief"):
            p.error("use earlier-tasks.json as the existing backlog baseline")
        path = WORK / f"{a.source}-{a.split}-{arm}.json"
        if path.exists():
            raise ValueError("existing replay")
        local = None
        if arm == "model":
            from meeting_agent.studio.local_planner import LocalPlanner

            local = LocalPlanner(a.model_dir)
        out = evaluate(a.source, a.split, arm, local)
        with path.open("x") as f:
            json.dump(out, f)
