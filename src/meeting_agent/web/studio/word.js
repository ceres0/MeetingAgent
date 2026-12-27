import {
  S,
  icon,
  titleRow,
  h,
  div,
  row,
  span,
  sub,
  group,
  badge,
  primary,
  buttons,
  btn,
  hint,
  input,
  choice,
  modal,
  dialog,
  closeModal,
  gotoTab,
  wordPlace,
  select,
  api,
  fieldError,
} from "./ui.js";

export const hasWord = (doc) => doc.parts.some((part) => part.word);
export function wordCount(doc) {
  if (!doc.parts.every((p) => p.word))
    return doc.turns.length + (hasWord(doc) ? " 段内容" : " 段发言");
  const paragraphs = doc.parts.reduce((n, p) => n + p.word.paragraphs, 0);
  const rows = doc.parts.reduce((n, p) => n + p.word.rows, 0);
  return [
    paragraphs ? paragraphs + " 段正文" : null,
    rows ? rows + " 行表格" : null,
  ]
    .filter(Boolean)
    .join(" · ");
}
const omissions = {
  numbering: "自动列表编号",
  visuals: "图片、图表或文本框",
  hidden: "隐藏文字",
  revisions: "修订中已删除的内容",
  links: "超链接目标",
  fields: "域指令",
  other: "脚注、附件或特殊对象",
};

function notes(meta) {
  const skipped = meta.warnings.map((k) => omissions[k]).filter(Boolean);
  return [
    meta.warnings.includes("short_link") &&
      hint(
        "正文很短，可能只有录制链接。这里只读到了文档文字，未获取链接中的会议或音视频。",
        "alert",
      ),
    skipped.length > 0 && sub("未读取" + skipped.join("、") + "。"),
    meta.merged_tables.length > 0 &&
      sub("表格含合并或不齐的单元格。格号按本行实际顺序计，不重复填充。"),
  ];
}

export function wordBadge(part) {
  const w = part.word;
  if (!w) return null;
  return div(
    "pdf-notice",
    div(
      "row wrap",
      badge("Word · " + w.paragraphs + " 段正文", "violet"),
      w.tables > 0 &&
        badge(
          w.tables + " 张表 · " + w.rows + " 行 · " + w.cells + " 个非空单元格",
        ),
      span("flow-text", part.name),
    ),
    w.headings > 0 &&
      sub(
        "已按 " +
          w.headings +
          " 处姓名和时间分段。请核对下方姓名及转写，表格单独保留。",
      ),
    notes(w),
  );
}

function blockCard(block, selected) {
  return h(
    "section",
    "word-block",
    h("h3", "word-label", wordPlace(block)),
    block.paragraph
      ? h("p", "word-body", block.text)
      : h(
          "dl",
          "word-cells",
          block.cells.map((cell, i) => [
            h("dt", {}, "第 " + (i + 1) + " 格"),
            h(
              "dd",
              "word-body" + (i + 1 === selected ? " word-selected" : ""),
              cell || span("muted", "空白"),
            ),
          ]),
        ),
  );
}

export function reviewWord(file, done) {
  const data = JSON.parse(file.content);
  const n = 10;
  const search = input("", {
    type: "search",
    placeholder: "查找正文或表格里的文字",
    "aria-label": "查找 Word 正文",
    maxlength: 160,
  });
  const choices = [
    ["all", "全部正文"],
    ["paragraph", "仅看段落"],
  ];
  const tables = new Set(data.blocks.map((b) => b.table).filter(Boolean));
  for (const t of tables) choices.push([String(t), "表 " + t]);
  const scope = select(choices, "all", { "aria-label": "选择正文范围" });
  const timed = choice("按段首的姓名和录音时间识别发言", data.timed_headings);
  const reader = div("page-reader");
  const render = (index) => {
    const term = search.value.trim().toLowerCase();
    const rows = data.blocks.filter(
      (b) =>
        (scope.value === "all" ||
          (scope.value === "paragraph"
            ? b.paragraph
            : String(b.table) === scope.value)) &&
        (!term ||
          (b.cells || [b.text]).some((v) => v.toLowerCase().includes(term))),
    );
    reader.replaceChildren(
      div(
        "word-controls",
        btn("上一组", () => render(index - n), "btn sm", "back", {
          disabled: index === 0,
        }),
        h(
          "span",
          { role: "status", class: "muted tiny" },
          rows.length
            ? index +
                1 +
                "–" +
                Math.min(index + n, rows.length) +
                " / " +
                rows.length +
                " 处"
            : "未找到相符文字",
        ),
        btn("下一组", () => render(index + n), "btn sm", "next", {
          disabled: index + n >= rows.length,
        }),
      ),
      rows.length > 0 &&
        h(
          "div",
          {
            tabindex: 0,
            class: "word-pane",
            role: "region",
            "aria-label": "提取的 Word 文字",
          },
          rows.slice(index, index + n).map((b) => blockCard(b)),
        ),
    );
  };
  scope.onchange = search.oninput = () => render(0);
  const apply = async () => {
    const revised = {
      ...file,
      content: JSON.stringify({ ...data, timed_headings: timed.node.checked }),
    };
    if (timed.node.checked) {
      const response = await api("/imports/preview", { parts: [revised] });
      if (!dialog.open || !reader.isConnected) return;
      if (!response.parts[0].word?.headings)
        return fieldError("当前正文没有可定位的录音时间。");
    }
    done(revised);
  };
  modal(
    "核对 Word 正文",
    div(
      "row wrap",
      badge(data.blocks.length + " 处", "violet"),
      span("flow-text", file.name),
    ),
    sub(
      "按正文和表格顺序显示，跳过空白。段号含空段，表格另计。原文件、批注、页眉及页脚均不保存。",
    ),
    notes(data),
    div("word-search", search, tables.size > 0 && scope),
    reader,
    group(
      timed.view,
      sub(
        "仅适用于转写稿。至少两处顺序时间，如“林悦 0:03”或“林悦 00:01:28”。日期和时钟请保留为文字。",
      ),
    ),
    buttons(
      btn("返回", () => done()),
      primary("使用此设置", apply, "check"),
    ),
  );
  dialog.className = "wide pdf-modal word-modal";
  render(0);
}

// Reassemble the original, pre-correction source from adjacent citation windows.
// Do not use corrected text here or store a second copy of a table in local state.
function sourceGroups(doc, part) {
  const groups = [];
  let current = null,
    previous = null;
  for (const turn of doc.turns) {
    if (turn.part !== part || !turn.word) continue;
    const loc = turn.word;
    const key = loc.paragraph ? "p" + loc.paragraph : loc.table + "." + loc.row;
    if (!current || current.key !== key) {
      current = {
        key,
        paragraph: loc.paragraph,
        table: loc.table,
        row: loc.row,
        cells: [],
        text: "",
        turns: [],
      };
      groups.push(current);
      previous = null;
    }
    const cell = loc.cell;
    const next =
      (previous &&
      previous.word.cell === cell &&
      turn.char_start > previous.char_end
        ? "\n"
        : "") + turn.quote;
    if (cell) {
      while (current.cells.length < cell) current.cells.push("");
      current.cells[cell - 1] += next;
    } else current.text += next;
    current.turns.push(turn);
    previous = turn;
  }
  return groups;
}

export function sourceWord(turn) {
  const doc = S.doc;
  const part = doc.parts[turn.part];
  if (!part?.word || !turn.word) return;
  const list = sourceGroups(doc, turn.part);
  const first = list.findIndex((block) => block.turns.includes(turn));
  if (first === -1) return;
  const panel = div("page-reader");
  function show(index) {
    const block = list[index];
    const ref = first === index ? turn : block.turns[0];
    const selected = ref.word.cell;
    const pane = h(
      "div",
      {
        class: "word-pane",
        tabindex: 0,
        role: "region",
        "aria-label": "Word 导入原文",
      },
      blockCard(block, selected),
    );
    panel.replaceChildren(
      div(
        "word-controls",
        btn("上一处", () => show(index - 1), "btn sm", "back", {
          disabled: index === 0,
        }),
        h(
          "span",
          { role: "status", class: "muted tiny" },
          index + 1 + " / " + list.length,
        ),
        btn("下一处", () => show(index + 1), "btn sm", "next", {
          disabled: index + 1 >= list.length,
        }),
      ),
      pane,
      group(
        ref.word.heading
          ? sub("发言时间和姓名取自第 " + ref.word.heading + " 段的标题。")
          : null,
        block.turns.some((t) => t.edited)
          ? sub("这段文字已有校正。上方仍显示导入原文。")
          : null,
      ),
      buttons(
        btn("返回会议", closeModal),
        primary(
          "定位到逐字稿",
          () => {
            closeModal();
            gotoTab("transcript", ref.id);
          },
          "align",
        ),
      ),
    );
    const focus = pane.querySelector(".word-selected");
    if (focus)
      pane.scrollTop = Math.max(
        0,
        focus.getBoundingClientRect().top -
          pane.getBoundingClientRect().top -
          24,
      );
  }
  modal(
    "Word 来源文字",
    row(
      badge("文件 " + (turn.part + 1), "violet"),
      span("flow-text", part.name),
    ),
    sub("显示导入时的段落或整行。格号按本行单元格的实际顺序计。"),
    panel,
  );
  dialog.className = "wide pdf-modal word-modal";
  show(first);
}

function rowText(refs) {
  let last = null;
  return refs
    .map((id) => {
      const t = S.byId.get(id);
      const start = last != null && last < t.char_start ? "\n" : "";
      last = t.char_end;
      return start + (t.edited ? t.text : t.quote);
    })
    .join("")
    .trim();
}

export function wordBoard(doc, citations) {
  if (!doc.word_pairs?.length) return null;
  const scope = doc.meeting_id + ":" + doc.content_revision;
  if (S.wordView?.scope !== scope)
    S.wordView = {
      scope,
      query: "",
      filter: "all",
      start: 0,
      expanded: new Set(),
    };
  const view = S.wordView;
  const items = doc.word_pairs.map((p) => ({
    ...p,
    question: rowText(p.prompt_refs),
    answer: rowText(p.refs),
    first: S.byId.get(p.prompt_refs[0]),
  }));
  const text = input(view.query, {
    type: "search",
    "aria-label": "查找表格问答",
    placeholder: "在提问和答复中查找",
    maxlength: 160,
  });
  const filter = select(
    [
      ["all", "全部 " + items.length + " 条"],
      ["answered", "有答复文字"],
      ["missing", "待补答复"],
    ],
    view.filter,
    { "aria-label": "筛选表格问答" },
  );
  const pane = div("agenda-list");
  const nav = div("word-controls");
  const size = 5;
  function card(item) {
    const { first } = item;
    const detail = div("agenda-detail");
    const box = h(
      "details",
      "agenda-item",
      h(
        "summary",
        "agenda-title",
        badge("第 " + first.word.row + " 行", "violet"),
        span(
          "flow-text",
          item.question.length <= 92
            ? item.question
            : item.question.slice(0, 90) + "…",
        ),
        div(
          "row",
          item.has_text ? badge("有答复", "sea") : badge("待补", "gold"),
        ),
        icon("down", 15),
      ),
      detail,
    );
    const expand = () => {
      if (box.open) view.expanded.add(first.id);
      else view.expanded.delete(first.id);
      if (!box.open || detail.hasChildNodes()) return;
      const source =
        doc.parts.length > 1 ? "文件 " + (first.part + 1) + " · " : "";
      detail.append(
        div(
          "row wrap",
          span(
            "muted",
            source +
              "表 " +
              first.word.table +
              " · 第 " +
              first.word.row +
              " 行",
          ),
          btn(
            "查看整行原文",
            () => sourceWord(S.byId.get(item.refs[0]) || first),
            "plain link sm",
            "file",
          ),
        ),
        h("h4", {}, "原提问"),
        h(
          "p",
          "word-body",
          item.question,
          " ",
          citations(item.prompt_refs.slice(0, 3), true),
        ),
        h("h4", {}, "同一行答复"),
        h(
          "p",
          "word-body",
          item.answer || "这一格没有文字。",
          " ",
          citations(item.refs.slice(0, 5), true),
        ),
        [...item.refs, ...item.prompt_refs].some((id) => S.byId.get(id).edited)
          ? sub("本行含人工校正，可查看整行原文。")
          : "",
      );
    };
    box.ontoggle = expand;
    if (view.expanded.has(first.id)) {
      box.open = true;
      expand();
    }
    return box;
  }
  function update(index) {
    view.query = text.value;
    view.filter = filter.value;
    const term = text.value.trim().toLowerCase();
    const found = items.filter(
      (v) =>
        (filter.value === "all" ||
          (filter.value === "answered") === v.has_text) &&
        (!term ||
          v.question.toLowerCase().includes(term) ||
          v.answer.toLowerCase().includes(term)),
    );
    view.start = index >= found.length ? 0 : Math.max(index, 0);
    const start = view.start;
    const end = Math.min(found.length, start + size);
    pane.replaceChildren(
      ...(found.length
        ? found.slice(start, end).map(card)
        : [sub("没有相符的问答，请更换关键词或筛选条件。")]),
    );
    nav.hidden = found.length <= size;
    nav.replaceChildren(
      btn("上一组", () => update(start - size), "btn sm", "back", {
        disabled: !start,
      }),
      h(
        "span",
        { role: "status", class: "muted" },
        start + 1 + "–" + end + " / " + found.length + " 条",
      ),
      btn("下一组", () => update(start + size), "btn sm", "next", {
        disabled: end === found.length,
      }),
    );
  }
  text.oninput = filter.onchange = () => update(0);
  update(view.start);
  return h(
    "section",
    { "aria-label": "表格问答", class: "agenda-board word-board" },
    titleRow("表格问答", badge(items.length + " 条", "violet"), "chat"),
    sub("按原表中的问题和答复列配对。答复可能附带条件，仍需核对后续安排。"),
    div("agenda-tools", text, filter),
    pane,
    nav,
  );
}
