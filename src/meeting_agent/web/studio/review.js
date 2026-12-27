import {
  S,
  uid,
  h,
  div,
  row,
  span,
  group,
  icon,
  label,
  input,
  select,
  sub,
  btn,
  ib,
  primary,
  closeModal,
  buttons,
  modal,
  dialog,
  api,
  toast,
  path,
  isSample,
  hint,
  badge,
  fieldError,
  spacer,
  version,
  day,
  stamp,
  gotoTab,
  saveFile,
  scrollToTurn,
  copy,
  choice,
  paint,
  avatar,
  empty,
  titleRow,
} from "./ui.js";
import { samplePrompt } from "./intake.js";
import { canGroup, speakerPicker, groupHistory } from "./speakers.js";
import { listening } from "./timeline.js";
import { returnSearch, locatedText } from "./archive.js";
import { returnInquiry } from "./inquiry.js";
import { returnBrief } from "./brief.js";
import { earlierReturn } from "./backlog.js";
import { termPicker, termHistory } from "./terms.js";
import { sourcePage } from "./pages.js";
import { sourceWord, hasWord } from "./word.js";
import { sourceLines } from "./source-lines.js";
import { citations, cloud, evidence, claimNotice } from "./assistant.js";
import { prepareTasks } from "./tasks.js";

const categories = {
  aligned: "表述相符",
  conflict: "字段不一致",
  changed: "后文有调整",
  condition: "遗漏条件",
  tentative: "提议或未决",
  unsupported: "依据不足",
  review: "待核对语义",
};
const kinds = {
  alias: "批量改名",
  text: "发言校正",
  speaker: "发言人调整",
  speakers: "多段标注",
  undo_speakers: "撤销多段标注",
  terms: "逐处校词",
  undo_terms: "撤销校词",
  word_section: "调整文档问答",
  cue_review: "复核会后线索",
  bookmark: "标记发言",
  memo: "会后笔记",
  context: "会议信息",
};
export async function correct(kind, target, value, request = uid()) {
  if (isSample()) return samplePrompt();
  const doc = S.doc;
  const change = {
    ...version(doc),
    kind,
    target,
    value,
    idempotency_key: request,
  };
  const result = await api(path("/corrections"), change);
  if (doc !== S.doc) return;
  if (result.revision !== doc.revision + 1)
    throw Error("会议已变化，请重新打开后再试。");
  const fresh = await api(path());
  if (doc !== S.doc) return;
  const changed = doc.content_revision !== fresh.content_revision;
  let restoredFocus;
  if (changed) {
    S.chapterStart = null;
    S.messages = [];
    S.answerRefs = S.answerReturn = S.literalFocus = null;
    if (["terms", "undo_terms"].includes(kind)) {
      S.transcriptPage = 0;
      S.transcriptFilter = "";
      if (S.tab === "transcript") {
        const item = fresh.changes.find((e) => e.revision === result.revision);
        if (item) {
          restoredFocus = JSON.parse(item.value).selected[0]?.ref;
          S.bookmarks = false;
          S.speaker = "";
          S.focus = restoredFocus;
        }
      }
    }
    S.mode = "local";
    S.activeJob = null;
    S.localChecks.delete(doc.meeting_id);
    S.reviewFilter = "all";
  }
  if (kind === "memo") S.notes.delete(doc.meeting_id);
  if (changed)
    S.questions.set(doc.meeting_id + ":" + fresh.content_revision, S.messages);
  delete doc.word_pairs;
  delete doc.inactive_word_pairs;
  Object.assign(doc, fresh);
  if (kind === "context") {
    const item = S.meetings.find((m) => m.meeting_id === doc.meeting_id);
    if (item) {
      item.title = doc.title;
      item.meeting_date = doc.meeting_date;
    }
    for (const task of S.tasks)
      if (task.meeting_id === doc.meeting_id) task.meeting_title = doc.title;
    document.title = doc.title + " · 会迹";
  }
  S.byId = new Map(doc.turns.map((t) => [t.id, t]));
  closeModal();
  paint();
  if (restoredFocus) scrollToTurn(restoredFocus);
  toast(
    kind === "bookmark"
      ? value
        ? "发言已标记"
        : "已取消标记"
      : "已保存第 " + result.revision + " 版",
  );
}
export function editContext() {
  if (isSample()) return samplePrompt();
  const doc = S.doc;
  const title = input(doc.title, { maxlength: 200, autofocus: true });
  const when = input(doc.meeting_date || "", { type: "date" });
  const zone = input(
    doc.meeting_timezone ||
      Intl.DateTimeFormat().resolvedOptions().timeZone ||
      "Asia/Shanghai",
  );
  const save = async () => {
    if (!title.value.trim()) return fieldError("请填写会议标题。");
    return correct(
      "context",
      "meeting",
      JSON.stringify({
        title: title.value.trim(),
        meeting_date: when.value || null,
        meeting_timezone: zone.value.trim() || null,
      }),
    );
  };
  modal(
    "编辑会议信息",
    label("会议标题", title),
    div("form-grid", label("会议日期", when), label("时区", zone)),
    hint(
      "补充日期和时区后，会重新计算“明天”等相对期限。已确认的任务与原始导入记录不变。",
    ),
    sub("校正只应用于会迹工作台。原版接口和已创建的共享链接保留导入时的信息。"),
    buttons(
      btn(
        "恢复导入值",
        () => {
          title.value = doc.imported.title;
          when.value = doc.imported.meeting_date || "";
          zone.value = doc.imported.meeting_timezone || "";
        },
        "plain link sm",
      ),
      spacer(),
      btn("取消", closeModal),
      primary("保存信息", save, "check"),
    ),
  );
}
function editTurn(turn) {
  if (isSample()) return samplePrompt();
  const text = h("textarea", {
    rows: 6,
    maxlength: 2000,
    value: turn.text,
    autofocus: true,
  });
  modal(
    "校正发言",
    row(
      avatar(turn.speaker, "small"),
      turn.speaker || "未标注",
      badge(stamp(turn)),
    ),
    listening(turn),
    label("发言内容", text),
    h(
      "details",
      "details",
      h("summary", {}, "查看未经校正的原话"),
      sub(turn.quote),
    ),
    hint(
      "保留原话与历史版本。将更新本地摘录，旧模型结果和核对结果会退出当前版本。已确认任务不变。",
    ),
    buttons(
      turn.text !== turn.original_text &&
        btn("恢复原话", () => (text.value = turn.original_text), "plain link"),
      spacer(),
      btn("取消", closeModal),
      primary(
        "保存校正",
        () => {
          if (!text.value.trim()) return fieldError("请输入发言内容。");
          if (turn.text === text.value.trim()) return closeModal();
          return correct(
            "text",
            turn.id,
            text.value.trim() === turn.original_text ? "" : text.value.trim(),
          );
        },
        "check",
      ),
    ),
  );
}
function rename(turn) {
  if (isSample()) return samplePrompt();
  const name = input(turn.speaker || "", { maxlength: 100, autofocus: true });
  const total = S.doc.turns.filter(
    (t) => t.original_speaker === turn.original_speaker,
  ).length;
  const range = select(
    [
      ["speaker", "仅这一段"],
      ...(turn.original_speaker
        ? [
            [
              "alias",
              "全部「" + turn.original_speaker + "」发言（" + total + " 段）",
            ],
          ]
        : []),
    ],
    turn.original_speaker && total > 1 ? "alias" : "speaker",
  );
  modal(
    "调整发言人",
    label("显示名称", name, "留空可清除该范围的改名。"),
    label("应用范围", range),
    canGroup(turn) &&
      btn(
        "同时标注其他段",
        () => speakerPicker(turn, name.value, correct),
        "btn",
        "people",
      ),
    hint("逐段设置优先于批量改名。已确认任务的负责人不会自动改变。"),
    buttons(
      btn("取消", closeModal),
      primary(
        "保存姓名",
        () =>
          correct(
            range.value,
            range.value === "alias" ? turn.original_speaker : turn.id,
            name.value,
          ),
        "check",
      ),
    ),
  );
}
export function transcript() {
  const doc = S.doc;
  const query = input(S.transcriptFilter || "", {
    type: "search",
    placeholder: "查找发言内容",
    "aria-label": "查找发言内容",
  });
  const speaker = select(
    [
      ["", "所有发言人"],
      ...Object.keys(doc.speakers).map((name) => [name, name]),
    ],
    S.speaker || "",
    { "aria-label": "按发言人筛选" },
  );
  const bookmarks = choice("仅标记", Boolean(S.bookmarks), () => update());
  const chapters = doc.chapters || [];
  const starts = new Map(chapters.map((c) => [c.first, c]));
  const jump = chapters.length
    ? select(
        [
          ["", "跳到章节…"],
          ...chapters.map((c) => [
            c.first,
            "第 " +
              c.number +
              " 节 · " +
              stamp(S.byId.get(c.first)) +
              " · " +
              (c.title || c.excerpt).slice(0, 44),
          ]),
        ],
        "",
        {
          "aria-label": "跳到章节",
          onchange: (e) => {
            if (e.target.value) gotoTab("transcript", e.target.value);
          },
        },
      )
    : null;
  const list = div("transcript-list"),
    summary = span("muted tiny"),
    pages = div("pagination");
  let page = S.transcriptPage || 0;
  function update(reset = true) {
    if (reset) page = 0;
    const term = query.value.trim().toLowerCase();
    S.transcriptFilter = query.value.trim();
    S.bookmarks = bookmarks.node.checked;
    S.speaker = speaker.value;
    const turns = doc.turns.filter(
      (t) =>
        (!S.speaker || t.speaker === S.speaker) &&
        (!S.bookmarks || t.bookmark) &&
        (!term ||
          t.text.toLowerCase().includes(term) ||
          t.speaker?.toLowerCase().includes(term)),
    );
    const selected = turns.findIndex((t) => t.id === S.focus);
    if (!reset && selected !== -1) page = Math.floor(selected / 80);
    const last = Math.max(0, Math.ceil(turns.length / 80) - 1);
    page = Math.min(last, page);
    S.transcriptPage = page;
    summary.textContent = turns.length + (hasWord(doc) ? " 段内容" : " 段发言");
    pages.replaceChildren();
    if (last > 0)
      pages.append(
        btn(
          "上一页",
          () => {
            page--;
            S.focus = null;
            update(false);
            list.scrollIntoView();
          },
          "btn sm",
          null,
          { disabled: page === 0 },
        ),
        span("muted", page + 1 + " / " + (last + 1)),
        btn(
          "下一页",
          () => {
            page++;
            S.focus = null;
            update(false);
            list.scrollIntoView();
          },
          "btn sm",
          null,
          { disabled: page === last },
        ),
      );
    const rows = turns.slice(page * 80, page * 80 + 80).map((t) => {
      const name = t.speaker || "未标注";
      const caption = btn(
        [avatar(t.speaker), h("strong", {}, name), icon("down", 13)],
        () => rename(t),
        "speaker-name",
        null,
        { title: "调整发言人" },
      );
      const mark = btn(
        icon("bookmark", 16, t.bookmark),
        () => correct("bookmark", t.id, t.bookmark ? "" : "1"),
        "icon-btn " + (t.bookmark ? "link" : ""),
        null,
        {
          "aria-label": t.bookmark ? "取消标记" : "标记发言",
          title: t.bookmark ? "取消标记" : "标记发言",
        },
      );
      return h(
        "article",
        {
          id: "turn-" + t.id,
          class: "transcript-item " + (t.id === S.focus ? "selected" : ""),
        },
        starts.has(t.id) &&
          div(
            "chapter-divider",
            badge("第 " + starts.get(t.id).number + " 节", "violet"),
            span(
              "ellipsis",
              starts.get(t.id).title || starts.get(t.id).excerpt,
            ),
          ),
        div(
          "turn-meta",
          caption,
          btn(
            stamp(t),
            () => {
              if (t.source_line) sourceLines(t);
              else if (t.word) sourceWord(t);
              else if (t.page) sourcePage(t);
              else S.seek?.(t.id);
            },
            "plain link code",
            null,
            t.page || t.word || t.source_line
              ? {
                  "aria-label":
                    "打开来源文件 " + (t.part + 1) + " 的" + stamp(t),
                  title: t.source_line
                    ? "核对标题与原文行"
                    : t.word
                      ? "回看 Word 原文"
                      : "回看来源页文字",
                }
              : {},
          ),
          doc.parts.length > 1 && badge("文件 " + (t.part + 1)),
          t.edited && badge("已校正", "gold"),
          spacer(),
          mark,
          ib("edit", "校正发言", () => editTurn(t), "", 16),
          ib(
            "plus",
            "从发言补充任务",
            () =>
              prepareTasks([
                { refs: [t.id], text: t.text.slice(0, 200), owner: null },
              ]),
            "",
            16,
          ),
        ),
        h("p", "turn-text", locatedText(t)),
        returnSearch(doc, t),
        returnBrief(doc, t),
        returnInquiry(doc, t),
        earlierReturn(doc, t),
        t.edited &&
          h(
            "details",
            "details turn-original",
            h("summary", {}, "原始发言"),
            sub(t.quote),
          ),
      );
    });
    list.replaceChildren(...rows);
    if (!rows.length)
      list.append(
        empty(
          "没有找到匹配的发言",
          "可以切换发言人或清空搜索内容。",
          btn(
            "清空筛选",
            () => {
              query.value = "";
              speaker.value = "";
              bookmarks.node.checked = false;
              update();
            },
            "btn sm",
          ),
          "search",
        ),
      );
  }
  query.oninput = () => update();
  speaker.onchange = () => update();
  update(false);
  return group(
    jump && div("chapter-jump", icon("align", 16), jump),
    div("transcript-tools", query, speaker, bookmarks.view),
    div(
      "row wrap",
      summary,
      spacer(),
      span("muted tiny", "点击姓名可调整发言人"),
      btn(
        "逐处校词",
        () =>
          isSample() ? samplePrompt() : termPicker(query.value.trim(), correct),
        "btn sm",
        "edit",
      ),
    ),

    list,
    pages,
  );
}
export function history() {
  const doc = S.doc;
  modal(
    "版本记录",
    hint("原始转写始终保留。人工校正只修改工作台中展示和分析的内容。"),
    [...doc.changes]
      .reverse()
      .map((edit) =>
        div(
          "small-card",
          row(
            badge("v" + edit.revision),
            h("strong", {}, kinds[edit.kind]),
            span(
              "muted",
              edit.target === "meeting"
                ? ""
                : ["undo_speakers", "undo_terms"].includes(edit.kind)
                  ? "v" + edit.target
                  : edit.target,
            ),
            spacer(),
            day(edit.created_at),
          ),
          ["speakers", "undo_speakers"].includes(edit.kind)
            ? groupHistory(edit, correct, history)
            : ["terms", "undo_terms"].includes(edit.kind)
              ? termHistory(edit, correct, history)
              : edit.kind === "cue_review"
                ? sub(
                    "第 " +
                      edit.target.slice(1) +
                      " 段 · " +
                      (edit.value === "later" ? "暂不跟进" : "恢复线索"),
                  )
                : edit.kind === "word_section"
                  ? sub(
                      (edit.value === "on" ? "恢复" : "停用") +
                        "提问段 " +
                        edit.target +
                        " 的答复关联",
                    )
                  : edit.kind === "context"
                    ? sub(
                        Object.values(JSON.parse(edit.value))
                          .filter(Boolean)
                          .join(" · "),
                      )
                    : edit.kind !== "bookmark" &&
                      sub(edit.value || "恢复原始内容"),
        ),
      ),
    row(
      badge("v0"),
      h("strong", {}, "原始转写"),
      spacer(),
      day(doc.created_at),
    ),
  );
}
export function notes() {
  const doc = S.doc;
  const area = h("textarea", {
    rows: 10,
    placeholder: "记录需要带到下次例会的问题、自己的观察，或会后确认的信息。",
    maxlength: 20000,
    value: S.notes.get(doc.meeting_id) ?? doc.memo,
    oninput: (e) => {
      S.notes.set(doc.meeting_id, e.target.value);
      status.textContent = "尚未保存";
    },
  });
  const status = span(
    "muted tiny",
    S.notes.has(doc.meeting_id) ? "尚未保存" : doc.memo ? "已保存到工作区" : "",
  );
  const saved = doc.turns.filter((t) => t.bookmark);
  return group(
    titleRow("会后笔记", status, "edit"),
    area,
    div(
      "note-actions",
      sub("不会发给模型，导出纪要时可选择是否附上。"),
      primary(
        "保存笔记",
        () => correct("memo", "meeting", area.value),
        "check",
      ),
    ),
    titleRow("标记的发言", badge(saved.length + " 段"), "bookmark"),
    saved.length
      ? saved.map((t) =>
          div(
            "small-card",
            row(h("strong", {}, t.speaker || "发言"), citations([t.id])),
            h("p", "flow-text", t.text),
          ),
        )
      : sub("在逐字稿中点书签图标，即可把重点发言收在这里。"),
  );
}
function finalDraft(draft, review) {
  const chars = Array.from(draft);
  for (const line of [...review.lines].reverse())
    if (review.accepted.has(line.id))
      chars.splice(line.start, line.end - line.start, line.suggestion);
  return chars.join("");
}
function quantityReview(line) {
  if (!line.quantity_issues?.length) return null;
  const kinds = {
    direction: "升降方向",
    unit: "计量单位",
    binding: "对应事项",
    value: "数值",
    missing: "未在引文中找到",
    ambiguous: "存在多个口径",
  };
  return div(
    "quantity-issues",
    line.quantity_issues.map((issue) => {
      const before = Array.from(line.text)
        .slice(0, issue.start)
        .join("")
        .split(/[，,。！？!?；;：:\n、]/u)
        .at(-1)
        .trim();
      const context = Array.from(before).slice(-18).join("");
      const pos = issue.location;
      const turn = pos && S.byId.get(pos.ref);
      return div(
        "quantity-issue",
        span(
          "quantity-label",
          context
            ? [h("strong", {}, context), " · ", kinds[issue.kind]]
            : kinds[issue.kind],
        ),
        div(
          "row wrap",
          span("quantity-claim", "草稿 " + issue.claim),
          issue.source && span("quantity-original", "原话 " + issue.source),
          turn &&
            btn(
              stamp(turn),
              () => evidence(turn.id, pos),
              "cite compact",
              null,
              {
                "aria-label":
                  "核对原话「" + issue.source + "」 · " + stamp(turn),
              },
            ),
        ),
      );
    }),
  );
}
function markedClaim(line) {
  if (!line.quantity_issues?.length) return line.text;
  const text = Array.from(line.text);
  const parts = [];
  let cursor = 0;
  for (const { start, end } of line.quantity_issues) {
    if (
      !Number.isInteger(start) ||
      !Number.isInteger(end) ||
      start < cursor ||
      end <= start ||
      end > text.length
    )
      return line.text;
    parts.push(
      text.slice(cursor, start).join(""),
      h("mark", {}, text.slice(start, end).join("")),
    );
    cursor = end;
  }
  return [...parts, text.slice(cursor).join("")];
}
export function verify() {
  const doc = S.doc;
  const id = doc.meeting_id;
  const review = S.localChecks.get(id);
  const area = h("textarea", {
    maxlength: 12000,
    rows: review ? 4 : 8,
    value: S.drafts.get(id) || "",
    placeholder:
      "粘贴你或其他工具整理的纪要，每行一个说法。\n例如：本周五将面向全量用户发布。",
  });
  const results = div("check-results");
  area.oninput = () => {
    S.drafts.set(id, area.value);
    S.localChecks.delete(id);
    results.replaceChildren(sub("草稿已改动，请重新核对。"));
  };
  const check = async (useModel) => {
    if (!area.value.trim()) return toast("请先粘贴需要核对的纪要。", true);
    S.drafts.set(id, area.value);
    if (useModel) return cloud("verify", { draft: area.value });
    const draft = area.value;
    const res = await api(path("/verify"), { ...version(), draft });
    if (S.doc !== doc || area.value !== draft) return;
    S.localChecks.set(id, {
      ...res,
      draft,
      content_revision: doc.content_revision,
      accepted: new Set(),
      ignored: new Set(),
    });
    S.reviewFilter = "all";
    paint();
  };
  const file = input("", { type: "file", accept: ".txt,.md", hidden: true });
  file.onchange = async () => {
    const f = file.files[0];
    if (!f) return;
    const text = f.size <= 48000 ? await f.text() : "";
    if (!text || Array.from(text).length > 12000)
      return toast("请选择 12,000 字以内的文本。", true);
    area.value = text;
    area.oninput();
  };
  const valid =
    review &&
    review.content_revision === doc.content_revision &&
    review.draft === area.value;
  if (valid) {
    const render = () => {
      const concerns = review.lines.filter(
        (l) =>
          l.kind !== "aligned" &&
          !review.accepted.has(l.id) &&
          !review.ignored.has(l.id),
      );
      const edited = finalDraft(area.value, review);
      const filters = select(
        [
          ["all", "全部 " + review.lines.length + " 项"],
          ["concerns", "待处理 " + concerns.length + " 项"],
        ],
        S.reviewFilter || "all",
        {
          "aria-label": "核对结果筛选",
          onchange: (e) => {
            S.reviewFilter = e.target.value;
            render();
          },
        },
      );
      const visible = S.reviewFilter === "concerns" ? concerns : review.lines;
      results.replaceChildren(
        row(
          h("strong", {}, review.engine === "local" ? "本地核对" : "模型核对"),
          badge("已查 " + review.scanned_turns + " 段"),
          spacer(),
          filters,
        ),
        ...[claimNotice(review)].filter(Boolean),
        sub("相符只表示找到了相关依据。请结合转写确认语义与是否有遗漏。"),
        ...visible.map((line) => {
          const accepted = review.accepted.has(line.id),
            dismissed = review.ignored.has(line.id);
          const take = () => {
            review.ignored.delete(line.id);
            accepted
              ? review.accepted.delete(line.id)
              : review.accepted.add(line.id);
            render();
          };
          const ignore = () => {
            review.accepted.delete(line.id);
            dismissed
              ? review.ignored.delete(line.id)
              : review.ignored.add(line.id);
            render();
          };
          return div(
            "check-item",
            row(
              badge(
                categories[line.kind],
                line.kind === "aligned" ? "sea" : "gold",
              ),
              citations(
                line.later_ref ? [...line.refs, line.later_ref] : line.refs,
                true,
              ),
              spacer(),
              accepted
                ? badge("已采纳", "sea")
                : dismissed
                  ? badge("保留原句")
                  : null,
            ),
            h("strong", "flow-text", markedClaim(line)),
            sub(line.reason),
            quantityReview(line),
            line.suggestion &&
              div("suggestion", h("strong", {}, "建议改为　"), line.suggestion),
            line.kind !== "aligned" &&
              row(
                line.suggestion &&
                  btn(
                    accepted ? "撤销采纳" : "采纳修订",
                    take,
                    "plain link sm",
                    "check",
                  ),
                btn(dismissed ? "恢复核对" : "保留原句", ignore, "plain sm"),
              ),
          );
        }),
        titleRow(
          "修订稿",
          badge("采纳 " + review.accepted.size + " 项", "violet"),
        ),
        h("pre", "preview", edited),
        div(
          "row wrap",
          btn("复制修订稿", () => copy(edited), "btn sm", "copy"),
          btn(
            "导出 Markdown",
            () => saveFile(doc.title + "-修订稿.md", edited, "text/markdown"),
            "btn sm",
            "download",
          ),
          btn(
            "下载核对记录",
            () =>
              saveFile(
                doc.title + "-核对.json",
                JSON.stringify(
                  {
                    ...review,
                    accepted: Array.from(review.accepted),
                    ignored: Array.from(review.ignored),
                    edited,
                  },
                  null,
                  2,
                ),
                "application/json",
              ),
            "btn sm",
            "file",
          ),
        ),
      );
    };
    render();
  }
  return group(
    titleRow(
      "发布前核对",
      btn("读取草稿", () => file.click(), "plain link sm", "file"),
      "shield",
    ),
    sub(
      "核对数值、负责人、时间、执行前提和后续更正。草稿与修订结果可单独下载。",
    ),
    file,
    area,
    div(
      "row wrap",
      isSample() &&
        btn(
          "试用示例草稿",
          () => {
            if (area.value.trim()) return toast("请先清空现有草稿。");
            area.value =
              "本周五直接全量发布。\n周航负责整理灰度用户清单，明天交付。\n客户预算为 50 万元。";
            area.oninput();
          },
          "plain link sm",
          "spark",
        ),
      spacer(),
      S.gateway.available &&
        btn("模型核对", () => check(true), "btn sm", "spark"),
      primary("本地核对", () => check(false), "shield"),
    ),
    !valid &&
      hint(
        "每行一个说法，最多 60 行。数值按原话核对，不会自动换算单位。关闭页面前请导出需要保存的草稿和核对记录。",
      ),
    results,
  );
}

export function exportPanel() {
  const doc = S.doc;
  const type = select(
    [
      ["markdown", "会议纪要 · Markdown"],
      ["text", "逐字稿 · TXT"],
      ["json", "结构化转写 · JSON"],
      ["vtt", "字幕 · WebVTT"],
      ["calendar", "任务日历 · ICS"],
    ],
    "markdown",
  );
  const part = select(
    doc.parts.map((p, i) => [String(i), "第 " + (i + 1) + " 段 · " + p.name]),
    "0",
  );
  const scope = label(
    "选择文件",
    part,
    "多段录音分别保留原始时间，请按文件导出。",
  );
  const evidence = choice("附引用发言"),
    chapters = choice("附分段导航"),
    agenda = choice("附各议题记录"),
    wordPairs = choice("附文档问答"),
    memo = choice("附会后笔记"),
    mask = choice("遮盖常见邮箱与中国大陆手机号", true),
    privateCopy = choice("另存为遮盖副本"),
    terms = h("textarea", {
      rows: 2,
      maxlength: 2100,
      placeholder: "例：内部项目名、客户名称。每行一个",
      "aria-label": "导出遮盖词",
    });
  const privateOptions = group(
    sub(
      "另用代称替换已知发言人与任务负责人，遮盖部分标题标签、常见链接和 @账号，使用通用文件名。日期、单字简称和未识别的称呼仍可能保留。",
    ),
    label("额外遮盖词（可选）", terms, "最多 24 行，每项 2 至 80 字。"),
  );
  privateOptions.hidden = true;
  const extra = div(
    "row wrap",
    evidence.view,
    !!doc.chapters?.length && chapters.view,
    S.mode === "local" && !!doc.minutes.agenda?.length && agenda.view,
    !!doc.word_pairs?.length && wordPairs.view,
    doc.memo && memo.view,
  );
  const instructions = sub("");
  const preview = h("pre", "preview");
  const full = btn(
    "展开完整内容",
    () => {
      preview.textContent = data.content;
      full.hidden = true;
      preview.focus();
    },
    "plain link sm",
    "down",
  );
  full.hidden = true;
  const copyButton = btn("复制", () => copy(data.content), "btn", "copy");
  const save = primary(
    "下载文件",
    () =>
      saveFile(
        (privateCopy.node.checked ? "会议遮盖副本" : doc.title) +
          (scope.hidden ? "" : "-" + (Number(part.value) + 1)) +
          "." +
          data.extension,
        data.content,
        data.mime,
      ),
    "download",
  );
  let data = null,
    ticket = 0,
    timer;
  const update = async () => {
    const now = ++ticket;
    clearTimeout(timer);
    const protectedCopy = privateCopy.node.checked;
    privateOptions.hidden = !protectedCopy;
    mask.view.hidden = protectedCopy;
    full.hidden = true;
    const privateTerms = protectedCopy
      ? terms.value
          .split(/\r?\n/)
          .map((t) => t.trim())
          .filter(Boolean)
      : [];
    const separate =
      doc.parts.length > 1 && ["vtt", "json"].includes(type.value);
    scope.hidden = !separate;
    extra.hidden = type.value !== "markdown";
    save.disabled = copyButton.disabled = true;
    preview.textContent = "生成预览…";
    if (
      privateTerms.length > 24 ||
      privateTerms.some(
        (t) => Array.from(t).length < 2 || Array.from(t).length > 80,
      )
    ) {
      preview.textContent = "请检查额外遮盖词的数量和长度。";
      return;
    }
    const packet = {
      ...version(doc),
      format: type.value,
      ai: S.mode === "ai",
      job_id: S.mode === "ai" ? doc.ai_minutes?.job_id : null,
      include_evidence: evidence.node.checked,
      include_chapters: type.value === "markdown" && chapters.node.checked,
      include_word_pairs: type.value === "markdown" && wordPairs.node.checked,
      include_agenda:
        type.value === "markdown" && S.mode === "local" && agenda.node.checked,
      include_memo: memo.node.checked,
      redact_contacts: protectedCopy || mask.node.checked,
      mask_sensitive: protectedCopy,
      private_terms: privateTerms,
      part: separate ? Number(part.value) : null,
    };
    try {
      const next = await api(path("/export", doc), packet);
      if (now !== ticket) return;
      data = next;
      instructions.textContent =
        type.value === "calendar"
          ? next.count + " 项有截止日的未完成任务，导入后显示为全天事件。"
          : "内容预览 · 下载前请复核敏感信息，自动遮盖无法识别所有格式。";
      preview.textContent =
        next.content.slice(0, 3000) +
        (next.content.length > 3000
          ? "\n… 预览已截断，文件将包含完整内容。"
          : "");
      full.hidden = next.content.length <= 3000;
      save.disabled = copyButton.disabled = false;
    } catch (err) {
      if (now === ticket) {
        instructions.textContent = "";
        preview.textContent = err.message;
      }
    }
  };
  for (const ctrl of [
    type,
    part,
    evidence.node,
    chapters.node,
    agenda.node,
    wordPairs.node,
    memo.node,
    mask.node,
    privateCopy.node,
  ])
    ctrl.onchange = update;
  terms.oninput = () => {
    ++ticket;
    clearTimeout(timer);
    save.disabled = copyButton.disabled = full.hidden = true;
    preview.textContent = "正在更新遮盖内容…";
    timer = setTimeout(() => {
      if (terms.isConnected && dialog.open) update();
    }, 240);
  };
  modal(
    "导出会议",
    label("文件类型", type),
    scope,
    extra,
    privateCopy.view,
    privateOptions,
    mask.view,
    instructions,
    preview,
    full,
    buttons(btn("取消", closeModal), spacer(), copyButton, save),
  );
  dialog.className = "wide";
  update();
}
