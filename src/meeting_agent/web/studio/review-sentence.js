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

const states = {
  check: "建议回看原话",
  notice: "有一处需留意",
  uncertain: "未能对齐",
  unconfirmed: "未见明确冲突",
};

export function sentenceInspector(doc, revision, snapshot, check) {
  return async function inspect(row, text, signal, strict = true) {
    check();
    const info = await api(
      path("/review-sentence", doc),
      {
        ...snapshot,
        text,
        refs: row.refs,
        strict_evidence: strict,
      },
      "POST",
      signal,
    );
    check();
    if (
      info?.read_only !== true ||
      info.requests !== 0 ||
      info.strict_evidence !== strict ||
      info.content_revision !== revision ||
      !Object.hasOwn(states, info.state) ||
      !Number.isSafeInteger(info.context_count) ||
      info.context_count < 0 ||
      info.context_count > 24 ||
      !Array.isArray(info.refs) ||
      info.refs.length !== row.refs.length ||
      !row.refs.every((ref) => info.refs.includes(ref))
    ) {
      throw Object.assign(Error("核对结果与当前回答不一致，已清除。"), {
        name: "Outdated",
      });
    }
    return info;
  };
}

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
export function snippet(turn, loc) {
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

export function sentenceDialog(
  turn,
  refs = [],
  draft = "",
  expanded = false,
  locateExtra = false,
) {
  const doc = S.doc;
  const revision = doc.content_revision;
  const current = doc.turns.findIndex((t) => t.id === turn.id);
  if (current < 0) return;
  // Opening a non-cited proof must not turn it into a citation. A manual
  // review, with no incoming citation set, may start on the focused turn.
  const initial = new Set(refs);
  const sameFile = [...initial].filter(
    (id) => S.byId.get(id)?.part === turn.part,
  );
  const incomplete =
    sameFile.length !== initial.size ||
    sameFile.length > 5 ||
    sameFile.some((id) => Array.from(S.byId.get(id).text).length > 1000);
  const chosen = new Set(incomplete ? [] : initial.size ? sameFile : [turn.id]);
  const positions = new Map(doc.turns.map((v, i) => [v.id, i]));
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
  text.value = draft;
  const strict = choice("扩大检查范围", expanded, changed);
  const nextMode = span("muted tiny", "");
  const checkboxes = [];
  let generation = 0;
  const picks = div("evidence-picks");
  const matches = div("stack-tight");
  const lookup = h("input", {
    type: "search",
    placeholder: "按发言人或原话查找",
    autocomplete: "off",
    maxlength: 72,
    spellcheck: "false",
    "aria-label": "查找同一文件的其他发言",
  });
  const more =
    doc.turns.some((v) => v.part === turn.part && !near.includes(v)) &&
    h(
      "details",
      "details",
      h("summary", {}, "查找更早或更晚的发言"),
      lookup,
      matches,
      sub("只搜索当前文件。点选发言可定位原文，勾选后才用作依据。"),
    );
  function find() {
    const term = lookup.value.trim().toLocaleLowerCase();
    matches.replaceChildren();
    if (!term) return;
    let n = 0;
    for (const v of doc.turns) {
      if (v.part !== turn.part) continue;
      const at = v.text.toLocaleLowerCase().indexOf(term);
      if (at < 0 && !(v.speaker || "").toLocaleLowerCase().includes(term))
        continue;
      if (++n > 6) break;
      const start = Math.max(0, at - 12);
      matches.append(
        btn(
          [
            (v.speaker || "未标注") + " · " + stamp(v),
            span(
              "muted flow-text",
              (start ? "…" : "") +
                v.text.slice(start, start + 58) +
                (v.text.length > start + 58 ? "…" : ""),
            ),
          ],
          () => {
            if (
              !dialog.open ||
              !matches.isConnected ||
              S.doc !== doc ||
              revision !== S.doc.content_revision ||
              S.byId.get(v.id) !== v
            )
              return;
            const input = include(v);
            if (!input) return;
            more.open = false;
            reveal(input);
          },
          "quick-prompt sentence-match",
          null,
          { "data-ref": v.id },
        ),
      );
    }
    if (!n) matches.append(sub("没有匹配的发言。"));
    if (n > 6) matches.append(sub("仅显示前六处，输入更多文字可缩小范围。"));
  }
  lookup.addEventListener("input", find);
  lookup.addEventListener("keydown", (e) => {
    if (e.key === "Enter") e.preventDefault();
  });
  const sources = h(
    "details",
    { class: "details sentence-sources", open: true },
    h("summary", {}, h("strong", {}, "对照的原发言"), "　", tally),
    incomplete &&
      hint(
        "原引用跨文件、超过五段或含超长发言，请在当前文件内重新勾选。",
        "alert",
      ),
    initial.size > 0 &&
      !initial.has(turn.id) &&
      sub("当前查看的发言没有被这句话引用，已保留原来的引用选择。"),
    more,
    picks,
    sub("每段最多 1,000 字。邻近发言只供对照，不会自动补进引用。"),
  );
  let pending = null;
  function invalidate() {
    generation++;
    nextMode.textContent = "";
    pending?.abort();
    pending = null;
  }
  function renderReading(response, body) {
    const nodes = pointers(response.review_evidence);
    const later = response.later_ref && S.byId.get(response.later_ref);
    body.replaceChildren(
      row(
        badge(
          states[response.state] || "请复核",
          response.state === "unconfirmed" ? "sea" : "gold",
        ),
        span(
          "muted tiny",
          "已选 " +
            response.refs.length +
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
  }
  function showBoth(a, b) {
    const sorted = a.strict_evidence ? [b, a] : [a, b];
    const body = div("stack-tight");
    const buttons = [];
    const active = sorted.indexOf(b);
    const same =
      a.state === b.state && a.issue === b.issue && a.detail === b.detail;
    nextMode.textContent = "此项只影响下次核对。";
    function select(index) {
      buttons.forEach((element, j) =>
        element.setAttribute("aria-pressed", String(index === j)),
      );
      renderReading(sorted[index], body);
    }
    for (const [i, answer] of sorted.entries()) {
      const mode = i ? "扩大范围" : "日常核对";
      buttons.push(
        btn(
          [h("strong", {}, mode), span("tiny", states[answer.state])],
          () => select(i),
          "check-scope",
          null,
          { "aria-pressed": String(i === active) },
        ),
      );
    }
    const toggle = h(
      "div",
      {
        class: "check-scope-options",
        role: "group",
        "aria-label": "查看同句核对结果",
      },
      buttons,
    );
    result.replaceChildren(
      h(
        "strong",
        {},
        a.state !== b.state
          ? "两种核对结果不同"
          : same
            ? "两种核对结果相同"
            : "处理相同，核对理由不同",
      ),
      toggle,
      sub("同一句话、相同引文。点选查看各自依据，切换时不发出请求。"),
      body,
    );
    select(active);
    buttons[active].focus({ preventScroll: true });
    result.scrollIntoView({ block: "center", behavior: "instant" });
  }
  const action = btn(
    "核对这一句",
    async () => {
      invalidate();
      const id = generation;
      const strictFirst = strict.node.checked;
      const selection = near.filter((v) => chosen.has(v.id));
      const refs = selection.map((v) => v.id);
      const snapshot = version(doc);
      const statement = text.value.trim();
      const controller = new AbortController();
      pending = controller;
      const visible = () =>
        dialog.open && result.isConnected && generation === id;
      function check() {
        if (
          !visible() ||
          doc !== S.doc ||
          revision !== doc.content_revision ||
          snapshot.source_revision !== doc.source_revision ||
          snapshot.base_revision !== doc.revision ||
          statement !== text.value.trim() ||
          strict.node.checked !== strictFirst ||
          refs.length !== chosen.size ||
          selection.some((t) => S.byId.get(t.id) !== t || !chosen.has(t.id))
        ) {
          throw Object.assign(Error("发言或选择已变化，请重新核对。"), {
            name: "Outdated",
          });
        }
      }
      const inspect = sentenceInspector(doc, revision, snapshot, check);
      const read = (kind) =>
        inspect({ refs }, statement, controller.signal, kind);
      result.replaceChildren(sub("正在核对出处…"));
      try {
        const first = await read(strictFirst);
        if (!visible()) return;
        const body = div("stack-tight");
        renderReading(first, body);
        const message = span(
          "muted tiny",
          "只在当前工作台再核对一次，不请求生成模型。",
        );
        const compare = btn(
          strictFirst ? "对照日常核对" : "对照扩大范围",
          async () => {
            if (!visible()) return;
            message.textContent = "正在使用相同引文核对…";
            try {
              const second = await read(!strictFirst);
              if (visible()) showBoth(first, second);
            } catch (error) {
              if (!visible()) return;
              if (error.name === "Outdated" || error.status === 409) {
                result.replaceChildren(
                  hint("上下文已变化，请重新打开核对窗口。", "alert"),
                );
                return;
              }
              message.textContent =
                "未完成对照，已保留首次结果。" + error.message;
            }
          },
          "plain link sm",
        );
        result.replaceChildren(body, div("compare-action", compare, message));
        sources.open = false;
        result.focus({ preventScroll: true });
        result.scrollIntoView({ block: "center", behavior: "instant" });
      } catch (err) {
        if (visible()) result.replaceChildren(hint(err.message, "alert"));
      }
    },
    "btn primary",
    "search",
  );
  function changed() {
    invalidate();
    result.replaceChildren();
    syncChoices();
  }
  function syncChoices() {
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
            initial.has(v.id) && badge("本句引用", "sea"),
            tooLong && badge("超过千字", "gold"),
          ),
          span("flow-text", v.text),
        ),
      ),
      picks.children[index] || null,
    );
  }
  near.forEach(place);

  function include(source) {
    let at = near.indexOf(source);
    if (at < 0) {
      const pos = positions.get(source.id);
      if (pos === undefined || source.part !== turn.part) return null;
      at = near.findIndex((t) => positions.get(t.id) > pos);
      if (at < 0) at = near.length;
      near.splice(at, 0, source);
      place(source, at);
      syncChoices();
    }
    return checkboxes[at];
  }
  function reveal(input) {
    sources.open = true;
    const line = input.closest("label");
    picks.querySelector(".located")?.classList.remove("located");
    line.classList.add("located");
    if (input.disabled) {
      line.tabIndex = -1;
      line.focus({ preventScroll: true });
    } else input.focus({ preventScroll: true });
    line.scrollIntoView({ block: "center", behavior: "instant" });
  }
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
        const input = include(source);
        if (!input) return;
        chosen.add(source.id);
        input.checked = true;
        changed();
        result.replaceChildren(
          sub("已加入本次对照，请重新核对。原回答和纪要没有改动。"),
        );
        reveal(input);
      },
      "btn sm",
      null,
      { title: (source.speaker || "未标注") + " · " + stamp(source) },
    );
  }
  text.addEventListener("input", changed);
  const box = modal(
    "对照多轮发言",
    sub(
      draft
        ? "已带入回答和本句引用。点击核对才提交给当前工作台，不调用生成模型。修改不会写回回答。"
        : "点击核对才提交给当前工作台，不调用生成模型。关窗后清除草稿。",
    ),
    label(
      "待核对的纪要",
      text,
      "最多 800 字。并列两件事时，也请检查是否有因果依据。",
    ),
    sources,
    div("row wrap", strict.view, nextMode),
    result,
    buttons(btn("关闭并清空", closeModal, "plain"), action),
  );
  dialog.classList.add("sentence-review");
  changed();
  const selected = picks.querySelector("input:checked");
  if (selected)
    picks.scrollTop = Math.max(0, selected.closest("label").offsetTop - 32);
  if (locateExtra && !initial.has(turn.id)) {
    const extra = checkboxes[near.indexOf(turn)];
    if (extra) reveal(extra);
  }
  const cleanup = () => {
    if (dialog.open && box.isConnected) return;
    invalidate();
    text.value = "";
    lookup.value = "";
    matches.replaceChildren();
    chosen.clear();
    result.replaceChildren();
    picks.replaceChildren();
    dialog.removeEventListener("close", cleanup);
  };
  dialog.addEventListener("close", cleanup);
}
