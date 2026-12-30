import { h, div, btn, sub } from "./ui.js";

// Do not let a comma, a decimal point or punctuation inside a quotation
// create two unrelated excerpts. Positions use code points, as the API does.
const openers = new Map([
  ["“", "”"],
  ["‘", "’"],
  ["「", "」"],
  ["『", "』"],
  ["《", "》"],
  ["（", "）"],
  ["(", ")"],
  ["【", "】"],
  ["[", "]"],
]);

export function sentenceRanges(text) {
  const chars = Array.from(text);
  const spans = [],
    stack = [];
  let start = 0;
  function add(end) {
    let a = start,
      b = end;
    while (a < b && !chars[a].trim()) a++;
    while (b > a && !chars[b - 1].trim()) b--;
    if (a < b) spans.push({ start: a, end: b });
    start = end;
  }
  for (let i = 0; i < chars.length; i++) {
    const c = chars[i],
      next = chars[i + 1] || "";
    if (stack.length && c === stack.at(-1)) stack.pop();
    else if (openers.has(c)) stack.push(openers.get(c));
    else if (c === '"') stack.push(c);
    if (stack.length) continue;
    if (c === "\n" || c === "\r") add(i + 1);
    else if (/[。！？!?]/u.test(c) && !/[。！？!?]/u.test(next)) add(i + 1);
    else if (
      /[”’」』"]/u.test(c) &&
      /[。！？!?]/u.test(chars[i - 1]) &&
      (!next || /\s/u.test(next))
    )
      add(i + 1);
  }
  add(chars.length);
  return spans;
}

export function excerptSource(turn, number, use) {
  const chars = Array.from(turn.text),
    spans = sentenceRanges(turn.text);
  const length = Array.from(turn.text.trim()).length;
  const pair = "第 " + number + " 条 · 第 " + turn.id.slice(1) + " 段";
  const whole = h("p", "flow-text", turn.text);
  const all =
    length >= 2 && length <= 800
      ? btn("摘用本段原话", () => use(turn), "btn sm", "copy", {
          "aria-label":
            "第 " + number + " 条摘用第 " + turn.id.slice(1) + " 段原话",
        })
      : sub(
          spans.length > 1
            ? "整段超过 800 字，可按句选取。"
            : "单句核对需要 2 至 800 字，请手动整理。",
        );
  if (spans.length < 2) return [whole, all];

  let anchor = null,
    selected = null;
  const counter = h("span", {
    role: "status",
    class: "tiny",
    "aria-live": "polite",
  });
  const list = h("div", {
    class: "quote-lines",
    role: "group",
    "aria-label": pair + "的连续原句",
  });
  const apply = btn(
    "摘用所选原句",
    () => {
      if (!selected) return;
      const range = selected;
      close();
      use(turn, range);
    },
    "btn sm primary",
    null,
    { "aria-label": pair + " · 摘用所选原句" },
  );
  const reset = btn("清除选择", () => choose(null), "plain link sm", null, {
    "aria-label": pair + " · 清除选择",
  });
  const scope = div(
    "quote-choice",
    sub(
      "点一句选取，再点另一句，保留两句之间的全部原文。请留意前后句里的条件和更正。",
    ),
    list,
    div("quote-count", counter, reset),
    apply,
  );
  scope.hidden = true;
  const toggle = btn(
    "按句选取 · " + spans.length + " 句",
    () => {
      if (!scope.hidden) {
        close();
        return;
      }
      if (!list.childElementCount) build();
      whole.hidden = all.hidden = true;
      scope.hidden = false;
      toggle.setAttribute("aria-expanded", "true");
      toggle.textContent = "返回整段";
      toggle.setAttribute("aria-label", pair + " · 返回整段");
      choose(null);
      list.scrollTop = 0;
    },
    "plain link sm quote-toggle",
    null,
    { "aria-expanded": "false", "aria-label": pair + " · 按句选取" },
  );
  function close() {
    selected = null;
    anchor = null;
    scope.hidden = true;
    whole.hidden = all.hidden = false;
    toggle.setAttribute("aria-expanded", "false");
    toggle.textContent = "按句选取 · " + spans.length + " 句";
    toggle.setAttribute("aria-label", pair + " · 按句选取");
  }
  function build() {
    for (const [i, span] of spans.entries()) {
      const raw = chars.slice(span.start, span.end).join("");
      const item = btn("", () => choose(i), "quote-line", null, {
        "aria-pressed": "false",
      });
      item.append(
        h("span", "quote-index", String(i + 1)),
        h("span", "flow-text", raw),
      );
      list.append(item);
    }
  }
  function choose(i) {
    let from = i,
      to = i;
    if (i === null || anchor === i) {
      anchor = null;
      selected = null;
    } else {
      if (anchor === null) anchor = i;
      else {
        from = Math.min(anchor, i);
        to = Math.max(anchor, i);
        anchor = null;
      }
      const start = spans[from].start,
        end = spans[to].end;
      const label =
        "第 " + (from + 1) + (from === to ? "" : " 至 " + (to + 1)) + " 句";
      const raw = chars.slice(start, end).join("");
      selected = { start, end, label, text: raw.replace(/\r\n?/gu, "\n") };
    }
    for (const [k, item] of Array.from(list.children).entries())
      item.setAttribute(
        "aria-pressed",
        String(Boolean(selected && k >= from && k <= to)),
      );
    const n = selected ? Array.from(selected.text).length : 0;
    apply.disabled = n < 2 || n > 800;
    reset.disabled = !selected;
    counter.textContent = selected
      ? selected.label +
        " · " +
        n +
        " 字" +
        (n > 800 ? "，请缩短至 800 字内" : n < 2 ? "，请选择至少 2 字" : "")
      : "尚未选择原句";
  }
  return [whole, div("quote-actions", all, toggle), scope];
}
