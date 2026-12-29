"""Keep a bounded list of submitted source IDs when a single answer over-cites.

A rejected answer must never become a success or a candidate for export.
This job-local adapter neither retains the response nor rewrites citations.
"""

import re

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


class SourceReceipt:
    """Synchronous forwarding for a single, already approved ask job."""

    def __init__(self, gateway):
        self.delegate = gateway
        self.provider = gateway.provider
        self.refs = []

    def complete(self, model, system, payload, limit):
        self.refs = []
        scope = tuple(row[0] for row in payload["turns"])
        result = self.delegate.complete(model, system, payload, limit)
        self.refs = offered_refs(result[0], scope)
        return result
