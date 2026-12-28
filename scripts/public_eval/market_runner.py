"""Use the pinned two-model protocol with the independent Shanghai panel."""

from unittest.mock import patch

from scripts.public_eval import selective_runner as earlier
from scripts.public_eval.enterprise_archive import PUBLIC
from scripts.public_eval.market_inputs import HOME, SAMPLE

LOCK = PUBLIC / "market-freeze.json"
GRADE = PUBLIC / "market-readings.json"
TYPES = PUBLIC / "market-types.json"
NOTES = PUBLIC / "market-precision.json"
VERSIONS = {
    "1.47.0": "reference",
    "1.51.0": "baseline",
    "1.54.0": "second",
    "1.55.0": "candidate",
    "1.56.0": "release",
}
generator = earlier.generator


def cohort():
    return patch.multiple(
        earlier,
        HOME=HOME,
        SAMPLE=SAMPLE,
        LOCK=LOCK,
        GRADE=GRADE,
        TYPES=TYPES,
        NOTES=NOTES,
        VERSIONS=VERSIONS,
    )


if __name__ == "__main__":
    with cohort():
        earlier.main()
