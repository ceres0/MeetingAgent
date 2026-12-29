import {
  S,
  h,
  div,
  span,
  row,
  btn,
  choice,
  label,
  sub,
  hint,
  badge,
  stamp,
  modal,
  dialog,
  api,
  path,
  version,
  closeModal,
  buttons,
} from "./ui.js";

const highlights = {
  voice: "表态来源",
  contrast: "对照发言",
  anchor: "对应原话",
  cause: "原因线索",
  effect: "结果线索",
  question: "问题原文",
  condition: "原有条件",
  context: "邻近发言",
};
export function pointers(list) {
  const result = [];
  if (!Array.isArray(list)) return result;
  for (const loc of list.slice(0, 4)) {
    const turn = S.byId.get(loc?.ref);
    if (
      !turn ||
      !Object.hasOwn(highlights, loc.kind) ||
      typeof loc.cited !== "boolean"
    )
      continue;
    const { start, end } = loc;
    if (
      !Number.isInteger(start) ||
      !Number.isInteger(end) ||
      start < 0 ||
      end <= start ||
      end > Array.from(turn.text).length
    )
      continue;
    result.push({
      turn,
      loc,
      title: highlights[loc.kind],
      outside: !loc.cited,
    });
  }
  return result;
}

export function proofLinks(note, open) {
  const doc = S.doc;
  const revision = doc?.content_revision;
  return pointers(note.review_evidence).map(({ turn, loc, title, outside }) =>
    btn(
      title + " · " + stamp(turn) + (outside ? "（未引用）" : ""),
      () => {
        if (doc === S.doc && revision === doc?.content_revision)
          open(turn.id, loc, note.refs || []);
      },
      "plain link sm",
      "right",
      {
        "data-ref": turn.id,
        title: (turn.speaker || "未标注") + " · " + title,
      },
    ),
  );
}
function snippet(turn, loc) {
  const points = Array.from(turn.text);
  const { start, end } = loc;
  const a = Math.max(0, start - 36),
    b = Math.min(points.length, end + 45);
  return h(
    "p",
    "flow-text",
    a > 0 && "…",
    points.slice(a, start).join(""),
    h("mark", {}, points.slice(start, end).join("")),
    points.slice(end, b).join(""),
    b < points.length && "…",
  );
}

export function sentenceDialog(turn, refs = []) {
  const doc = S.doc;
  const revision = doc.content_revision;
  const current = doc.turns.findIndex((t) => t.id === turn.id);
  if (current < 0) return;
  const chosen = new Set(
    Array.from(
      new Set([
        turn.id,
        ...refs.filter((k) => S.byId.get(k)?.part === turn.part),
      ]),
    ).slice(0, 5),
  );
  const near = doc.turns.filter(
    (v, i) =>
      v.part === turn.part && (chosen.has(v.id) || Math.abs(current - i) <= 4),
  );
  const result = h("div", {
    class: "sentence-outcome stack-tight",
    role: "status",
    "aria-live": "polite",
    tabindex: "-1",
  });
  const tally = span("muted tiny", "");
  const text = h("textarea", {
    autofocus: true,
    rows: 3,
    maxlength: 800,
    placeholder: "粘贴一句纪要，保留发言人和前提",
    autocomplete: "off",
    spellcheck: "false",
  });
  const strict = choice("扩大检查范围", false, changed);
  const checkboxes = [];
  let generation = 0;
  const picks = div("evidence-picks");
  const sources = h(
    "details",
    { class: "details sentence-sources", open: true },
    h("summary", {}, h("strong", {}, "对照的原发言"), "　", tally),
    picks,
    sub("每段最多 1,000 字。邻近发言只供对照，不会自动补进引用。"),
  );
  const action = btn(
    "核对这一句",
    async () => {
      const selection = near.filter((v) => chosen.has(v.id)).map((v) => v.id);
      const id = ++generation;
      result.replaceChildren(sub("正在核对出处…"));
      try {
        const response = await api(path("/review-sentence", doc), {
          ...version(doc),
          text: text.value.trim(),
          refs: selection,
          strict_evidence: strict.node.checked,
        });
        if (!dialog.open || !result.isConnected || generation !== id) return;
        if (
          S.doc !== doc ||
          revision !== doc.content_revision ||
          response.content_revision !== revision
        ) {
          result.replaceChildren(
            hint("发言已经更新，请关闭后重新选择。", "alert"),
          );
          return;
        }
        const nodes = pointers(response.review_evidence);
        const later = response.later_ref && S.byId.get(response.later_ref);
        const status = {
          check: "建议回看原话",
          notice: "有一处需留意",
          uncertain: "未能对齐",
          unconfirmed: "未见明确冲突",
        };
        result.replaceChildren(
          row(
            badge(
              status[response.state] || "请复核",
              response.state === "unconfirmed" ? "sea" : "gold",
            ),
            span(
              "muted tiny",
              "已选 " +
                selection.length +
                " 段，另查 " +
                response.context_count +
                " 段上下文",
            ),
          ),
          h("p", "flow-text", response.reason),
          ...(response.detail && response.reason !== response.detail
            ? [sub(response.detail)]
            : []),
          ...nodes.map(({ turn: source, loc, title, outside }) =>
            div(
              "sentence-proof",
              row(
                h("strong", {}, title),
                span(
                  "muted tiny",
                  (source.speaker || "未标注") + " · " + stamp(source),
                ),
                outside && badge("未引用", "gold"),
              ),
              snippet(source, loc),
              outside && addToReview(source),
            ),
          ),
          ...(later
            ? [
                div(
                  "sentence-proof",
                  h("strong", {}, "后续更正 · " + stamp(later)),
                  h("p", "flow-text", later.text),
                  addToReview(later),
                ),
              ]
            : []),
        );
        sources.open = false;
        result.focus({ preventScroll: true });
        result.scrollIntoView({ block: "center", behavior: "instant" });
      } catch (e) {
        if (dialog.open && result.isConnected && generation === id)
          result.replaceChildren(hint(e.message, "alert"));
      }
    },
    "btn primary",
    "search",
  );
  function changed() {
    generation++;
    result.replaceChildren();
    tally.textContent = "已选 " + chosen.size + " / 5";
    for (const node of checkboxes)
      node.disabled =
        (!node.checked && chosen.size >= 5) || node.dataset.long === "yes";
    action.disabled =
      chosen.size === 0 || Array.from(text.value.trim()).length < 2;
  }
  function place(v, index) {
    const tooLong = Array.from(v.text).length > 1000;
    if (tooLong) chosen.delete(v.id);
    const node = h("input", {
      type: "checkbox",
      checked: chosen.has(v.id),
      "data-long": tooLong ? "yes" : "no",
      "aria-label": "选作依据 " + (v.speaker || "未标注") + " " + stamp(v),
    });
    node.addEventListener("change", () => {
      if (node.checked) chosen.add(v.id);
      else chosen.delete(v.id);
      changed();
    });
    checkboxes.splice(index, 0, node);
    picks.insertBefore(
      h(
        "label",
        "evidence-pick",
        node,
        div(
          "stack-tight",
          row(
            h("strong", {}, v.speaker || "未标注"),
            span("muted tiny", stamp(v)),
            v.id === turn.id && badge("当前", "violet"),
            tooLong && badge("超过千字", "gold"),
          ),
          span("flow-text", v.text),
        ),
      ),
      picks.children[index] || null,
    );
  }
  near.forEach(place);

  function addToReview(source) {
    if (source.part !== turn.part || chosen.has(source.id)) return null;
    if (Array.from(source.text).length > 1000)
      return sub("该段超过 1,000 字，只能对照原文。");
    const full = chosen.size >= 5;
    return btn(
      full ? "先取消一段已选发言" : "加入本次核对",
      () => {
        if (
          !dialog.open ||
          !result.isConnected ||
          doc !== S.doc ||
          revision !== S.doc.content_revision ||
          source !== S.byId.get(source.id)
        )
          return;
        sources.open = true;
        if (chosen.size >= 5) {
          const first = checkboxes.find((c) => c.checked);
          first?.focus();
          return;
        }
        let at = near.indexOf(source);
        if (at < 0) {
          // Evidence may be within four turns of a second selected source,
          // outside the list around the original cursor.
          const pos = doc.turns.indexOf(source);
          if (pos < 0) return;
          at = near.findIndex((t) => doc.turns.indexOf(t) > pos);
          if (at < 0) at = near.length;
          near.splice(at, 0, source);
          place(source, at);
        }
        chosen.add(source.id);
        const input = checkboxes[at];
        input.checked = true;
        changed();
        result.replaceChildren(
          sub("已加入本次对照，请重新核对。原回答和纪要没有改动。"),
        );
        input.focus({ preventScroll: true });
        input
          .closest("label")
          .scrollIntoView({ block: "center", behavior: "instant" });
      },
      "btn sm",
      null,
      { title: (source.speaker || "未标注") + " · " + stamp(source) },
    );
  }
  text.addEventListener("input", changed);
  const box = modal(
    "对照多轮发言",
    sub("只在本机核对，不调用生成模型。关窗后清除草稿。"),
    label(
      "待核对的纪要",
      text,
      "最多 800 字。并列两件事时，也请检查是否有因果依据。",
    ),
    sources,
    strict.view,
    result,
    buttons(btn("关闭并清空", closeModal, "plain"), action),
  );
  dialog.classList.add("sentence-review");
  changed();
  const selected = picks.querySelector("input:checked");
  if (selected)
    picks.scrollTop = Math.max(0, selected.closest("label").offsetTop - 32);
  const cleanup = () => {
    if (dialog.open && box.isConnected) return;
    generation++;
    text.value = "";
    chosen.clear();
    result.replaceChildren();
    picks.replaceChildren();
    dialog.removeEventListener("close", cleanup);
  };
  dialog.addEventListener("close", cleanup);
}
