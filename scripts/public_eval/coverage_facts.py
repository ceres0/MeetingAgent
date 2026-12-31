"""Check independently selected facts without showing the reference to the generators."""

from scripts.public_eval.coverage_sources import DATA, HOME
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

FACTS = PUBLIC / "coverage-facts.json"


def reviewed():
    lists = [load(HOME / ("facts-" + name + ".json")) for name in ("a", "b")]
    changes = load(HOME / "fact-review.json")
    touched = set()
    for name, i, j, text, quotes, reason in changes:
        key = (name, i, j)
        require(
            name in ("a", "b")
            and 1 <= i <= 32
            and 1 <= j <= 2
            and key not in touched
            and reason
            and text,
            "invalid audit",
        )
        touched.add(key)
        fact = lists[int(name == "b")][i - 1][j - 1]
        fact[1:] = text, quotes
    result = []
    for row, a, b in zip(load(DATA), *lists, strict=True):
        require(len(a) == len(b) == 2, "two facts per ballot")
        for n, summary, quotes in a + b:
            require(1 <= n <= len(row[-1]) and summary and 1 <= len(quotes) <= 3, "fact")
            start = 0
            for q in quotes:
                require(2 <= len(q) <= 26, "quote size")
                start = row[-1][n - 1][1].index(q, start) + len(q)
        result.append(a + b)
    return result


def anchored(entry, item):
    n, _, quotes = entry
    if item["refs"] != ["t" + str(n)]:
        return False
    start = 0
    for q in quotes:
        at = item["text"].find(q, start)
        if at < 0:
            return False
        start = at + len(q)
    return True


def seal():
    keys = reviewed()
    record = dict(
        files={
            p: sha((HOME / p).read_bytes())
            for p in ("facts-a.json", "facts-b.json", "fact-review.json")
        },
        revised=len(load(HOME / "fact-review.json")),
        digest=sha(canonical(keys)),
        anchors=[[[n, [len(q) for q in quotes]] for n, _, quotes in facts] for facts in keys],
    )
    save(FACTS, record)
    print(len(keys), "locked pairs of reference sets", record["revised"], "corrections")


if __name__ == "__main__":
    seal()
