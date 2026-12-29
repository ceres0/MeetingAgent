"""Run the locked service harness in a 1.56 process, with paths only.

The frozen balance_wire imports new prompt code via the input builder. The
1.56 service has no such module and needs only three pre-existing locations.
Do not copy any later product code into the reference environment.
"""

from types import SimpleNamespace
from unittest.mock import patch

from scripts import public_eval
from scripts.public_eval import link_legacy
from scripts.public_eval.enterprise_archive import PUBLIC


def paths():
    return SimpleNamespace(
        HOME=link_legacy.DATA / "balance-v1",
        LOCK=PUBLIC / "balance-freeze.json",
        GRADE=PUBLIC / "balance-readings.json",
    )


def run():
    link_legacy.original()
    with patch.object(public_eval, "balance_wire", paths(), create=True):
        from scripts.public_eval import balance_service

        balance_service.run(False)


if __name__ == "__main__":
    run()
