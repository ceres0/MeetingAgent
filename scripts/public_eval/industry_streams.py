"""Account for non-navigable multi-item responses in the length diagnostic.

The historical single-item checker assumed every JSON rejection would have
one valid, long citation list. A response with a long list inside a batch
is invalid too, but its rejected IDs must not be offered as evidence.
"""

from contextlib import contextmanager
from unittest.mock import patch

from meeting_agent.studio.gateway import AgentError
from meeting_agent.studio.intelligence import POLICY, QUESTION
from meeting_agent.studio.source_receipt import SourceReceipt
from scripts.public_eval import industry_checks as checks
from scripts.public_eval import turns_length as length
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.exchange_service import Recorded
from scripts.public_eval.exchange_wire import decode


def navigation(row):
    if row["status"] != "format":
        return 0
    gate = Recorded(row)
    adapter = SourceReceipt(gate)
    try:
        data, _ = adapter.complete("recorded", POLICY + QUESTION, row["payload"], 2200)
    except AgentError as exc:
        require(
            gate.calls == 1 and exc.code == "invalid_response" and not adapter.refs,
            "unexpected failure",
        )
        return 0
    require(gate.calls == 1, "additional request")
    if adapter.refs:
        return len(adapter.refs)
    width = len(row["payload"]["turns"])
    require(
        decode(width, row["raw"])[0] == "format" and not adapter.value_refs, "different decoder"
    )
    require(
        isinstance(data, dict)
        and isinstance(data.get("items"), list)
        and len(data["items"]) > 1
        and any(
            isinstance(v, dict) and isinstance(v.get("refs"), list) and len(v["refs"]) > 5
            for v in data["items"]
        ),
        "unknown schema failure",
    )
    return 0


@contextmanager
def diagnosis():
    with checks.session(), patch.object(length, "navigation", navigation):
        yield


if __name__ == "__main__":
    with diagnosis():
        checks.lengths(True)
