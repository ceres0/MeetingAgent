"""Match a complete public issue identifier in local text. Never resolve a URL."""

import re
from dataclasses import dataclass

_NAME = r"[a-z0-9](?:[-a-z0-9]{0,37}[a-z0-9])?"
_REPO = r"[-a-z0-9_.]{1,100}"
_NUMBER = r"[1-9][0-9]{0,10}"
_URL = re.compile(
    rf"https?://github\.com/({_NAME})/({_REPO})/(?:issues|pull)/({_NUMBER})/?(?:[?#]\S*)?",
    re.ASCII | re.I,
)
_SHORT = re.compile(rf"({_NAME})/({_REPO})#({_NUMBER})", re.ASCII | re.I)


@dataclass(frozen=True)
class Issue:
    slug: str
    number: str

    @property
    def terms(self):
        return (
            self.slug + "#" + self.number,
            self.slug + "/issues/" + self.number,
            self.slug + "/pull/" + self.number,
        )

    def pattern(self):
        key = re.escape(self.slug)
        return re.compile(
            rf"(?<![a-z0-9_.:/@-])(?:https?://github\.com/{key}/(?:issues|pull)/|{key}#){self.number}(?![a-z0-9_])",
            re.ASCII | re.I,
        )


def issue_key(text):
    if found := _SHORT.fullmatch(text.strip()) or _URL.fullmatch(text.strip()):
        return Issue(found[1].lower() + "/" + found[2].lower(), found[3])
    return None
