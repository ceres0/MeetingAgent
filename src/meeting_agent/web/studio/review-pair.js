import {
  S,
  h,
  div,
  span,
  sub,
  btn,
  badge,
  buttons,
  closeModal,
  dialog,
  modal,
  stamp,
  toast,
} from "./ui.js";
import { pointers, sentenceDialog } from "./review-sentence.js";

// Never render any wording attached to a rejection. Build the optional
// editable copy from a live, retained item with exactly matching references.
function retainedItem(result, note) {
  if (
    !result.claim_advice?.includes(note) ||
    !Number.isInteger(note.position) ||
    note.position < 1
  )
    return null;
  const row = result.items?.[note.position - 1];
  if (
    !row ||
    !Array.isArray(row.refs) ||
    row.refs.length !== note.refs.length ||
    !note.refs.every((k) => row.refs.includes(k)) ||
    typeof row.text !== "string" ||
    Array.from(row.text).length > 800
  )
    return null;
  return row;
}

export function distinctPassages(marks) {
  // An overlapping pair can describe one finding. Only offer independent
  // jumps for disjoint source ranges on the same utterance.
  const ordered = [...marks].sort(
    (a, b) => a.loc.start - b.loc.start || a.loc.end - b.loc.end,
  );
  return ordered.length > 1 &&
    ordered.every(
      (m, i) =>
        m.turn === ordered[0].turn &&
        m.loc.cited &&
        (!i || m.loc.start >= ordered[i - 1].loc.end),
    )
    ? ordered
    : [];
}

function passage(turn, matches) {
  // The server uses Unicode code points. Display all highlighted ranges
  // even when two different cues overlap or arrive out of document order.
  const text = Array.from(turn.text);
  const view = [];
  const spots = distinctPassages(matches);
  let next = 0;
  for (const p of [...matches].sort((a, b) => a.loc.start - b.loc.start)) {
    const { start, end } = p.loc;
    if (end <= next) continue;
    if (start > next) view.push(text.slice(next, start).join(""));
    const index = spots.indexOf(p);
    view.push(
      h(
        "mark",
        index < 0
          ? {}
          : {
              "data-spot": index + 1,
              title: "第 " + (index + 1) + " 处 · " + p.title,
            },
        text.slice(Math.max(start, next), end).join(""),
      ),
    );
    next = end;
  }
  view.push(text.slice(next).join(""));
  return h("p", "flow-text", view);
}

// Adjacent cards in an answer need not be adjacent in the meeting.
// Keep the intervening text entirely outside the citation and draft models.
function interleaved(original, cards, { doc, current, stale }) {
  const positions = original.map((t) => doc.turns.indexOf(t));
  const groups = positions.map((end, i) =>
    i ? doc.turns.slice(positions[i - 1] + 1, end) : [],
  );
  const count = groups.reduce((n, rows) => n + rows.length, 0);
  const grid = div("contrast-turns", cards);
  const valid = (t) =>
    t &&
    S.byId.get(t.id) === t &&
    t.part === original[0].part &&
    typeof t.text === "string";
  if (!count || groups.some((rows) => rows.some((t) => !valid(t)))) return grid;

  const label = "查看中间 " + count + " 段发言";
  const explanation = "核对前提或改口。中间发言不会变成引用。";
  const status = h(
    "span",
    { class: "muted", "aria-live": "polite" },
    explanation,
  );
  let cleanupRegistered = false;
  let expanded = false;
  function fresh() {
    if (!grid.isConnected || !dialog.open) return false;
    if (
      current() &&
      positions.every(
        (n, i) =>
          doc.turns[n] === original[i] &&
          groups[i].every(
            (t, k) => valid(t) && doc.turns[n - groups[i].length + k] === t,
          ),
      )
    )
      return true;
    grid.replaceChildren();
    stale();
    return false;
  }
  function gap(rows, index) {
    const title =
      "第 " +
      original[index - 1].id.slice(1) +
      " 段和第 " +
      original[index].id.slice(1) +
      " 段之间";
    const where = h("span", { class: "tiny muted", "aria-live": "polite" });
    const stream = div("between-lines");
    const size = 3;
    let cursor = 0;
    const step = (n) => {
      if (!fresh()) return;
      cursor = Math.max(
        0,
        Math.min(cursor + n, Math.floor((rows.length - 1) / size) * size),
      );
      render();
      stream.querySelector("strong").focus();
    };
    const earlier = btn("上一组", () => step(-size), "btn sm", null, {
      "aria-label": title + "上一组",
    });
    const later = btn("下一组", () => step(size), "btn sm", null, {
      "aria-label": title + "下一组",
    });
    function render() {
      const end = Math.min(cursor + size, rows.length);
      earlier.disabled = cursor === 0;
      later.disabled = end === rows.length;
      where.textContent =
        rows.length > size
          ? cursor + 1 + "–" + end + " / " + rows.length
          : title;
      stream.replaceChildren(
        ...rows
          .slice(cursor, end)
          .map((t) =>
            div(
              "between-line",
              div(
                "row wrap",
                h("strong", { tabindex: -1 }, t.speaker || "未标注"),
                span("tiny muted", stamp(t)),
              ),
              h("p", "flow-text", t.text),
            ),
          ),
      );
    }
    render();
    return h(
      "section",
      { class: "between", "aria-label": title + "的未引用发言" },
      div("row wrap", badge("未引用 · 仅供回看", "gold"), where),
      stream,
      rows.length > size && div("row wrap", earlier, later),
    );
  }

  const toggle = btn(
    label,
    (b) => {
      if (!fresh()) return;
      expanded = !expanded;
      b.setAttribute("aria-expanded", String(expanded));
      b.textContent = expanded ? "收起中间发言" : label;
      status.textContent = expanded
        ? "另有 " + count + " 段未引用发言，仅供回看。"
        : explanation;
      if (expanded && !cleanupRegistered) {
        cleanupRegistered = true;
        dialog.addEventListener("close", () => grid.replaceChildren(), {
          once: true,
        });
      }
      grid.replaceChildren(
        ...cards.flatMap((card, i) =>
          expanded && groups[i].length ? [gap(groups[i], i), card] : [card],
        ),
      );
    },
    "btn sm",
    null,
    { "aria-expanded": "false" },
  );
  return div("contrast-sequence", div("between-switch", toggle, status), grid);
}

export function comparisonCards(original, ids, marks, action, context) {
  const cards = original.map((t) => {
    const matches = marks
      .filter((point) => point.turn === t)
      .sort((a, b) => a.loc.start - b.loc.start || a.loc.end - b.loc.end);
    const cited = ids.includes(t.id);
    return div(
      "sentence-proof contrast-card" + (cited ? "" : " background-turn"),
      div(
        "row wrap",
        badge(cited ? "原引用" : "未引用 · 背景", cited ? "sea" : "gold"),
        h("strong", {}, t.speaker || "未标注"),
        span("muted tiny", stamp(t)),
      ),
      matches.length
        ? span(
            "tiny muted",
            [
              ...new Set(
                matches.map(
                  (p) =>
                    ({ cause: "待核对的原因", effect: "待核对的结果" })[
                      p.loc.kind
                    ] || p.title,
                ),
              ),
            ].join(" · "),
          )
        : null,
      passage(t, matches),
      action?.(t, matches),
    );
  });

  return context && original.length > 1
    ? interleaved(original, cards, context)
    : div("contrast-turns", cards);
}

// With only one cited turn, a short confirmation can lose its question.
// An adjacent turn is a reading aid only. Never append it to note.refs,
// the inspector's initial selections, or any rendered answer.
function neighboringTurn(doc, reference) {
  const i = doc.turns.indexOf(reference);
  if (i < 0 || !reference.speaker?.trim()) return null;
  const question = (t) => /[?？][」』）”"']?\s*$/u.test(t.text);
  const first = question(reference);
  const other = doc.turns[i + (first ? 1 : -1)];
  if (
    !other?.speaker?.trim() ||
    !other.text?.trim() ||
    other.part !== reference.part ||
    other.speaker.trim() === reference.speaker.trim() ||
    S.byId.get(other.id) !== other ||
    question(other) === first
  )
    return null;
  return {
    turn: other,
    label: first ? "回看紧接的发言" : "回看前一问",
    explanation: first
      ? "请确认下一段是在回答这个问题，还是转到了别的话题。"
      : "请对照上一问，分清答复是肯定、否定，还是暂未表态。",
  };
}

export function compareTurns(result, note, locate) {
  const doc = S.doc;
  const ids = note.refs;
  const marks = pointers(note.review_evidence);
  if (
    Array.isArray(ids) &&
    ids.length === 1 &&
    Array.isArray(note.source_span) &&
    note.source_span.length === 2 &&
    !marks.some((p) => p.turn.id === ids[0])
  ) {
    const [start, end] = note.source_span;
    marks.push(
      ...pointers([{ ref: ids[0], start, end, cited: true, kind: "anchor" }]),
    );
  }
  if (
    !doc ||
    note.section !== "items" ||
    !result.model ||
    note.issue === "revision" ||
    result.content_revision !== doc.content_revision ||
    !Array.isArray(ids) ||
    !ids.length ||
    ids.length > 5 ||
    new Set(ids).size !== ids.length ||
    (!marks.length && note.review_evidence?.length) ||
    !ids.every((id) => S.byId.has(id)) ||
    !marks.every((p) => p.loc.cited === ids.includes(p.turn.id))
  )
    return null;
  const related = new Set([...ids, ...marks.map((p) => p.turn.id)]);
  const local = related.size === 1 ? distinctPassages(marks) : [];
  let neighbor = null;
  if (related.size === 1 && !local.length) {
    if (
      marks.length > 1 ||
      (note.review_evidence &&
        (!Array.isArray(note.review_evidence) ||
          note.review_evidence.length !== marks.length)) ||
      (note.source_span && !marks.length) ||
      ![
        "question",
        "actor",
        "polarity",
        "modality",
        "commitment",
        "exchange_position",
        "exchange_speaker",
        "exchange_credit",
        "exchange_join",
      ].includes(note.issue)
    )
      return null;
    neighbor = neighboringTurn(doc, S.byId.get(ids[0]));
    if (!neighbor) return null;
    related.add(neighbor.turn.id);
  }
  if (related.size > 9) return null;
  const original = doc.turns.filter((t) => related.has(t.id));
  if (
    original.length !== related.size ||
    original.some(
      (t) => t.part !== original[0].part || Array.from(t.text).length > 1000,
    )
  )
    return null;
  const snapshot = doc.content_revision;
  const rev = doc.revision;
  const current = () =>
    S.doc === doc &&
    doc.content_revision === snapshot &&
    doc.revision === rev &&
    original.every((t) => S.byId.get(t.id) === t) &&
    (!neighbor ||
      neighboringTurn(doc, S.byId.get(ids[0]))?.turn === neighbor.turn);
  const stale = () => {
    if (dialog.open) closeModal();
    toast("会议已变化，请刷新后再对照。");
  };
  return btn(
    local.length
      ? "同段核对 " + local.length + " 处"
      : neighbor?.label || "同屏对照 " + original.length + " 段发言",
    () => {
      if (!current()) {
        stale();
        return;
      }
      const item = retainedItem(result, note);
      const outside = original.length - ids.length;
      const summary = div(
        "contrast-head",
        div(
          "row wrap",
          badge(item ? "保留并提醒" : "已撤下", "gold"),
          h(
            "strong",
            {},
            item ? "第 " + note.position + " 条回答" : "只查看原话",
          ),
        ),
        item && h("p", "flow-text", item.text),
        sub(note.route?.detail || note.reason || "请对照发言。"),
      );
      modal(
        neighbor
          ? "核对问题与相邻发言"
          : local.length
            ? "核对同一段里的不同说法"
            : "按发言顺序对照",
        summary,
        sub(
          neighbor
            ? neighbor.explanation + "核对时只带入原引用。"
            : local.length
              ? "按照原文顺序标出 " +
                local.length +
                " 处。请确认前提、行动和结果是否属于同一件事。"
              : outside
                ? "含 " +
                  ids.length +
                  " 段原引用和 " +
                  outside +
                  " 段未引用的背景。下一步只带入原引用。"
                : "以下是原引用。高亮只用于定位，请结合完整发言判断。",
        ),
        comparisonCards(
          original,
          ids,
          marks,
          (t, matches) =>
            local.length
              ? div(
                  "row wrap spot-links",
                  local.map((point, i) =>
                    btn(
                      "第 " + (i + 1) + " 处 · " + point.title,
                      () => {
                        if (!summary.isConnected || !dialog.open) return;
                        if (!current()) {
                          stale();
                          return;
                        }
                        closeModal();
                        locate(t.id, point.loc, ids);
                      },
                      "btn sm",
                      "right",
                      {
                        "aria-label": "定位第 " + (i + 1) + " 处" + point.title,
                      },
                    ),
                  ),
                )
              : btn(
                  "定位原话",
                  () => {
                    if (!summary.isConnected || !dialog.open) return;
                    if (!current()) {
                      stale();
                      return;
                    }
                    closeModal();
                    locate(t.id, matches[0]?.loc || null, ids);
                  },
                  "plain sm link",
                  "right",
                  { "aria-label": "定位原稿第 " + t.id.slice(1) + " 段" },
                ),
          { doc, current, stale },
        ),
        buttons(
          btn("返回", closeModal, "plain sm"),
          btn(
            item ? "核对本句副本" : "用原引用写一句",
            () => {
              if (!summary.isConnected || !dialog.open) return;
              if (!current()) {
                stale();
                return;
              }
              sentenceDialog(S.byId.get(ids[0]), ids, item?.text || "", true);
            },
            "btn primary sm",
            "search",
          ),
        ),
      );
      dialog.classList.add("contrast-dialog");
      dialog.scrollTop = 0;
    },
    "btn sm",
    "search",
  );
}
