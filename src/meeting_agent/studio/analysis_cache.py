"""Reuse derived read-only analyses after reloading the authorized document.

Never use this store to resolve a meeting, authorize access or answer a question
directly. A cache hit is valid only for the current source and content revision.
"""

import json
import time
from collections import OrderedDict
from concurrent.futures import Future
from threading import Lock


class AnalysisCache:
    def __init__(self, *, limit=8 * 1024 * 1024, capacity=32, ttl=300, clock=time.monotonic):
        self.limit = limit
        self.capacity = capacity
        self.ttl = ttl
        self.clock = clock
        self._values = OrderedDict()
        self._loading = {}
        self._bytes = 0
        self._lock = Lock()

    def _remove(self, key):
        self._bytes -= len(self._values.pop(key)[1])

    def clear(self):
        with self._lock:
            self._values.clear()
            self._loading.clear()
            self._bytes = 0

    def invalidate(self, workspace, meeting_id):
        with self._lock:
            for key in list(self._values):
                if key[:2] == (workspace, meeting_id):
                    self._remove(key)
            for key in list(self._loading):
                if key[:2] == (workspace, meeting_id):
                    del self._loading[key]

    def get(self, workspace, doc, kind, build, *, section=None):
        key = (
            workspace,
            doc["meeting_id"],
            doc["source_revision"],
            doc["content_revision"],
            kind,
            section,
        )
        return self._resolve(key, build)

    def project_links(self, workspace, project_id, revision, build):
        """Only locators. Project access and current task versions must already be checked."""
        return self._resolve((workspace, ("project", project_id), revision, "links"), build)

    def _resolve(self, key, build):
        with self._lock:
            now = self.clock()
            for old in list(self._values):
                if self._values[old][0] <= now:
                    self._remove(old)
            row = self._values.get(key)
            if row:
                self._values.move_to_end(key)
            else:
                leader = key not in self._loading
                pending = self._loading.setdefault(key, Future())
        if row:
            return json.loads(row[1])
        if not leader:
            return json.loads(pending.result())
        try:
            value = build()
            # Store serialized bytes so nested mutations cannot affect another
            # response. Bound retained payload size even on very large meetings.
            data = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
            with self._lock:
                if self._loading.get(key) is pending and len(data) <= self.limit:
                    self._values[key] = (self.clock() + self.ttl, data)
                    self._bytes += len(data)
                    while len(self._values) > self.capacity or self._bytes > self.limit:
                        self._remove(next(iter(self._values)))
            pending.set_result(data)
            return value
        except BaseException as exc:
            pending.set_exception(exc)
            raise
        finally:
            with self._lock:
                if self._loading.get(key) is pending:
                    del self._loading[key]
