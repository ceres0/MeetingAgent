import {
  S,
  h,
  div,
  btn,
  sub,
  badge,
  hint,
  version,
  stamp,
  dialog,
  modal,
} from "./ui.js";
import { reviewDraft } from "./review-draft.js";
import { comparisonCards, distinctPassages } from "./review-pair.js";
import {
  pointers,
  sentenceDialog,
  snippet,
  sentenceInspector,
} from "./review-sentence.js";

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
    new Set(source).size === source.length &&
    source.every(
      (t) =>
        t && t.part === source[0].part && Array.from(t.text).length <= 1000,
    ) &&
    Array.from(text.trim()).length >= 2 &&
    Array.from(text).length <= 800
  );
}

export function partialNotice(result) {
  const p = result?.partial_validation;
  if (!p) return "";
  return (
    "仅保留 " +
    p.visible +
    " / " +
    p.original +
    " 条可单独定位原话的内容。未显示的条目中有 " +
    p.numeric +
    " 条未通过数值、单位或日期检查。请对照完整原话。"
  );
}
// A completely withdrawn response has no text that can be offered as a
// starting point. Use only the declared citations, never review_evidence
// (which may include context) or any text reflected on a warning.
function sourceDraft(result, doc) {
  const notes = result.withheld;
  if (
    !Array.isArray(notes) ||
    notes.length < 1 ||
    notes.length > 8 ||
    result.items.length ||
    result.intent === "different_meeting"
  )
    return null;
  const refs = new Set();
  for (const note of notes) {
    if (
      note?.section !== "items" ||
      note.issue === "revision" ||
      !Array.isArray(note.refs) ||
      !note.refs.length ||
      note.refs.length > 5
    )
      return null;
    for (const id of note.refs) {
      if (
        typeof id !== "string" ||
        !S.byId.has(id) ||
        (Array.isArray(note.review_evidence) &&
          note.review_evidence.some((x) => x.ref === id && x.cited === false))
      )
        return null;
      refs.add(id);
    }
  }
  return sourceWriter(doc, refs)?.box ?? null;
}

// The browser must never construct drafts from a rejected payload. Use
// only original rows, looked up by a bounded set of navigation IDs.
export function rejectedDraft(doc, ids) {
  if (
    S.doc !== doc ||
    !Array.isArray(ids) ||
    ids.length > 8 ||
    new Set(ids).size !== ids.length
  )
    return null;
  const writer = sourceWriter(doc, new Set(ids), true);
  if (!writer) return null;
  const close = () => {
    if (dialog.open && writer.box.isConnected) return;
    writer.clear();
    dialog.removeEventListener("close", close);
  };
  dialog.addEventListener("close", close);
  return writer.box;
}

// Do not prefill a new draft with text from an omitted statement. In
// particular, a pointer to an uncited neighbouring turn is not a citation.
// Use a separate workspace per omission so details from two rejected
// statements cannot be combined into one apparent source.
export function reviewOmission(result, note, number) {
  const doc = S.doc;
  const links = note?.refs;
  if (
    !doc ||
    !result?.model ||
    !result.claim_checks ||
    result.content_revision !== doc.content_revision ||
    result.insufficient ||
    !Array.isArray(result.items) ||
    !result.items.length ||
    !Array.isArray(result.withheld) ||
    result.withheld.length + result.items.length > 8 ||
    !Number.isInteger(number) ||
    number < 1 ||
    result.withheld[number - 1] !== note ||
    result.intent === "dialogue" ||
    result.intent === "clarify" ||
    result.intent === "different_meeting" ||
    note?.section !== "items" ||
    note.issue === "revision" ||
    !Array.isArray(links) ||
    !links.length ||
    links.length > 5 ||
    new Set(links).size !== links.length ||
    links.some(
      (id) =>
        typeof id !== "string" ||
        !S.byId.has(id) ||
        (Array.isArray(note.review_evidence) &&
          note.review_evidence.some((m) => m?.ref === id && m.cited === false)),
    )
  )
    return null;
  const count = result.partial_validation;
  if (
    count &&
    (count.visible !== result.items.length ||
      count.original !== result.items.length + result.withheld.length)
  )
    return null;
  const position = note.original_position;
  const label =
    count &&
    Number.isSafeInteger(position) &&
    position > 0 &&
    position <= count.original
      ? "补查原回答第 " + position + " 条"
      : "补查第 " + number + " 处撤下内容";
  const title = label + " · " + links.length + " 段原话";
  const writer = sourceWriter(doc, new Set(links), false, {
    title,
    warning:
      "原回答已有内容撤下。本次只摘录未显示条目的原话，请核对实际主体、前提、时间和数值。补查不会改动原回答。",
  });
  if (!writer) return null;
  writer.box.classList.add("omitted-sources");
  return writer.box;
}

function sourceWriter(doc, refs, rejected = false, omission = null) {
  const sources = doc.turns.filter((t) => refs.has(t.id));
  if (
    !sources.length ||
    sources.length !== refs.size ||
    sources.length > 8 ||
    sources.some(
      (t) => Array.from(t.text).length > 1000 || t !== S.byId.get(t.id),
    )
  )
    return null;
  const rows = sources.map((t, i) => ({
    number: i + 1,
    text: "",
    source: [t],
    refs: [t.id],
  }));
  const revision = doc.content_revision;
  const snapshot = version(doc);
  const current = () =>
    (!rejected || dialog.open) &&
    S.doc === doc &&
    doc.content_revision === revision &&
    doc.revision === snapshot.base_revision &&
    doc.source_revision === snapshot.source_revision &&
    sources.every((t) => t === S.byId.get(t.id));
  const check = () => {
    if (!current())
      throw Object.assign(Error("会议已变化，请重新查看原话。"), {
        name: "Outdated",
      });
  };
  const writer = reviewDraft(
    rows,
    rows.map(() => ({ state: "empty", reason: "先选原话，再核对。" })),
    {
      quotationsOnly: true,
      quotationTitle: omission?.title,
      rejected,
      partial: omission
        ? omission.warning
        : rejected
          ? "模型回答未采用。以下为自行选择的原话，仅供核实，不代表已回答问题。"
          : "原回答已全部撤下。本次仅摘录勾选的原话，请结合上下文核实。",
      inspect: sentenceInspector(doc, revision, snapshot, check),
      valid: () => current() && writer.box.isConnected,
      stale: () => {
        writer.clear();
        const warning = hint("来源已变化，请刷新后重新查看。", "alert");
        if (rejected && dialog.open && writer.box.isConnected)
          modal("原话需要更新", warning);
        else writer.box.replaceWith(warning);
      },
    },
  );
  return writer;
}

export function reviewAnswer(result) {
  const doc = S.doc;
  if (
    !result?.model ||
    !result.claim_checks ||
    result.content_revision !== doc.content_revision ||
    !Array.isArray(result.items) ||
    result.items.length > 8 ||
    doc.turns.length < 2 ||
    result.intent === "dialogue" ||
    result.intent === "clarify"
  )
    return null;
  if (result.insufficient === true) return sourceDraft(result, doc);
  if (!result.items.length || result.insufficient) return null;
  if (
    result.items.some(
      (v) => typeof v?.text !== "string" || !Array.isArray(v.refs),
    )
  )
    return null;
  const scope =
    partialNotice(result) ||
    (result.withheld?.length ? "原回答有内容被撤下，摘录未覆盖全部事项。" : "");
  const items = result.items.map((item, i) => ({
    ...item,
    caution: result.claim_advice?.find(
      (n) => n.section === "items" && n.position === i + 1,
    )?.reason,
  }));
  return reviewRows(items, false, scope);
}

export function practiceReview() {
  const doc = S.doc;
  // This is a labelled exercise, never a completed job or model output.
  if (!S.tour || !doc || doc.meeting_id !== S.tour.latest) return null;
  const release = doc.turns.find(
    (t) =>
      t.text.includes("终端版本已经更新") &&
      t.text.includes("取件页保留了人工呼叫"),
  );
  const rush = doc.turns.find((t) =>
    t.text.includes("晚高峰仍会有人误扫付款码"),
  );
  const handoff = doc.turns.find(
    (t) =>
      t.text === "我负责补充双机重试记录，下周一交付。" && t.speaker === "程帆",
  );
  if (!release || !rush || !handoff) return null;
  return reviewRows(
    [
      { text: "终端版本已经更新，取件页保留了人工呼叫。", refs: [release.id] },
      { text: "罗宁负责补充双机重试记录，下周一交付。", refs: [handoff.id] },
      {
        text: "终端版本已经更新，旨在减少晚高峰误扫付款码的风险。",
        refs: [release.id, rush.id],
      },
    ],
    true,
  );
}

function reviewRows(items, practice = false, partial = "") {
  const doc = S.doc;
  const revision = doc.content_revision;
  const rows = items.map(({ text, refs, caution }, i) => {
    const source = refs.map((id) => S.byId.get(id));
    return {
      number: i + 1,
      text,
      caution,
      refs: [...refs],
      source,
      eligible: ready(source, text),
    };
  });
  const total = rows.length;
  if (!rows.some((r) => r.eligible)) return null;
  const prepared =
    practice &&
    div(
      "stack-tight",
      rows.map((r) =>
        div(
          "small-card",
          h("p", "flow-text", "第 " + r.number + " 条 · " + r.text),
          h(
            "details",
            "details",
            h("summary", {}, "查看 " + r.refs.length + " 段引文"),
            r.source.map((t) =>
              div(
                "sentence-proof",
                h("strong", {}, (t.speaker || "未标注") + " · " + stamp(t)),
                h("p", "flow-text", t.text),
              ),
            ),
          ),
        ),
      ),
    );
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
  let running, writer;
  const cancel = () => {
    running?.abort();
    running = null;
    writer?.clear();
    writer = null;
    receipts.replaceChildren();
    if (prepared) {
      prepared.hidden = false;
      for (const v of prepared.querySelectorAll("details")) v.open = false;
    }
    status.textContent = "";
    clear.hidden = true;
    start.disabled = false;
  };
  function card(r, inspection) {
    const visited = inspection.state !== "skipped";
    const locations = pointers(inspection.review_evidence);
    const later = inspection.later_ref && S.byId.get(inspection.later_ref);
    // Use the same source view for a real answer and the practice
    // example. Context must never enter the review request or its excerpt.
    const related = new Set([...r.refs, ...locations.map((p) => p.turn.id)]);
    const pair =
      visited &&
      !later &&
      (related.size >= 2 || distinctPassages(locations).length > 1) &&
      related.size <= 5 &&
      locations.every(
        ({ outside, turn }) =>
          outside === !r.refs.includes(turn.id) &&
          turn.part === r.source[0].part &&
          Array.from(turn.text).length <= 1000,
      ) &&
      doc.turns.filter((t) => related.has(t.id));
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
      Array.from(r.text).length > 25 && h("p", "flow-text", r.text),
      sub(inspection.detail || inspection.reason),
      pair
        ? comparisonCards(pair, r.refs, locations)
        : locations.map(({ turn, loc, title, outside }) =>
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
        !pair &&
        !locations.length &&
        r.source.map((t) =>
          div(
            "sentence-proof",
            h("strong", {}, (t.speaker || "未标注") + " · " + stamp(t)),
            h("p", "flow-text", t.text),
          ),
        ),
      later &&
        later.part === r.source[0].part &&
        div(
          "sentence-proof",
          h("strong", {}, "后续更正 · " + stamp(later)),
          h("p", "flow-text", later.text),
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
        controller === running &&
        panel.isConnected &&
        panel.open &&
        (!practice || dialog.open);
      clear.hidden = false;
      clear.textContent = "停止并清空";
      start.disabled = true;
      const snapshot = version(doc);
      const check = () => {
        if (!current() || snapshot.base_revision !== doc.revision)
          throw Object.assign(Error("会议已变化，请刷新后重新核对。"), {
            name: "Outdated",
          });
      };
      const inspect = sentenceInspector(doc, revision, snapshot, check);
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
            info = await inspect(row, row.text, controller.signal);
            if (!valid()) return;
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
        if (prepared) prepared.hidden = true;
        writer = reviewDraft(rows, done, {
          practice,
          partial,
          inspect,
          valid: () =>
            current() &&
            snapshot.base_revision === doc.revision &&
            panel.isConnected &&
            panel.open &&
            (!practice || dialog.open),
          stale: () => {
            cancel();
            status.textContent = "已清空核对稿，请刷新后重新核对当前版发言。";
          },
        });
        receipts.replaceChildren(
          ...done.map((item, i) => card(rows[i], item)),
          writer.box,
        );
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
    { class: "details answer-checks", open: practice },
    h(
      "summary",
      {},
      total === 1 && !partial
        ? "严格复核并整理摘录"
        : "逐条严格复核 · " + total + " 条",
    ),
    sub(
      practice
        ? "以下是三条合成练习稿。可以先看引文再判断。点击开始才会提交给当前工作台，不调用模型。"
        : "仅核对当前展示的各条回答和各自引用。点击开始后逐条提交给当前工作台，不调用模型，不改写原回答。收起即清空。",
    ),
    div("row wrap", start, clear),
    status,
    prepared,
    receipts,
  );
  panel.addEventListener("toggle", () => {
    if (!panel.open) cancel();
  });
  if (practice) {
    const close = () => {
      if (dialog.open && panel.isConnected) return;
      cancel();
      dialog.removeEventListener("close", close);
    };
    dialog.addEventListener("close", close);
  }
  return panel;
}
