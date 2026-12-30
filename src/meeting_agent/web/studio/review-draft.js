import { quoteBatch } from "./review-batch.js";
import { excerptSource } from "./review-source.js";
import {
  S,
  h,
  div,
  btn,
  sub,
  badge,
  label,
  choice,
  copy,
  stamp,
} from "./ui.js";

// Bound to a single open review. Checks refer to an exact string, revision
// and set of turn IDs, never to the card number alone.
export function reviewDraft(
  rows,
  reviews,
  {
    valid,
    inspect,
    stale,
    practice,
    partial,
    quotationsOnly = false,
    quotationTitle = "",
    rejected = false,
  },
) {
  const drafts = [];
  // Share source coordinates with the clipboard, without filenames or paths.
  const multipleFiles = S.doc?.parts?.length > 1;
  function reference(t, annotation = "") {
    const marker = "第 " + t.id.slice(1) + " 段";
    const where = stamp(t);
    const file =
      multipleFiles && Number.isSafeInteger(t.part) && t.part >= 0
        ? "文件 " + (t.part + 1)
        : "";
    return [file, marker, annotation, where && where !== marker ? where : ""]
      .filter(Boolean)
      .join(" · ");
  }
  let batch = null;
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
        (!quotationsOnly ||
          (d.source !== d.original.source && quoteOf(d) === d.verified)) &&
        d.source === d.verifiedSource &&
        d.verified === d.text.value.trim(),
    );
  function quoteOf(d) {
    if (d.source.length !== 1) return "";
    const source = d.source[0].text;
    const literal = d.excerpt
      ? Array.from(source).slice(d.excerpt.start, d.excerpt.end).join("")
      : source.trim();
    return literal.replace(/\r\n?/gu, "\n");
  }
  const preview = btn("预览所选", show, "btn sm");
  const controls = div("review-excerpt-controls", progress, preview);
  function reset() {
    round++;
    output.hidden = true;
    output.replaceChildren();
    progress.textContent =
      "已选 " + chosen().length + " / " + rows.length + " 条";
    preview.disabled = !chosen().length;
    batch?.refresh();
  }

  function source(r, use) {
    return h(
      "details",
      { class: "details", open: quotationsOnly && r.number === 1 },
      h(
        "summary",
        {},
        quotationsOnly
          ? "查看第 " +
              r.source[0].id.slice(1) +
              " 段 · " +
              (r.source[0].speaker || "未标注")
          : "引用的原话 · " + r.source.length + " 段",
      ),
      !quotationsOnly &&
        sub(
          "摘用会替换这条副本，只引用所选段落。原话和署名可能包含敏感信息，请在复制前检查。",
        ),
      r.source.map((t) =>
        div(
          "sentence-proof",
          h("strong", {}, reference(t, t.speaker || "未标注")),
          excerptSource(t, r.number, use),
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
      readOnly: quotationsOnly,
      placeholder: quotationsOnly ? "请从上方原话中选取" : undefined,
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
      source: r.source,
      excerpt: null,
      verifiedSource: null,
      undo: [],
      version: 0,
      verified: null,
      controller: null,
    };
    drafts.push(d);
    const active = () => valid() && box.open && text.isConnected;
    function input() {
      batch?.changed();
      d.controller?.abort();
      d.controller = null;
      d.reviewed = false;
      d.version++;
      d.verified = null;
      d.verifiedSource = null;
      pick.node.checked = false;
      pick.node.disabled = true;
      const length = Array.from(text.value.trim()).length;
      check.disabled = length < 2 || length > 800;
      note.textContent =
        quotationsOnly && !check.disabled
          ? "已选原话，请严格核对后再勾选。"
          : check.disabled
            ? "需要 2 至 800 字。"
            : "副本有改动，重新核对后才能加入。";
      reset();
    }
    const binding = h("div", { class: "excerpt-binding", hidden: true });
    const citations = source(r, use);
    function updateScope() {
      binding.hidden = d.source === r.source;
      binding.replaceChildren();
      if (binding.hidden) return;
      const used = d.source[0];
      binding.append(
        badge("仅第 " + used.id.slice(1) + " 段", "sea"),
        h(
          "span",
          "tiny",
          (used.speaker || "未标注") +
            (d.excerpt
              ? " · " + d.excerpt.label + "，核对仍使用完整原段"
              : " · 本次核对及摘录只使用这段原话"),
        ),
        btn(
          "撤销摘用",
          () => {
            if (!active()) {
              stale();
              return;
            }
            const previous = d.undo.pop();
            if (!previous) return;
            text.value = previous.text;
            d.source = previous.source;
            d.excerpt = previous.excerpt;
            input();
            updateScope();
            text.focus();
          },
          "plain sm link",
          null,
          { "aria-label": "撤销第 " + r.number + " 条摘用" },
        ),
      );
    }
    function use(turn, range = null, focus = true) {
      if (!active()) {
        stale();
        return;
      }
      if (!r.source.includes(turn)) return;
      // Retain the most recent edit before each switch. Keep the first
      // snapshot too, so repeated toggles always have a path back.
      if (d.undo.length === 8) d.undo.splice(1, 1);
      d.undo.push({ text: text.value, source: d.source, excerpt: d.excerpt });
      d.excerpt = range;
      d.source = [turn];
      text.value = range?.text ?? turn.text.trim();
      citations.open = false;
      input();
      updateScope();
      if (focus) text.focus();
    }
    async function verify(automatic = false) {
      if (!automatic) batch?.stop();
      if (d.controller || check.disabled) return false;
      if (!active()) {
        stale();
        return;
      }
      const current = ++d.version;
      const value = text.value.trim();
      if (
        quotationsOnly &&
        (d.source === r.source || !value || value !== quoteOf(d))
      ) {
        stale();
        return;
      }
      const controller = new AbortController();
      d.controller = controller;
      check.disabled = true;
      batch?.refresh();
      note.textContent = "核对中…";
      try {
        const selected = d.source;
        const response = await inspect(
          { refs: selected.map((t) => t.id) },
          value,
          controller.signal,
        );
        if (
          current !== d.version ||
          d.source !== selected ||
          text.value.trim() !== value
        )
          return;
        if (!active()) {
          if (text.isConnected && box.open) stale();
          return;
        }
        reflect(response);
        reset();
        return true;
      } catch (err) {
        if (current !== d.version || !box.open || !text.isConnected) return;
        if (!valid() || err.status === 409 || err.name === "Outdated") {
          stale();
          return;
        }
        note.textContent = err.message;
      } finally {
        if (d.controller === controller) {
          d.controller = null;
          if (current === d.version && !d.verified) check.disabled = false;
          batch?.refresh();
        }
      }
      return false;
    }
    const check = btn("重新核对", () => verify(), "btn sm", "search", {
      "aria-label": "重新核对第 " + r.number + " 条",
    });
    function reflect(v) {
      const matched = v.state === "unconfirmed";
      d.reviewed = v.state !== "empty";
      d.verified = matched ? text.value.trim() : null;
      d.verifiedSource = matched ? d.source : null;
      pick.node.checked = false;
      pick.node.disabled = !matched;
      check.disabled = matched || v.state === "empty";
      note.replaceChildren(
        badge(
          matched
            ? "未见明确冲突"
            : v.state === "empty"
              ? "待选取"
              : "需要核对",
          matched ? "sea" : "gold",
        ),
        " ",
        matched ? "对照原话后手动勾选。" : v.detail || v.reason,
      );
    }
    if (quotationsOnly) {
      const turn = r.source[0];
      const size = Array.from(turn.text.trim()).length;
      d.open = () => {
        citations.open = true;
        citations.querySelector("summary").focus();
        citations.scrollIntoView({ block: "nearest", behavior: "instant" });
      };
      d.fillable = () =>
        !d.text.value &&
        size >= 2 &&
        size <= 800 &&
        !citations.querySelector('.quote-toggle[aria-expanded="true"]');
      d.fill = () => use(turn, null, false);
      d.ready = () =>
        !d.reviewed &&
        !d.controller &&
        !check.disabled &&
        d.source !== r.source &&
        text.value.trim() === quoteOf(d);
      d.cancel = () => {
        if (!d.controller) return;
        d.version++;
        d.controller.abort();
        d.controller = null;
        note.textContent = "已停止，可重新核对。";
        check.disabled = false;
      };
      d.verify = verify;
      citations.addEventListener("click", () => batch?.refresh());
    }
    reflect(info);
    text.addEventListener("input", input);
    return div(
      "excerpt-part",
      div("row wrap", h("strong", {}, "第 " + r.number + " 条"), citations),
      binding,
      text,
      note,
      div("review-excerpt-controls", pick.view, check),
      btn(
        quotationsOnly ? "清空本条" : "恢复原句",
        () => {
          if (!active()) {
            stale();
            return;
          }
          d.source = r.source;
          d.excerpt = null;
          d.undo.length = 0;
          text.value = r.text;
          input();
          updateScope();
          reflect(info);
          reset();
          text.focus();
        },
        "plain sm link",
        null,
        {
          "aria-label": quotationsOnly
            ? "清空第 " + r.number + " 条摘录"
            : "恢复第 " + r.number + " 条原句",
        },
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
      const exactRange =
        d.excerpt && d.excerpt.text === d.verified && quoteOf(d) === d.verified;
      const citations = d.source
        .map((t) => reference(t, exactRange ? d.excerpt.label : ""))
        .join("、");
      if (d.original.caution && d.original.text.trim() === d.verified)
        result.push("原回答提醒 · " + d.original.caution);
      const picked = d.source !== d.original.source;
      const verbatim = picked && quoteOf(d) === d.verified;
      const amended = picked || d.verified !== d.original.text.trim();
      const entry = verbatim
        ? (exactRange ? "原话节选 · " : "摘用原话 · ") +
          (d.source[0].speaker || "未标注") +
          "「" +
          d.verified +
          "」"
        : (amended ? "经编辑 · " : "") + d.verified;
      result.push(entry + " [" + citations + "]");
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
    batch?.stop();
    batch = null;
    for (const d of drafts) {
      d.version++;
      d.controller?.abort();
      d.verified = null;
      d.undo.length = 0;
      d.excerpt = null;
      d.verifiedSource = null;
      d.source = d.original.source;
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
    h(
      "summary",
      {},
      quotationsOnly
        ? quotationTitle || "从原话重新整理 · " + rows.length + " 段"
        : "整理核对稿",
    ),
    sub(
      rejected
        ? "这里只提供来源位置，不表示原话能回答问题。可选连续原句或整段，需逐条核对和勾选。仅在工作台内核对，不调用生成模型。请检查敏感信息。收起或关闭会清空摘录。"
        : quotationsOnly
          ? "这里只能摘用本次引用的原话。每段需单独核对并手动勾选。不会恢复撤下的说法，也不调用生成模型。请留意原话中的敏感信息。"
          : "可修改副本、摘用整段或选取连续原句。点击重新核对才会提交到当前工作台，不调用模型。请对照原话后手动勾选。收起会清空副本和选择。",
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
      const parts = rows.map((r, i) => card(r, reviews[i]));
      if (quotationsOnly && drafts.length > 1) {
        batch = quoteBatch(
          drafts,
          () => valid() && box.open && box.isConnected,
          stale,
        );
        parts.unshift(batch.panel);
      }
      editor.replaceChildren(...parts);
      box.scrollIntoView({ block: "start", behavior: "instant" });
      reset();
    }
  });
  return { box, clear };
}
