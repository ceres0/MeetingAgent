"""Keep unconfirmed identity and incomplete objects out of batch actions on recordings."""

import re

_FRAGMENT = re.compile(
    r"^(?:处理|确认|统计|整理|核对|汇报|回答|问|询问|说明|跟进|沟通|联系|协调|测试|安排|提交|负责|提醒|看)(?:一下|起来|一下子)?[吧呀啊哈嘛嘞呢哦]*$"
)
_FILLER = re.compile(r"^(?:呃|嗯|这个|那个|就是|比如说|具体|简单|负责|先|进行一些)+")
_ROLE = re.compile(r"负责人(?:[啊呃呢呀吧嘛，。]|$)|(?:各个|每个|一个|这个|那个|所有|项目)负责人")


def screen(doc, actions):
    recorded = {i for i, p in enumerate(doc.get("parts", [])) if p.get("recording")}
    if not recorded:
        return actions, []
    turns = {r["id"]: r for r in doc["turns"]}
    candidates = []
    checks = []
    for item in actions:
        cited = [turns[i] for i in item["refs"]]
        if not any(t.get("part") in recorded for t in cited):
            candidates.append(item)
            continue
        latest = cited[-1]
        label = item.get("owner")
        clean = re.sub(r"[\W_]+", "", item["text"])
        content = _FILLER.sub("", clean)
        weak = bool(
            re.fullmatch("[一-鿿]{1,2}", content) or _FRAGMENT.fullmatch(content) or not content
        )
        if (label and not any(label == t.get("speaker") for t in cited)) or _ROLE.search(
            latest["text"]
        ):
            reason = "check_owner"
        elif weak:
            reason = "incomplete_object"
        else:
            candidates.append({**item, "from_recording": True})
            continue
        checks.append({"ref": latest["id"], "kind": reason})
    return candidates, checks
