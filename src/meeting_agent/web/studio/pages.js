import {
  S,
  h,
  row,
  div,
  span,
  group,
  label,
  choice,
  badge,
  sub,
  hint,
  btn,
  primary,
  buttons,
  modal,
  dialog,
  closeModal,
  select,
  stamp,
  gotoTab,
  fieldError,
} from "./ui.js";

function navigation(count, index, pick) {
  const selector = select(
    Array.from({ length: count }, (_, i) => [
      String(i),
      "第 " + (i + 1) + " 页 / " + count,
    ]),
    String(index),
    {
      "aria-label": "选择来源页",
      onchange: (e) => pick(Number(e.target.value)),
    },
  );
  return div(
    "page-actions",
    btn("上一页", () => pick(index - 1), "btn sm", "back", {
      disabled: index === 0,
    }),
    selector,
    btn("下一页", () => pick(index + 1), "btn sm", null, {
      disabled: index + 1 >= count,
    }),
  );
}

export function pageBadge(part) {
  if (!part.page_count) return null;
  return div(
    "pdf-notice",
    div(
      "row wrap",
      badge("PDF · " + part.page_count + " 页", "violet"),
      span("flow-text", part.name),
    ),
    sub(
      (part.layout === "lines" ? "按原行" : "按发言合并换行") +
        " · 略去 " +
        part.removed_lines +
        " 行页眉页脚" +
        (part.estimated_roles
          ? " · " + part.estimated_roles + " 处角色由排版推断"
          : ""),
    ),
    part.possible_document &&
      hint(
        "这份材料像年报或制度文件。请确认其中是需要整理的会议发言。",
        "alert",
      ),
    part.empty_pages.length > 0 &&
      hint(
        "以下页没有正文，已明确跳过。页码 " + part.empty_pages.join("、"),
        "alert",
      ),
    part.uncertain_pages.length > 0 &&
      hint(
        "可能有乱码。请核对第 " + part.uncertain_pages.join("、") + " 页。",
        "alert",
      ),
    part.edited_pages.length > 0 &&
      sub("导入前编辑过第 " + part.edited_pages.join("、") + " 页。"),
  );
}

export function editPages(file, done) {
  const parsed = JSON.parse(file.content);
  const pages = [...parsed.pages];
  let index = Math.max(
    0,
    pages.findIndex((s) => !s.trim() || s.includes("\ufffd")),
  );
  const title = div(
    "row wrap",
    badge(pages.length + " 页", "violet"),
    span("flow-text", file.name),
  );
  const layout = select(
    [
      ["paragraphs", "按发言合并换行"],
      ["lines", "保留逐行分段"],
    ],
    parsed.layout || "paragraphs",
    { "aria-label": "PDF 文字分段" },
  );
  const margin = choice("保留重复页眉与页码", parsed.keep_margins);
  const skip = choice("允许跳过无正文页，在预览列出页码", parsed.accept_empty);
  const container = div("page-editor");
  function draw() {
    const editor = h("textarea", {
      rows: 11,
      value: pages[index],
      "aria-label": "第 " + (index + 1) + " 页文字",
      oninput: (e) => {
        pages[index] = e.target.value;
      },
    });
    container.replaceChildren(
      navigation(pages.length, index, (n) => {
        index = n;
        draw();
      }),
      !pages[index].trim()
        ? hint(
            "本页没有可读取文字。可在下方补录，或明确允许跳过空页。",
            "alert",
          )
        : pages[index].includes("\ufffd")
          ? hint("本页可能有乱码，请检查。", "alert")
          : document.createDocumentFragment(),
      editor,
      div(
        "row wrap",
        btn(
          "撤销本页改动",
          () => {
            pages[index] = parsed.pages[index];
            draw();
          },
          "plain link sm",
        ),
        sub("换页会保留本次编辑。"),
      ),
    );
  }
  function save() {
    const edited = new Set(parsed.edited_pages || []);
    pages.forEach((text, i) => {
      if (text !== parsed.pages[i]) edited.add(i + 1);
    });
    const content = JSON.stringify({
      pages,
      layout: layout.value,
      keep_margins: margin.node.checked,
      accept_empty: skip.node.checked,
      edited_pages: [...edited].sort((a, b) => a - b),
    });
    if (new Blob([content]).size > 850000)
      return fieldError("提取文字超过 850 KB，请拆成多份。");
    done({ ...file, content });
  }
  modal(
    "核对 PDF 文字",
    title,
    sub(
      "这里是按页提取的文字，表格可能改变阅读顺序。只保存确认后的文字和页码，导入前改动会标记到相应页。",
    ),
    container,
    label("文字分段", layout),
    margin.view,
    skip.view,
    buttons(
      btn("返回导入", () => done(null)),
      primary("应用更改", save, "check"),
    ),
  );
  dialog.className = "wide pdf-modal";
  draw();
}

function pageLines(doc, part, page) {
  const range = doc.parts[part].pages.find((p) => p.page === page);
  if (!range) return [];
  return doc.turns
    .filter(
      (t) =>
        t.part === part && t.char_start < range.end && t.char_end > range.start,
    )
    .map((t) => {
      const from = Math.max(0, range.start - t.char_start);
      const to = Math.min(range.end, t.char_end) - t.char_start;
      return { id: t.id, text: Array.from(t.quote).slice(from, to).join("") };
    });
}

export function sourcePage(turn) {
  const doc = S.doc;
  const part = doc.parts[turn.part];
  if (!part?.page_count || !turn.page) return;
  const body = div("page-reader");
  function draw(index) {
    const list = pageLines(doc, turn.part, index + 1);
    body.replaceChildren(
      navigation(part.page_count, index, draw),
      group(
        part.edited_pages?.includes(index + 1) &&
          badge("本页导入前已编辑", "gold"),
        list.length
          ? div(
              "page-copy",
              list.map((t) =>
                h(
                  "p",
                  {
                    class:
                      "flow-text" + (turn.id === t.id ? " page-focus" : ""),
                  },
                  t.text,
                ),
              ),
            )
          : hint("本页没有正文，导入时已跳过。", "alert"),
      ),
      buttons(
        btn("关闭", closeModal),
        list.length > 0 &&
          primary(
            "定位到逐字稿",
            () => {
              const target = list.find((t) => t.id === turn.id) || list[0];
              closeModal();
              gotoTab("transcript", target.id);
            },
            "align",
          ),
      ),
    );
    const view = body.querySelector(".page-copy");
    const focus = body.querySelector(".page-focus");
    if (view && focus)
      view.scrollTop +=
        focus.getBoundingClientRect().top -
        view.getBoundingClientRect().top -
        8;
  }
  modal(
    "来源页文字",
    row(badge(stamp(turn), "violet"), span("flow-text", part.name)),
    sub(
      "显示确认导入时的文字，保留当时的页码。原 PDF 和后续发言校正不在这里。",
    ),
    body,
  );
  dialog.className = "wide pdf-modal";
  draw(turn.page - 1);
}
