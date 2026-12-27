import {
  S,
  api,
  badge,
  btn,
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
  const run = btn(
    "本机压缩这段",
    async () => {
      if (!body.isConnected || S.doc !== doc) return;
      const source = version(doc);
      body.replaceChildren(sub("正在本机整理并核对…"));
      try {
        const result = await api(path("/rewrite", doc), {
          ...source,
          ref: turn.id,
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
        if (result.state !== "draft" || !draft) {
          const explanation = {
            insufficient_reduction: "没有明显缩短，保留原话。",
            no_single_answer: "未取得一条完整改述，保留原话。",
          };
          body.replaceChildren(
            notice ||
              sub(
                explanation[result.code] ||
                  errors[result.code] ||
                  "无法核对改述，保留原话。",
              ),
          );
          return;
        }
        body.replaceChildren(
          div(
            "stack-tight",
            div(
              "row wrap",
              badge("压缩草稿", "violet"),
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
            sub("请核对条件、对象和语气。关闭后不保存。"),
            div(
              "row wrap",
              btn(
                "复制草稿",
                () => copyAnswer({ ...result, condense: true }),
                "btn sm",
                "copy",
              ),
              btn(
                "清除草稿",
                () => {
                  body.replaceChildren();
                  run.hidden = false;
                  run.focus();
                },
                "plain link sm",
              ),
            ),
          ),
        );
        run.hidden = true;
        body.querySelector("button")?.focus({ preventScroll: true });
      } catch (err) {
        if (body.isConnected) body.replaceChildren(hint(err.message, "alert"));
      }
    },
    "btn sm",
    "spark",
  );
  return div(
    "quote-rewrite",
    div("row wrap", run, span("muted tiny", "离线 · 只改写本段")),
    body,
  );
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
    sub("此处展示当前原话。点击回答后的引用可查看上下文。"),
  );
}
