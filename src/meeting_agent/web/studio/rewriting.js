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
import { wordingChanges, phraseMatches } from "./wording.js";
import { sentenceDialog } from "./review-sentence.js";
import { searchOtherTurns } from "./quote-search.js";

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

function locatePhrases(item, turns, bodies, current) {
  const host = div("quote-index");
  let prepared = false;
  const status = h("p", { class: "muted tiny", role: "status" });
  const controls = div("quote-picker");
  let active = -1;
  function clear() {
    bodies.forEach((p, i) => {
      p.textContent = turns[i].text;
    });
    controls
      .querySelectorAll("button")
      .forEach((b) => b.setAttribute("aria-pressed", "false"));
    status.replaceChildren();
  }
  function select(button, index, entry) {
    clear();
    if (!current()) {
      host.replaceChildren(sub("原话已更新，请重新打开本次回答。"));
      return;
    }
    if (active === index) {
      active = -1;
      return;
    }
    active = index;
    button.setAttribute("aria-pressed", "true");
    const hits = [];
    entry.hits.forEach((match, i) => {
      if (!match) return;
      const turn = turns[i];
      const text = Array.from(turn.text);
      const mark = h("mark", { tabindex: "-1" }, match.excerpt);
      bodies[i].replaceChildren(
        text.slice(0, match.start).join(""),
        mark,
        text.slice(match.end).join(""),
      );
      const jump = btn(
        (turn.speaker || "未标注发言人") +
          " · " +
          stamp(turn) +
          "「" +
          text
            .slice(match.start, Math.min(match.end, match.start + 20))
            .join("") +
          (match.end - match.start > 20 ? "…" : "") +
          "」",
        () => {
          if (!current()) {
            clear();
            host.replaceChildren(sub("原话已更新，请重新打开本次回答。"));
            return;
          }
          mark.focus({ preventScroll: true });
          mark.scrollIntoView({ block: "center" });
        },
        "plain link sm quote-jump",
        null,
      );
      jump.setAttribute(
        "aria-label",
        "定位第 " + (i + 1) + " 份引用中的相同字词，" + jump.textContent,
      );
      hits.push(jump);
    });
    status.append(
      hits.length
        ? "找到相同字词，可定位到原话。"
        : "没找到连续四字相同的地方。请对照下方原话，检查是否为同义改写。",
      ...hits,
    );
  }
  return {
    host,
    prepare() {
      if (prepared || !current()) return;
      prepared = true;
      const matches = phraseMatches(
        item.text,
        turns.map((t) => t.text),
      );
      if (!matches.length) return;
      for (const [i, entry] of matches.entries()) {
        const labels = entry.hits.flatMap((v, j) =>
          v ? [turns[j].speaker || "未标注发言人"] : [],
        );
        controls.append(
          btn(
            [
              span("", entry.phrase),
              span(
                "tiny",
                labels.length
                  ? [...new Set(labels)].join("、")
                  : "未找到相同字词",
              ),
            ],
            (button) => select(button, i, entry),
            "quote-pick",
            null,
            { "aria-pressed": "false" },
          ),
        );
      }
      host.append(
        h("strong", {}, "按改述片段找原话"),
        sub(
          "点选片段，查看各段原话中最长的相同字词（至少四字）。说过这句话的人不一定是执行者，请另行核对因果。",
        ),
        controls,
        status,
      );
    },
  };
}

function beyondQuotes(item, turns, doc, current) {
  const part = turns[0].part;
  if (
    !Number.isInteger(part) ||
    part < 0 ||
    new Set(item.refs).size !== turns.length ||
    !doc.turns.some((t) => t.part === part && !item.refs.includes(t.id))
  )
    return null;
  const list = div("stack-tight");
  const update = h("p", { class: "tiny muted", role: "status" });
  const box = h(
    "details",
    "details more-quotes",
    h("summary", {}, "在同一文件找未引用的原话"),
    sub(
      "先找原引用没有的连续五字，再找含多组相同短词的发言。相似用词不能证明观点或因果，查找不会改变原回答。",
    ),
    update,
    list,
  );
  let generation = 0;
  box.addEventListener("toggle", async () => {
    const run = ++generation;
    list.replaceChildren();
    update.textContent = "";
    if (!box.open) return;
    const valid = () =>
      current() && box.open && box.isConnected && run === generation;
    const outdated = () => {
      list.replaceChildren();
      update.textContent = "引用或原话已更新，请重新打开回答。";
    };
    if (!valid()) {
      outdated();
      return;
    }
    update.textContent = "正在本机查找…";
    const results = await searchOtherTurns(
      item.text,
      turns,
      doc.turns,
      valid,
      () => new Promise((res) => setTimeout(res, 0)),
    );
    if (run !== generation || !box.open) return;
    if (!results || !valid()) {
      outdated();
      return;
    }
    const { matches, total, skipped } = results;
    update.textContent =
      (total
        ? "共 " +
          total +
          " 处，" +
          (total > 3 ? "仅列最匹配的三处。" : "请先核对说话人和上下文。")
        : "没有发现连续五字或足够的短词线索，同义改写仍需人工核对。") +
      (skipped ? " 已略过 " + skipped + " 段超长或不可用的发言。" : "");
    for (const { turn, points, start, end, pieces, kind } of matches) {
      const now = () =>
        valid() && S.byId.get(turn.id) === turn && turn.part === part;
      if (!now()) {
        outdated();
        return;
      }
      const label = (turn.speaker || "未标注发言人") + " · " + stamp(turn);
      const mark = h("mark", {}, points.slice(start, end).join(""));
      const preview = h(
        "p",
        "flow-text",
        start > 16 ? "…" : "",
        points.slice(Math.max(0, start - 16), start).join(""),
        mark,
        points.slice(end, end + 19).join(""),
        end + 19 < points.length ? "…" : "",
      );
      const open = btn(
        "对照这一段",
        () => {
          if (!now()) {
            outdated();
            return;
          }
          sentenceDialog(turn, item.refs, item.text, false, true);
        },
        "btn sm",
        "search",
        { "aria-label": "对照这一段，" + label },
      );
      list.append(
        div(
          "extra-passage",
          div("row wrap", badge("未引用", "gold"), h("strong", {}, label)),
          kind
            ? sub(
                kind +
                  " · 仅短词相似（" +
                  pieces.join("、") +
                  "）" +
                  (kind === "上一问" ? "。请区分提问和答复。" : "。"),
              )
            : null,
          preview,
          open,
        ),
      );
    }
  });
  return box;
}

export function isSourceExcerpt(result) {
  return ["speaker-evidence-1", "indexed-excerpts-1"].includes(
    result.generation,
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
  const doc = S.doc;
  const revision = doc.content_revision;
  const canReview =
    doc.turns.length >= 2 &&
    turns.length <= 5 &&
    Array.from(item.text).length <= 800 &&
    turns.every(
      (t) => t.part === turns[0].part && Array.from(t.text).length <= 1000,
    );
  const excerpt = isSourceExcerpt(result);
  const messages = turns.map((t) => {
    const offset = excerpt ? t.text.indexOf(item.text) : -1;
    if (offset < 0 || t.text.indexOf(item.text, offset + 1) !== -1)
      return h("p", {}, t.text);
    return h(
      "p",
      {},
      t.text.slice(0, offset),
      h("mark", {}, item.text),
      t.text.slice(offset + item.text.length),
    );
  });
  const onScreen = () =>
    S.doc === doc &&
    revision === doc.content_revision &&
    turns.every((t) => S.byId.get(t.id) === t);
  const index =
    canReview && turns.length > 1 && new Set(item.refs).size === turns.length
      ? locatePhrases(item, turns, messages, onScreen)
      : null;
  const box = h(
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
    index?.host,
    canReview && beyondQuotes(item, turns, doc, onScreen),
    turns.map((turn, i) =>
      h(
        "blockquote",
        {},
        h("strong", {}, (turn.speaker || "未标注发言人") + " · " + stamp(turn)),
        messages[i],
      ),
    ),
    !excerpt && turns.length === 1 && changes(turns[0].text, item.text),
    canReview &&
      btn(
        result.generation === "indexed-excerpts-1"
          ? "带入原话核对"
          : "带入本句核对",
        () => {
          if (onScreen()) sentenceDialog(turns[0], item.refs, item.text);
        },
        "plain link sm",
        "search",
      ),
    sub("此处展示当前原话。点击回答后的引用可查看上下文。"),
  );
  if (index)
    box.addEventListener("toggle", () => {
      if (box.open) index.prepare();
    });
  return box;
}
