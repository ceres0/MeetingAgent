import {
  S,
  h,
  div,
  span,
  badge,
  sub,
  group,
  btn,
  icon,
  buttons,
  dialog,
  modal,
  closeModal,
  select,
  input,
  gotoTab,
  hint,
} from "./ui.js";

export function headingChoice(part, offer, toggle) {
  const info = part.speaker_md || offer;
  if (!info) return null;
  const chosen = !!part.speaker_md;
  return div(
    "pdf-notice",
    div(
      "row wrap",
      badge(chosen ? "按标题分段" : "可能是发言标题", "violet"),
      span("flow-text", part.name),
    ),
    sub(
      info.labels +
        " 个三级标题 · " +
        info.distinct +
        " 种称呼 · " +
        info.bound +
        " 行可关联",
    ),
    chosen
      ? sub(
          "标题、旁注和代码留在本机来源中，不当作发言或交给模型。分组按文档中的称呼，身份仍需核对。",
        )
      : sub(
          "姓名与发言分行时，可把每处标题下的多段内容归到同一个称呼。先查看分段结果再确定。",
        ),
    chosen &&
      info.unbound > 0 &&
      hint(
        info.unbound + " 行没有可确认的发言标题，姓名留空。可在逐字稿校正。",
        "alert",
      ),
    chosen &&
      info.decision_lines > 0 &&
      sub(
        "另有 " + info.decision_lines + " 行来自原稿决议栏目，不作为发言人。",
      ),
    btn(
      chosen ? "改回普通文本" : "按标题预览发言",
      () => toggle(chosen ? "text" : "speaker_md"),
      "btn sm",
      chosen ? "back" : "user",
    ),
  );
}

export function headingStrip(doc) {
  const parts = doc.parts
    .map((p, id) => ({ ...p, id }))
    .filter((p) => p.speaker_md);
  if (!parts.length) return null;
  return group(
    ...parts.map((p) => {
      const m = p.speaker_md;
      const title =
        (doc.parts.length > 1 ? "文件 " + (p.id + 1) + " · " : "") +
        m.bound +
        " 行已关联 · " +
        m.distinct +
        " 种称呼" +
        (m.asides + m.code > 0
          ? " · " + (m.asides + m.code) + " 处旁注或代码"
          : "");
      return div(
        "word-strip heading-strip",
        icon("file", 17),
        span("flow-text", title),
        btn(
          "核对发言来源",
          () => sourceLines(doc.turns.find((t) => t.part === p.id)),
          "plain link sm",
          "right",
          {
            "aria-label":
              parts.length > 1
                ? "核对文件 " + (p.id + 1) + " 的发言来源"
                : "核对发言来源",
          },
        ),
      );
    }),
  );
}

function lines(doc, part) {
  const rows = new Map();
  for (const t of doc.source_context || [])
    if (t.part === part) rows.set(t.line, t);
  for (const t of doc.turns) {
    if (t.part !== part || !t.source_line) continue;
    if (!rows.has(t.source_line))
      rows.set(t.source_line, {
        kind: "speech",
        line: t.source_line,
        text: "",
        first: t.id,
        from: t.heading_line || t.decision_line,
        speaker: t.original_speaker,
      });
    const block = rows.get(t.source_line);
    block.text += t.quote;
    if (t.edited) block.edited = true;
  }
  return rows;
}

const kind = {
  label: "标题",
  section: "栏目",
  code: "代码",
  aside: "旁注",
  speech: "正文",
};
export function sourceLines(t) {
  if (!t?.source_line) return;
  const doc = S.doc;
  const part = doc.parts[t.part];
  const byLine = lines(doc, t.part);
  const all = Array.from(byLine.values()).sort((a, b) => a.line - b.line);
  const pane = div("page-reader");
  const size = 12;
  const query = input("", {
    type: "search",
    maxlength: 140,
    placeholder: "在这一份原文中查找",
    "aria-label": "搜索来源文字",
  });
  const scope = select(
    [
      ["all", "全部原文"],
      ["other", "旁注与代码"],
      ["missing", "未关联正文"],
      ["heads", "标题和栏目"],
    ],
    "all",
    { "aria-label": "选择行类型" },
  );
  let focus = t.source_line;
  const card = (item) => {
    const parent = byLine.get(item.from);
    return h(
      "section",
      { class: "md-row" + (focus === item.line ? " md-selected" : "") },
      div(
        "row wrap",
        badge("第 " + item.line + " 行", item.line === focus ? "violet" : ""),
        span("muted tiny", kind[item.kind]),
        item.edited && badge("已校正", "gold"),
        parent &&
          btn(
            "来自第 " + parent.line + " 行",
            () => locate(parent.line),
            "plain link sm",
          ),
        item.first &&
          btn(
            "定位到逐字稿",
            () => {
              closeModal();
              gotoTab(
                "transcript",
                item.line === t.source_line ? t.id : item.first,
              );
            },
            "plain link sm",
            "align",
          ),
      ),
      h("p", "word-body", item.text),
    );
  };
  function draw(start, showTarget = false) {
    const term = query.value.trim().toLowerCase();
    const rows = all.filter(
      (v) =>
        (scope.value === "all" ||
          (scope.value === "other" && ["code", "aside"].includes(v.kind)) ||
          (scope.value === "missing" && v.kind === "speech" && !v.from) ||
          (scope.value === "heads" && ["section", "label"].includes(v.kind))) &&
        (!term || v.text.toLowerCase().includes(term)),
    );
    const index = showTarget
      ? Math.max(
          0,
          rows.findIndex((v) => v.line === focus),
        )
      : 0;
    const a = showTarget ? Math.floor(index / size) * size : start;
    const end = Math.min(a + size, rows.length);
    pane.replaceChildren(
      div(
        "word-controls",
        btn("上一组", () => draw(a - size), "btn sm", "back", { disabled: !a }),
        h(
          "span",
          { role: "status", class: "muted tiny" },
          rows.length
            ? a + 1 + "–" + end + " / " + rows.length + " 处"
            : "未找到对应内容",
        ),
        btn("下一组", () => draw(a + size), "btn sm", "next", {
          disabled: end >= rows.length,
        }),
      ),
      ...(rows.length
        ? [
            h(
              "div",
              {
                tabindex: 0,
                role: "region",
                "aria-label": "Markdown 来源文字",
                class: "word-pane md-lines",
              },
              rows.slice(a, end).map(card),
            ),
          ]
        : []),
    );
    if (showTarget) {
      const box = pane.querySelector(".word-pane");
      const row = pane.querySelector(".md-selected");
      if (row)
        box.scrollTop +=
          row.getBoundingClientRect().top - box.getBoundingClientRect().top - 8;
    }
  }
  function locate(line) {
    focus = line;
    query.value = "";
    scope.value = "all";
    draw(0, true);
  }
  scope.onchange = query.oninput = () => draw(0);
  const label = byLine.get(t.heading_line || t.decision_line);
  modal(
    "发言来源",
    div(
      "row wrap",
      badge("文件 " + (t.part + 1), "violet"),
      span("flow-text", part.name),
    ),
    sub("显示导入时的原文，空行只计行号。标题、旁注和代码仅供本机核对。"),
    label &&
      div(
        "pdf-notice",
        span("word-body", label.text),
        div(
          "row wrap",
          btn("查看标题行", () => locate(label.line), "plain link sm", "file"),
          btn(
            "回到引用行",
            () => locate(t.source_line),
            "plain link sm",
            "align",
          ),
        ),
      ),
    div("word-search", query, scope),
    pane,
    buttons(btn("返回会议", closeModal)),
  );
  dialog.className = "wide pdf-modal word-modal";
  draw(0, true);
}
