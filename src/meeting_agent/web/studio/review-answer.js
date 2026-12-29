import {
  S,
  h,
  div,
  btn,
  sub,
  badge,
  hint,
  api,
  path,
  version,
  stamp,
} from "./ui.js";
import { pointers, sentenceDialog, snippet } from "./review-sentence.js";

// Keep the earlier answer immutable. Work one item at a time so a closed
// review does not queue the remaining items or any hidden model outputs.
const names = {
  check: "建议回看",
  notice: "有疑点",
  uncertain: "未能对齐",
  unconfirmed: "未见明确冲突",
  skipped: "需要手动核对",
};
function ready(source, text) {
  return (
    source.length > 0 &&
    source.length <= 5 &&
    source.every(
      (t) =>
        t && t.part === source[0].part && Array.from(t.text).length <= 1000,
    ) &&
    Array.from(text.trim()).length >= 2 &&
    Array.from(text).length <= 800
  );
}

export function reviewAnswer(result) {
  const doc = S.doc;
  if (
    !result?.model ||
    !result.claim_checks ||
    result.insufficient ||
    result.content_revision !== doc.content_revision ||
    !Array.isArray(result.items) ||
    result.items.length < 2 ||
    result.items.length > 8 ||
    doc.turns.length < 2 ||
    result.intent === "dialogue" ||
    result.intent === "clarify"
  )
    return null;
  if (
    result.items.some(
      (v) => typeof v?.text !== "string" || !Array.isArray(v.refs),
    )
  )
    return null;
  const revision = doc.content_revision;
  const rows = result.items.map(({ text, refs }, i) => {
    const source = refs.map((id) => S.byId.get(id));
    return {
      number: i + 1,
      text,
      refs: [...refs],
      source,
      eligible: ready(source, text),
    };
  });
  const total = rows.length;
  if (!rows.some((r) => r.eligible)) return null;
  const receipts = div("stack-tight");
  const status = h("div", {
    class: "tiny muted",
    "aria-live": "polite",
    role: "status",
  });
  const current = () =>
    S.doc === doc &&
    revision === doc.content_revision &&
    rows.every((r) => r.source.every((t) => t && S.byId.get(t.id) === t));
  let running;
  const cancel = () => {
    running?.abort();
    running = null;
    receipts.replaceChildren();
    status.textContent = "";
    clear.hidden = true;
    start.disabled = false;
  };
  function card(r, inspection) {
    const visited = inspection.state !== "skipped";
    const node = h(
      "details",
      { class: "details checked-item", open: inspection.state === "check" },
      h(
        "summary",
        {},
        badge(
          names[inspection.state],
          inspection.state === "unconfirmed" ? "sea" : "gold",
        ),
        " 第 " +
          r.number +
          " 条 · " +
          Array.from(r.text).slice(0, 25).join("") +
          (Array.from(r.text).length > 25 ? "…" : ""),
      ),
      h("p", "flow-text", r.text),
      sub(inspection.detail || inspection.reason),
      pointers(inspection.review_evidence).map(
        ({ turn, loc, title, outside }) =>
          div(
            "sentence-proof",
            div(
              "row wrap",
              h("strong", {}, title),
              sub((turn.speaker || "未标注") + " · " + stamp(turn)),
              outside && badge("未引用", "gold"),
            ),
            snippet(turn, loc),
          ),
      ),
      visited &&
        btn(
          "单独核对第 " + r.number + " 条",
          () => {
            if (current() && panel.isConnected && panel.open)
              sentenceDialog(r.source[0], r.refs, r.text, true);
          },
          "plain link sm",
          "search",
        ),
    );
    return node;
  }
  const start = btn(
    "开始逐条核对",
    async () => {
      if (running || !panel.open || !panel.isConnected) return;
      if (!current()) {
        cancel();
        status.textContent = "原话已变化，请重新提问。";
        return;
      }
      const controller = new AbortController();
      running = controller;
      const valid = () =>
        controller === running && panel.isConnected && panel.open;
      clear.hidden = false;
      clear.textContent = "停止并清空";
      start.disabled = true;
      const snapshot = version(doc);
      const check = () => {
        if (!current() || snapshot.base_revision !== doc.revision)
          throw Error("会议已变化，请刷新后重新核对。");
      };
      const done = [];
      receipts.replaceChildren();
      try {
        for (const row of rows) {
          if (!valid()) return;
          check();
          status.textContent = "正在核对 " + row.number + " / " + total;
          let info = {
            state: "skipped",
            reason: "文字或引用超出单句核对的范围，请展开这条回答的原文核对。",
          };
          if (row.eligible) {
            info = await api(
              path("/review-sentence", doc),
              {
                ...snapshot,
                text: row.text,
                refs: row.refs,
                strict_evidence: true,
              },
              "POST",
              controller.signal,
            );
            if (!valid()) return;
            check();
            if (
              !info.read_only ||
              info.requests !== 0 ||
              info.strict_evidence !== true ||
              info.content_revision !== revision ||
              !Object.hasOwn(names, info.state) ||
              info.state === "skipped" ||
              !Array.isArray(info.refs) ||
              info.refs.length !== row.refs.length ||
              !row.refs.every((ref) => info.refs.includes(ref))
            ) {
              throw Error("核对结果与当前回答不一致，已清除。");
            }
          }
          done.push(info);
        }
        if (!valid()) return;
        const manual = done.filter((d) => d.state === "skipped").length;
        const attention = done.filter(
          (d) => d.state !== "unconfirmed" && d.state !== "skipped",
        ).length;
        status.textContent =
          "已核对 " +
          (total - manual) +
          " / " +
          total +
          " 条，建议回看 " +
          attention +
          " 条" +
          (manual ? "，另有 " + manual + " 条需手动核对" : "") +
          "。未见冲突也不代表事实已确认。";
        receipts.replaceChildren(...done.map((item, i) => card(rows[i], item)));
      } catch (err) {
        if (valid()) {
          receipts.replaceChildren(hint(err.message, "alert"));
          status.textContent = "未完成核对，已清除本轮结果。";
          start.disabled = false;
        }
      } finally {
        if (controller === running) {
          running = null;
          clear.textContent = "清空复核结果";
        }
      }
    },
    "btn sm",
    "search",
  );
  const clear = btn("停止并清空", cancel, "plain link sm");
  clear.hidden = true;
  const panel = h(
    "details",
    "details answer-checks",
    h("summary", {}, "逐条严格复核 · " + total + " 条"),
    sub(
      "仅核对当前展示的各条回答和各自引用。点击开始后逐条提交给当前工作台，不调用模型，不改写原回答。收起即清空。",
    ),
    div("row wrap", start, clear),
    status,
    receipts,
  );
  panel.addEventListener("toggle", () => {
    if (!panel.open) cancel();
  });
  return panel;
}
