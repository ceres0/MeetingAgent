import {
  h,
  div,
  span,
  group,
  btn,
  choice,
  sub,
  input,
  badge,
  modal,
  buttons,
  closeModal,
  primary,
} from "./ui.js";

export function wordReviewLabel(file) {
  const data = JSON.parse(file.content);
  if (!data.candidates?.length) return "核对正文";
  if (data.selected?.length) return "已选 " + data.selected.length + " 组问答";
  return "核对 " + data.candidates.length + " 组问答";
}

// Keep a separate draft. Searching, paging or switching to the body never
// changes a selection. The server derives the ranges again before ingestion.
export function reviewGroups(data, timed, reading) {
  if (!data.candidates?.length) return null;
  const selected = new Set(data.selected || []);
  const values = new Map(
    data.blocks.filter((b) => b.paragraph).map((b) => [b.paragraph, b.text]),
  );
  const cards = data.candidates.map((item) => {
    const response = [];
    for (let n = item.first; n <= item.last; n++)
      if (values.has(n)) response.push(values.get(n));
    return {
      ...item,
      question: values.get(item.prompt),
      reply: response.join("\n"),
    };
  });
  const count = h("span", { class: "muted", role: "status" });
  const list = div("word-groups");
  const query = input("", {
    type: "search",
    "aria-label": "查找建议问答",
    placeholder: "查找提问或回复",
    maxlength: 160,
  });
  const toggle = btn("查看完整正文", () => flip(), "plain link sm", "file");
  const bulk = btn("全选", () => setAll(true), "btn sm");
  const clear = btn("全部取消", () => setAll(false), "btn sm");
  const contents = group(
    sub(
      "根据问答标题和编号推测。请核对每组的结束位置，未选的文字仍保留在原文。",
    ),
    query,
    div("word-controls", count, div("row", bulk, clear)),
    list,
  );
  const controls = group(
    div("row wrap", badge(cards.length + " 组可能的问答", "violet"), toggle),
    contents,
  );
  const size = 4;
  let start = 0;
  const show = () => {
    count.textContent = "已选 " + selected.size + " / " + cards.length + " 组";
    timed.node.disabled = selected.size > 0;
    const narrowed = !!query.value.trim();
    bulk.disabled =
      timed.node.checked || selected.size === cards.length || narrowed;
    clear.disabled = !selected.size || narrowed;
    bulk.title = clear.title = narrowed
      ? "清空搜索后再批量选择"
      : "修改全部问答";
  };
  function flip() {
    contents.hidden = !contents.hidden;
    reading.hidden = !contents.hidden;
    toggle.replaceChildren(contents.hidden ? "返回问答建议" : "查看完整正文");
  }
  function setAll(yes) {
    if (query.value.trim() || timed.node.checked) return;
    selected.clear();
    if (yes) for (const item of cards) selected.add(item.prompt);
    update(start);
  }
  function update(index) {
    const term = query.value.trim().toLowerCase();
    const items = term
      ? cards.filter(
          (v) =>
            v.question.toLowerCase().includes(term) ||
            v.reply.toLowerCase().includes(term),
        )
      : cards;
    start = index >= items.length ? 0 : Math.max(0, index);
    show();
    list.replaceChildren(
      ...(items.length > size
        ? [
            div(
              "word-controls",
              btn("前几组", () => update(start - size), "btn sm", "back", {
                disabled: start === 0,
              }),
              span(
                "muted tiny",
                start +
                  1 +
                  "–" +
                  Math.min(start + size, items.length) +
                  " / " +
                  items.length,
              ),
              btn("后几组", () => update(start + size), "btn sm", "next", {
                disabled: start + size >= items.length,
              }),
            ),
          ]
        : []),
      ...(items.length
        ? [
            h(
              "div",
              {
                class: "word-pane",
                tabindex: 0,
                role: "region",
                "aria-label": "核对问答范围",
              },
              items.slice(start, start + size).map((item) => {
                const label =
                  "第 " +
                  item.prompt +
                  " 段提问 · 第 " +
                  item.first +
                  (item.first === item.last ? "" : "–" + item.last) +
                  " 段回复";
                const check = choice(label, selected.has(item.prompt), () => {
                  if (check.node.checked) selected.add(item.prompt);
                  else selected.delete(item.prompt);
                  show();
                });
                check.node.disabled = timed.node.checked;
                return h(
                  "section",
                  "word-block",
                  check.view,
                  h("p", "word-body", item.question),
                  h(
                    "details",
                    "details",
                    h("summary", {}, "展开答复原文"),
                    h("p", "word-body", item.reply),
                  ),
                );
              }),
            ),
          ]
        : [sub("没有相符的提问或答复。")]),
    );
  }
  reading.hidden = true;
  query.oninput = () => update(0);
  timed.node.addEventListener("change", () => update(start));
  update(0);
  return {
    view: controls,
    values: () => Array.from(selected).sort((a, b) => a - b),
  };
}

export function changeGroup(item, correct) {
  const enable = !!item.disabled;
  const action = enable ? "恢复配对" : "停用配对";
  modal(
    action,
    sub(
      enable
        ? "把这段提问重新关联到原来的回复范围。"
        : "保留全部原文，不再把后续段落作为这条问题的配对答复。",
    ),
    h("p", "word-body", item.question),
    sub("纪要和问答将按新版本重新计算。已确认任务保持不变。"),
    buttons(
      btn("取消", closeModal),
      primary(
        "确认" + action,
        () => correct("word_section", item.first.id, enable ? "on" : "off"),
        "check",
      ),
    ),
  );
}
