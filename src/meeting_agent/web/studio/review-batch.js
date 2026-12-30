import { h, div, btn, sub } from "./ui.js";

// A convenience for source-only drafts. Never read the rejected response,
// infer a person's identity, approve a selection or run a model.
export function quoteBatch(drafts, active, stale) {
  let current = null;
  const tell = h("p", { role: "status", class: "tiny", "aria-live": "polite" });
  const summary = h("span", "tiny");
  const quote = btn("补入整段原话", prepare, "btn sm");
  const start = btn("依次严格核对", run, "btn sm primary", "search");
  const cancel = btn("停止核对", () => stop(), "btn sm", null, {
    hidden: true,
  });
  const groups = new Map();
  for (const d of drafts) {
    const t = d.original.source[0];
    // Unlabelled turns have no shared identity, even when adjacent.
    const key = t.speaker || t;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(d);
  }
  const jump = (d) => {
    const t = d.original.source[0];
    const name = t.speaker || "未标注";
    const number = "第 " + t.id.slice(1) + " 段";
    const button = btn(
      number,
      () => {
        if (!active()) {
          stale();
          return;
        }
        d.open();
      },
      "plain sm quote-link",
      null,
      { "aria-label": name + " · 到" + number + "核对" },
    );
    d.location = button;
    return button;
  };
  const index = h(
    "details",
    "details quote-roster",
    h("summary", {}, "按署名找原话"),
    sub("同名只按显示文字排在一起，请对照原会议确认身份。"),
    [...groups.values()].map((group) =>
      div(
        "quote-speaker",
        h("strong", {}, group[0].original.source[0].speaker || "未标注"),
        div("row wrap", group.map(jump)),
      ),
    ),
  );
  const panel = div(
    "quote-batch",
    div("review-excerpt-controls", h("strong", {}, "逐段核对原话"), summary),
    sub(
      "只填补空白，不替换节选。整段超过 800 字时请先按句选取。核对只在当前工作台运行，需自行勾选。",
    ),
    div("row wrap", quote, start, cancel),
    tell,
    index,
  );
  function refresh() {
    const completed = drafts.filter((d) => d.reviewed).length;
    const waiting = drafts.filter((d) => d.ready()).length;
    const attention = drafts.filter(
      (d) => d.reviewed && d.verified === null,
    ).length;
    summary.textContent =
      "已核对 " +
      completed +
      " / " +
      drafts.length +
      (attention ? " · " + attention + " 段需回看" : "");
    const busy = !!current || drafts.some((d) => d.controller);
    quote.disabled = busy || !drafts.some((d) => d.fillable());
    start.disabled = busy || !waiting;
    start.hidden = !!current;
    cancel.hidden = !current;
    for (const d of drafts) {
      const status = d.pick.node.checked
        ? "已勾选"
        : d.reviewed
          ? d.verified === null
            ? "需回看"
            : "可勾选"
          : d.ready()
            ? "待核对"
            : "未选";
      d.location.title = status;
      d.location.dataset.state = status;
      d.location.setAttribute("aria-description", status);
    }
  }
  function prepare() {
    if (!active()) {
      stale();
      return;
    }
    let filled = 0;
    for (const d of drafts) {
      if (d.fillable()) {
        d.fill();
        filled++;
      }
    }
    tell.textContent = "已补入 " + filled + " 段。核对前请确认内容与范围。";
    refresh();
    if (!start.disabled) start.focus();
  }
  function stop(message = "已停止。已完成的结果保留，可继续核对剩余原话。") {
    if (!current) return;
    const { item } = current;
    current = null;
    item?.cancel();
    tell.textContent = message;
    refresh();
  }
  async function run() {
    if (!active()) {
      stale();
      return;
    }
    if (current) return;
    const entries = drafts
      .filter((d) => d.ready())
      .map((d) => [d, d.version, d.text.value]);
    if (!entries.length) return;
    const token = { item: null };
    current = token;
    refresh();
    cancel.focus();
    let completed = 0;
    try {
      for (const [d, version, text] of entries) {
        if (current !== token) return;
        if (!active()) {
          stale();
          return;
        }
        if (!d.ready() || d.version !== version || d.text.value !== text) {
          stop("选取有变化，已停止。");
          return;
        }
        token.item = d;
        tell.textContent =
          "正在核对第 " +
          d.original.source[0].id.slice(1) +
          " 段 · " +
          (completed + 1) +
          " / " +
          entries.length;
        const ok = await d.verify(true);
        if (current !== token) return;
        token.item = null;
        if (!ok) {
          stop("核对中断，请查看对应段落。已完成的结果保留。");
          return;
        }
        completed++;
      }
      tell.textContent =
        "本次核对 " + completed + " 段。请逐段查看，未自动勾选。";
    } finally {
      if (token === current) {
        current = null;
        refresh();
        if (active())
          index.querySelector("summary").focus({ preventScroll: true });
      }
    }
  }
  refresh();
  return {
    panel,
    refresh,
    stop,
    changed: () => {
      if (current) stop("选取有变化，已停止。");
      else tell.textContent = "";
    },
  };
}
