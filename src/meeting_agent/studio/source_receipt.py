"""Keep a bounded list of submitted IDs for reviewing specific failed requests.

A rejected answer must never become a success or a candidate for export.
This job-local adapter neither retains the response nor rewrites citations.
"""

import re

from meeting_agent.studio.grounding import _INLINE_ID

VALUE_ERRORS = frozenset(
    {"unverified_number", "unverified_quantity", "unverified_date", "unverified_relation"}
)
CODE = "review_extra_sources"
VALID_ID = re.compile(r"t[1-9][0-9]{0,6}")


def offered_refs(value, turn_ids):
    if not isinstance(value, dict) or value.keys() != {"items"}:
        return []
    items = value["items"]
    if not isinstance(items, list) or len(items) != 1:
        return []
    item = items[0]
    if not isinstance(item, dict) or item.keys() != {"text", "refs"}:
        return []
    refs = item["refs"]
    if not isinstance(refs, list) or not 6 <= len(refs) <= 8:
        return []
    if not all(isinstance(v, str) and VALID_ID.fullmatch(v) for v in refs):
        return []
    if (
        not isinstance(item["text"], str)
        or not 1 <= len(item["text"]) <= 800
        or not item["text"].strip()
    ):
        return []
    unique = set(refs)
    if len(unique) != len(refs):
        return []
    ordered = [k for k in turn_ids if k in unique]
    if len(ordered) != len(refs) or set(ordered) != unique:
        return []
    return ordered


def value_sources(value, turn_ids):
    """All-or-nothing navigation. No grouping, generated text or guessed IDs.

    Later rows may never reach the numeric validator. Check every citation
    before retaining any IDs, including explicit identifiers in the wording.
    """
    if not isinstance(value, dict) or value.keys() != {"items"}:
        return []
    items = value["items"]
    if not isinstance(items, list) or not 1 <= len(items) <= 8:
        return []
    referenced = set()
    for row in items:
        if not isinstance(row, dict) or row.keys() != {"text", "refs"}:
            return []
        line, refs = row["text"], row["refs"]
        if (
            not isinstance(line, str)
            or not 1 <= len(line) <= 800
            or not line.strip()
            or not isinstance(refs, list)
            or not 1 <= len(refs) <= 5
            or not all(isinstance(k, str) and VALID_ID.fullmatch(k) for k in refs)
            or len(set(refs)) != len(refs)
            or set(_INLINE_ID.findall(line)) - set(refs)
        ):
            return []
        referenced.update(refs)
    ordered = [name for name in turn_ids if name in referenced]
    if len(ordered) != len(referenced) or set(ordered) != referenced:
        return []
    return ordered


class SourceReceipt:
    """Synchronous forwarding for a single, already approved ask job."""

    def __init__(self, gateway):
        self.delegate = gateway
        self.provider = gateway.provider
        self.refs = []
        self.value_refs = []

    def complete(self, model, system, payload, limit):
        self.refs = []
        self.value_refs = []
        scope = tuple(row[0] for row in payload["turns"])
        result = self.delegate.complete(model, system, payload, limit)
        self.refs = offered_refs(result[0], scope)
        self.value_refs = value_sources(result[0], scope)
        return result
