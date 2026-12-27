"""Fixed sensitivity exclusions, independent of model decisions and scores."""

import re

METADATA = re.compile(
    r"^(?:会议主题|会议时间|会议地点|演[讲講]者|地[点點]|地址|[0-2]?\d:\d\d[- ]|[（(]\d+[时時]\d+分[)）])"
)


def is_content(text):
    return not (METADATA.match(text) or "](" in text)
