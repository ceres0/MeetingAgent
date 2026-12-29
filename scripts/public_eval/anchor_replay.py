"""Launch the frozen replay despite a name collision in unittest.mock.patch.multiple."""

from contextlib import contextmanager
from unittest.mock import patch

from scripts.public_eval import anchor_service


class ReplayPatch:
    """Bind the runner's target function separately from mock's target argument."""

    object = staticmethod(patch.object)
    dict = staticmethod(patch.dict)

    @staticmethod
    @contextmanager
    def multiple(module, /, **changes):
        if "target" in changes:
            with (
                patch.object(module, "target", changes.pop("target")),
                patch.multiple(module, **changes),
            ):
                yield
        else:
            with patch.multiple(module, **changes):
                yield


def launch():
    with patch.object(anchor_service, "patch", ReplayPatch):
        anchor_service.replay()


if __name__ == "__main__":
    launch()
