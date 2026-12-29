import { h, div, btn, sub, badge, label, choice, copy, stamp } from "./ui.js";

// Bound to a single open review. Checks refer to an exact string, revision
// and set of turn IDs, never to the card number alone.
export function reviewDraft(
  rows,
  reviews,
  { valid, inspect, stale, practice, partial },
) {
  const drafts = [];
  const output = h("div", { class: "review-excerpt-output", hidden: true });
  const progress = h("div", {
    class: "tiny muted",
    role: "status",
    "aria-live": "polite",
  });
  let round = 0;
  const chosen = () =>
    drafts.filter(
      (d) =>
        d.pick.node.checked &&
        !d.pick.node.disabled &&
        d.verified === d.text.value.trim(),
    );
  const preview = btn("预览所选", show, "btn sm");
  const controls = div("review-excerpt-controls", progress, preview);
  function reset() {
    round++;
    output.hidden = true;
    output.replaceChildren();
    progress.textContent =
      "已选 " + chosen().length + " / " + rows.length + " 条";
    preview.disabled = !chosen().length;
  }

  function source(r) {
    return h(
      "details",
      "details",
      h("summary", {}, "引用的原话 · " + r.source.length + " 段"),
      r.source.map((t) =>
        div(
          "sentence-proof",
          h("strong", {}, (t.speaker || "未标注") + " · " + stamp(t)),
          h("p", "flow-text", t.text),
        ),
      ),
    );
  }
  function card(r, info) {
    if (info.state === "skipped")
      return div(
        "excerpt-part",
        sub("第 " + r.number + " 条超出范围，不能加入。"),
      );
    const pick = choice("加入第 " + r.number + " 条", false, reset);
    const text = h("textarea", {
      value: r.text,
      rows: 3,
      autocomplete: "off",
      spellcheck: "false",
      "aria-label": "第 " + r.number + " 条核对副本",
    });
    const note = h("div", {
      class: "tiny",
      role: "status",
      "aria-live": "polite",
    });
    const d = {
      text,
      pick,
      original: r,
      version: 0,
      verified: null,
      controller: null,
    };
    drafts.push(d);
    const active = () => valid() && box.open && text.isConnected;
    function input() {
      d.controller?.abort();
      d.version++;
      d.verified = null;
      pick.node.checked = false;
      pick.node.disabled = true;
      const length = Array.from(text.value.trim()).length;
      check.disabled = length < 2 || length > 800;
      note.textContent = check.disabled
        ? "需要 2 至 800 字。"
        : "副本有改动，重新核对后才能加入。";
      reset();
    }
    const check = btn(
      "重新核对",
      async () => {
        if (!active()) {
          stale();
          return;
        }
        const current = ++d.version;
        const value = text.value.trim();
        const controller = new AbortController();
        d.controller = controller;
        note.textContent = "核对中…";
        try {
          const response = await inspect(r, value, controller.signal);
          if (current !== d.version || text.value.trim() !== value) return;
          if (!active()) {
            if (text.isConnected && box.open) stale();
            return;
          }
          reflect(response);
          reset();
        } catch (err) {
          if (current !== d.version || !box.open || !text.isConnected) return;
          if (!valid() || err.status === 409 || err.name === "Outdated") {
            stale();
            return;
          }
          note.textContent = err.message;
        } finally {
          if (d.controller === controller) d.controller = null;
        }
      },
      "btn sm",
      "search",
      { "aria-label": "重新核对第 " + r.number + " 条" },
    );
    function reflect(v) {
      const matched = v.state === "unconfirmed";
      d.verified = matched ? text.value.trim() : null;
      pick.node.checked = false;
      pick.node.disabled = !matched;
      check.disabled = matched;
      note.replaceChildren(
        badge(matched ? "未见明确冲突" : "需要核对", matched ? "sea" : "gold"),
        " ",
        matched ? "对照原话后手动勾选。" : v.detail || v.reason,
      );
    }
    reflect(info);
    text.addEventListener("input", input);
    return div(
      "excerpt-part",
      div("row wrap", h("strong", {}, "第 " + r.number + " 条"), source(r)),
      text,
      note,
      div("review-excerpt-controls", pick.view, check),
      btn(
        "恢复原句",
        () => {
          text.value = r.text;
          input();
          reflect(info);
          reset();
          text.focus();
        },
        "plain sm link",
        null,
        { "aria-label": "恢复第 " + r.number + " 条原句" },
      ),
    );
  }
  function excerpt(values) {
    const result = [
      (practice ? "合成演练 · " : "") +
        "核对摘录 · 选取 " +
        values.length +
        " / " +
        rows.length +
        " 条，仍需核实原文。",
    ];
    if (partial) result.push(partial);
    for (const d of values) {
      const citations = d.original.source
        .map(
          (t) =>
            "第 " +
            t.id.slice(1) +
            " 段" +
            (t.start != null || t.clock || t.page ? " · " + stamp(t) : ""),
        )
        .join("、");
      if (d.original.caution && d.original.text.trim() === d.verified)
        result.push("原回答提醒 · " + d.original.caution);
      const amended = d.verified !== d.original.text.trim();
      result.push(
        (amended ? "经编辑 · " : "") + d.verified + " [" + citations + "]",
      );
    }
    return result.join("\n");
  }
  function show() {
    if (!valid() || !box.open) {
      stale();
      return;
    }
    const picked = chosen();
    if (!picked.length) return;
    const ticket = round;
    const content = excerpt(picked);
    const body = h("textarea", {
      readOnly: true,
      rows: 5,
      value: content,
      autocomplete: "off",
      spellcheck: "false",
    });
    output.replaceChildren(
      label("复制前预览", body),
      btn(
        "复制所选摘录",
        async () => {
          if (
            !box.open ||
            !output.isConnected ||
            !valid() ||
            ticket !== round ||
            excerpt(chosen()) !== content
          ) {
            stale();
            return;
          }
          await copy(content);
        },
        "btn sm primary",
        "copy",
      ),
    );
    output.hidden = false;
    body.focus();
  }
  function clear() {
    for (const d of drafts) {
      d.version++;
      d.controller?.abort();
      d.verified = null;
      d.pick.node.checked = false;
      d.text.value = "";
    }
    drafts.length = 0;
    editor.replaceChildren();
    reset();
  }
  const editor = div("stack-tight");
  const box = h(
    "details",
    "details review-excerpt",
    h("summary", {}, "整理核对稿"),
    sub(
      "可修改副本。点击重新核对才会提交到当前工作台，引用不变，不调用模型。请对照引文后手动勾选。只在此处编辑，收起会清空副本和选择。",
    ),
    editor,
    controls,
    output,
  );
  box.addEventListener("toggle", () => {
    if (!box.open) {
      clear();
      return;
    }
    if (!valid()) {
      stale();
      return;
    }
    if (!drafts.length) {
      editor.replaceChildren(...rows.map((r, i) => card(r, reviews[i])));
      box.scrollIntoView({ block: "start", behavior: "instant" });
      reset();
    }
  });
  return { box, clear };
}
