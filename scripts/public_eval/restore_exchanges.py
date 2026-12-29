"""Recover local replay packets only for byte-identical, independently recreated first answers."""

import argparse

from scripts.public_eval import cross_wire, exchange_packet, exchange_wire
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save


def compare(current, recorded):
    """A new machine has its own clock. Everything else must match exactly."""

    def immutable(data):
        return {
            k: {field: v for field, v in block.items() if field != "ms"}
            for k, block in data.items()
        }

    require(
        immutable(current) == immutable(recorded), "do not transfer votes to changed model answers"
    )


def first():
    recorded = load(PUBLIC / "exchange-test-generation.json")
    compare(exchange_packet.stats("test"), recorded)
    exchange_packet.generate("test")
    pack = load(exchange_wire.HOME / "test-pack.json")
    require(
        sha(canonical(pack)) == "d27d751dfc3639a0aff2c74cbccebd779caad92dcef4464d4fee766196ecfd01",
        "first release packet",
    )


def second():
    recorded = load(cross_wire.GEN)
    compare(cross_wire.stats(), recorded)
    batch, order = cross_wire.packet()
    ledger = load(cross_wire.GRADE)
    require(
        sha(canonical(batch)) == ledger["pack"]
        and sha(canonical(order)) == ledger["order"]
        and len(order) == ledger["unique"],
        "different order or service packet",
    )
    save(cross_wire.HOME / "cross-pack.json", batch)
    print(len(batch["rows"]), ledger["pack"])


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("study", choices=("exchange", "cross"))
    a = p.parse_args()
    if a.study == "exchange":
        first()
    else:
        second()
