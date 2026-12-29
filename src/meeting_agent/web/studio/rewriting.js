import {
  S,
  api,
  badge,
  btn,
  choice,
  div,
  errors,
  h,
  hint,
  path,
  span,
  stamp,
  sub,
  version,
} from "./ui.js";
import { wordingChanges } from "./wording.js";
import { sentenceDialog } from "./review-sentence.js";

export function strictEvidenceOption(tool, active = false, balanced = false) {
  const { node, view } = choice("本次严格复核", active);
  const extra = choice("本次平衡复核（试验）", balanced && !active);
  const help = sub("");
  help.id = tool + "-evidence-help";
  help.setAttribute("aria-live", "polite");
  node.setAttribute("aria-describedby", help.id);
  extra.node.setAttribute("aria-describedby", help.id);
  const explain = (event) => {
    if (event?.target === node && node.checked) extra.node.checked = false;
    if (event?.target === extra.node && extra.node.checked)
      node.checked = false;
    help.textContent = node.checked
      ? "本次扩大撤下范围，可能误拦正确内容。不额外调用模型。"
      : extra.node.checked
        ? "平衡复核对单段改写加一道本机评分，可能误拦或漏检。不额外调用生成模型。"
        : "默认按原话自动撤下或提醒，仍可能漏检。不额外调用模型。";
  };
  explain();
  node.addEventListener("change", explain);
  extra.node.addEventListener("change", explain);
  return {
    node,
    balanced: extra.node,
    view: div("stack-tight", div("row wrap", extra.view, view), help),
    reset() {
      node.checked = false;
      node.disabled = false;
      extra.node.checked = false;
      extra.node.disabled = false;
      explain();
    },
  };
}

function changes(source, draft) {
  if (
    source === draft ||
    source.length > 1200 ||
    draft.length > 1600 ||
    Array.from(source).length > 600 ||
    Array.from(draft).length > 800
  )
    return null;
  const box = h(
    "details",
    "details wording-compare",
    h("summary", {}, "查看措辞变化"),
  );
  box.addEventListener("toggle", () => {
    if (!box.open || box.childElementCount > 1) return;
    const compared = wordingChanges(source, draft);
    if (!compared) {
      box.append(sub("忽略空白和常见标点后，未发现需要标注的字词。"));
      return;
    }
    const row = (name, values, style) =>
      div(
        style,
        h("strong", {}, name),
        h(
          "p",
          {},
          values.map(({ mark, text }) => (mark ? h("mark", {}, text) : text)),
        ),
      );
    box.append(
      row("原话 · 标出省略或替换处", compared.original, "wording-original"),
      row("改述 · 标出新增或移位处", compared.revised, "wording-revised"),
      sub("按字序比较。繁简、同义或语序变化也会标出，标记不代表事实错误。"),
    );
  });
  return box;
}

export function localRewrite(turn, claimNotice, copyAnswer) {
  if (!S.rewrite_limit) return null;
  if (Array.from(turn.text).length > S.rewrite_limit)
    return sub("单段压缩最多 " + S.rewrite_limit + " 个字符，当前仅展示原话。");
  const doc = S.doc;
  const body = h("div", { class: "rewrite-result", "aria-live": "polite" });
  const strict = strictEvidenceOption("rewrite");
  const reset = () => {
    body.replaceChildren();
    controls.hidden = false;
    run.focus();
  };
  const run = btn(
    "本机压缩这段",
    async () => {
      if (!body.isConnected || S.doc !== doc) return;
      const source = version(doc);
      strict.node.disabled = true;
      strict.balanced.disabled = true;
      body.replaceChildren(sub("正在本机整理并核对…"));
      try {
        const result = await api(path("/rewrite", doc), {
          ...source,
          ref: turn.id,
          ...(strict.node.checked ? { strict_evidence: true } : {}),
          ...(strict.balanced.checked ? { balanced_evidence: true } : {}),
        });
        if (
          !body.isConnected ||
          S.doc !== doc ||
          doc.revision !== source.base_revision ||
          result.content_revision !== doc.content_revision ||
          result.ref !== turn.id
        ) {
          body.replaceChildren();
          return;
        }
        const notice = claimNotice(result);
        const draft = result.items?.[0];
        const mode = result.balanced_evidence
          ? badge("本次平衡复核（试验）", "violet")
          : result.strict_evidence && badge("本次严格复核", "violet");
        controls.hidden = true;
        if (result.state !== "draft" || !draft) {
          const explanation = {
            insufficient_reduction: "没有明显缩短，保留原话。",
            no_single_answer: "未取得一条完整改述，保留原话。",
          };
          body.replaceChildren(
            div(
              "stack-tight",
              mode && div("row", mode),
              notice ||
                sub(
                  explanation[result.code] ||
                    errors[result.code] ||
                    "无法核对改述，保留原话。",
                ),
              div("row", btn("重新选择", reset, "plain sm link")),
            ),
          );
          body.querySelector("button")?.focus({ preventScroll: true });
          return;
        }
        body.replaceChildren(
          div(
            "stack-tight",
            div(
              "row wrap",
              badge("压缩草稿", "violet"),
              mode,
              result.claim_advice?.length > 0 && badge("待核对", "gold"),
              span(
                "muted tiny",
                result.source_size +
                  " → " +
                  result.draft_size +
                  " 字（不计标点空格）",
              ),
            ),
            h("p", "flow-text", draft.text),
            notice,
            changes(turn.text, draft.text),
            result.claim_advice?.length !== 1 &&
              sub("请核对条件、对象和语气。关闭后不保存。"),
            div(
              "row wrap",
              btn(
                "复制草稿",
                () => copyAnswer({ ...result, condense: true }),
                "btn sm",
                "copy",
              ),
              btn("清除草稿", reset, "plain link sm"),
            ),
          ),
        );
        body.querySelector("button")?.focus({ preventScroll: true });
      } catch (err) {
        controls.hidden = false;
        if (body.isConnected) body.replaceChildren(hint(err.message, "alert"));
      } finally {
        strict.reset();
      }
    },
    "btn sm",
    "spark",
  );
  const controls = div(
    "stack-tight",
    strict.view,
    div("row wrap", run, span("muted tiny", "离线 · 只改写本段")),
  );
  return div("quote-rewrite", controls, body);
}

export function compareQuote(result, item) {
  if (
    !result.claim_checks ||
    !result.model ||
    result.content_revision !== S.doc.content_revision ||
    !item.refs?.length
  )
    return null;
  // Always read the local, revision-bound transcript, never model-supplied text.
  const turns = item.refs.map((ref) => S.byId.get(ref));
  if (turns.some((turn) => !turn)) return null;
  const doc = S.doc;
  const revision = doc.content_revision;
  const canReview =
    doc.turns.length >= 2 &&
    turns.length <= 5 &&
    Array.from(item.text).length <= 800 &&
    turns.every(
      (t) => t.part === turns[0].part && Array.from(t.text).length <= 1000,
    );
  return h(
    "details",
    {
      class: "details answer-source",
      open:
        result.condense &&
        result.items.length === 1 &&
        turns.length === 1 &&
        turns[0].text.length <= 320,
    },
    h("summary", {}, "对照原话 · " + turns.length + " 段"),
    turns.map((turn) =>
      h(
        "blockquote",
        {},
        h("strong", {}, (turn.speaker || "未标注发言人") + " · " + stamp(turn)),
        h("p", {}, turn.text),
      ),
    ),
    turns.length === 1 && changes(turns[0].text, item.text),
    canReview &&
      btn(
        "带入本句核对",
        () => {
          if (
            S.doc === doc &&
            revision === doc.content_revision &&
            turns.every((t) => S.byId.get(t.id) === t)
          )
            sentenceDialog(turns[0], item.refs, item.text);
        },
        "plain link sm",
        "search",
      ),
    sub("此处展示当前原话。点击回答后的引用可查看上下文。"),
  );
}
