"""Provider-neutral transport results; no prompts or raw errors enter telemetry."""

from dataclasses import dataclass, field


@dataclass
class ModelResponse:
    content: str
    usage_metadata: dict | None = None
    response_metadata: dict = field(default_factory=dict)


class TransportError(RuntimeError):
    def __init__(self, code: str, *, transient: bool = False,
                 usage_metadata: dict | None = None, finish_reason: str | None = None):
        super().__init__(code)
        self.code = code
        self.transient = transient
        self.usage_metadata = usage_metadata
        self.finish_reason = finish_reason
