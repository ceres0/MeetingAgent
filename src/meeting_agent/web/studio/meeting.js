import {
  S,
  paginate,
  version,
  statuses,
  closeModal,
  reload,
  hint,
  h,
  div,
  row,
  span,
  group,
  icon,
  sub,
  btn,
  ib,
  primary,
  buttons,
  modal,
  api,
  toast,
  navigate,
  path,
  isSample,
  date,
  badge,
  spacer,
  avatar,
  current,
  paint,
  gotoTab,
  stamp,
  titleRow,
  label,
  select,
  fieldError,
  copy,
  projectName,
} from "./ui.js";
import { earlierReturn } from "./backlog.js";
import { topicsPanel } from "./outcomes.js";
import { headingStrip } from "./source-lines.js";
import { spokenWork } from "./spoken-work.js";
import { wordBoard, wordCount, hasWord } from "./word.js";
import { timeline, stopReview, listening } from "./timeline.js";
import { citations, cloud, jobBanner, claimNotice } from "./assistant.js";
import {
  editContext,
  correct,
  notes,
  verify,
  transcript,
  history,
  exportPanel,
} from "./review.js";
import { actionList, prepareTasks, approvedFor, editTask } from "./tasks.js";
import { attachMeeting, storeSample } from "./intake.js";

function details() {
  const doc = S.doc;
  modal(
    "会议信息",
    row(
      h("h3", "flow-text", doc.title),
      spacer(),
      !isSample() && ib("edit", "编辑会议信息", editContext),
    ),
    row(
      icon("calendar", 16),
      date(doc.meeting_date),
      doc.meeting_timezone || "未提供时区",
    ),
    row(
      icon("folder", 16),
      projectName(doc.project_id) || "未归入项目",
      spacer(),
      !isSample() &&
        btn(
          doc.project_id ? "查看项目" : "归入项目",
          () => attachMeeting(doc),
          "plain link sm",
          "right",
        ),
    ),
    titleRow("发言人", badge(Object.keys(doc.speakers).length + " 人")),
    div(
      "row wrap",
      Object.entries(doc.speakers).map(([s, n]) =>
        span("person-tag", avatar(s, "small"), s, span("muted", n + " 段")),
      ),
    ),
    titleRow("来源文件", badge(doc.parts.length + " 个")),
    doc.parts.map((p, i) =>
      row(
        icon("file", 15),
        span("ellipsis", p.name),
        badge(p.format.toUpperCase()),
      ),
    ),
    buttons(
      btn("版本记录", history, "btn sm", "history"),
      spacer(),
      isSample()
        ? primary("保存示例", storeSample, "plus")
        : btn(
            "复制本机链接",
            () => copy(location.origin + path()),
            "btn sm",
            "link",
          ),
    ),
  );
}
function minutesGroup(title, symbol, tone, items, numbered = false) {
  if (!items.length) return null;
  const page = paginate(items, symbol);
  return h(
    "section",
    { class: "minutes-section", id: page.key },
    h(
      "h3",
      "section-title",
      span("section-icon " + tone, icon(symbol, 18)),
      title,
      span("count", items.length),
    ),
    div(
      "point-list",
      page.items.map((item, i) =>
        div(
          "point",
          numbered
            ? span("num", String(page.offset + i + 1).padStart(2, "0"))
            : span("point-dot " + tone),
          h(
            "p",
            "flow-text",
            item.decision_marker && badge("原文标作决定 · 核对语气", "gold"),
            item.decision_marker && " ",
            item.text,
            " ",
            citations(item.refs),
          ),
        ),
      ),
    ),
    page.nav,
  );
}

const diffLabels = {
  local_only: "仅本地提取",
  model_only: "仅模型提取",
  due: "期限不同",
  owner: "负责人不同",
  condition: "条件不同",
  subject: "内容需核对",
};
function compareAction(name, item) {
  if (!item) return null;
  const saved = approvedFor(item);
  const info = [
    item.owner || "未指定负责人",
    item.due_date || item.due_raw || "期限未确定",
    item.condition ? "有前置条件" : null,
  ]
    .filter(Boolean)
    .join(" · ");
  return div(
    "comparison-row",
    div(
      "stack-tight",
      row(badge(name), citations(item.refs, true)),
      h("strong", "flow-text", item.text),
      sub(info),
      item.condition && sub(item.condition),
    ),
    btn(
      saved ? "查看任务" : "核对此项",
      () => (saved ? editTask(saved) : prepareTasks([item])),
      "plain link sm",
      "right",
    ),
  );
}
function differences(doc) {
  const list = doc.ai_minutes?.differences;
  if (!list?.length) return null;
  return h(
    "details",
    "compare-details",
    h(
      "summary",
      {},
      icon("alert", 16),
      "发现 " + list.length + " 处行动差异，展开核对",
      icon("down", 16),
    ),
    sub(
      "按发言依据进行对照。同一发言可能涉及多项任务，请结合上下文判断。系统不会自动合并。",
    ),
    list.map((d) =>
      div(
        "comparison-pair",
        h("strong", {}, d.fields.map((f) => diffLabels[f]).join(" · ")),
        compareAction("本地", d.local),
        compareAction("模型", d.model),
      ),
    ),
  );
}

const issueNames = {
  record_id_only: "只找到相同编号，缺少相邻的任务说明。请手动核对。",
  record_difference:
    "标题、登记人、期限或登记状态不完全一致，请打开原任务核对。",
  record_reopened: "后续记录显示重新打开。请查明原因后决定是否恢复本地任务。",
  record_edited: "原会议或任务已修改，请对照原始批准内容。",
  record_newer: "另有同日、更新或日期未明的记录，请先确认先后顺序。",
  record_verify: "登记信息一致。关闭可能是完成或取消，需你判断。",

  ambiguous: "存在多种对应关系，需手动核对",
  check_reply: "相邻发言可能在回应这项任务，请核对回答者和实际进度",
  check_status: "识别到同一任务，进度尚不明确",
  check_dates: "先核对两场会议的先后顺序",
  blocked: "请先核对阻塞或前置条件",
};
function confirmProgress(lead, doc) {
  const status = statuses[lead.suggested];
  const payload = {
    ...version(doc),
    preview_hash: lead.preview_hash,
    task_id: lead.task_id,
    task_version: lead.task_version,
    decision: "confirm",
  };
  modal(
    "核对跨会议进度",
    group(
      h("h3", "flow-text", lead.title),
      sub(
        "原任务来自《" +
          lead.meeting_title +
          "》 · " +
          lead.owner +
          " · v" +
          lead.task_version,
      ),
      row(badge(statuses[lead.status]), icon("next", 16), badge(status, "sea")),
    ),
    group(
      h("strong", {}, "本次发言"),
      lead.prompt &&
        h(
          "blockquote",
          "source-block",
          (lead.prompt.speaker || "未标注") + "　" + lead.prompt.text,
        ),
      h(
        "blockquote",
        "source-block",
        (lead.speaker || "未标注") + "　" + lead.text,
      ),
    ),
    hint(
      "仅更新原任务的本地状态。保留原审批和本次依据，不创建第二份任务。若项目已共享，新状态将对链接持有人可见。",
    ),
    buttons(
      btn("取消", closeModal),
      primary(
        "确认更新为" + status,
        async () => {
          await api(path("/followups", doc), payload);
          closeModal();
          reload();
          toast("原任务已更新为" + status);
        },
        "check",
      ),
    ),
  );
}
function resolveFiling(lead, doc) {
  const record = lead.registration;
  const next = select(
    [
      ["", "请核对原因后选择"],
      ["completed", "工作已完成"],
      ["cancelled", "工作已取消"],
    ],
    "",
    { "aria-label": "本地处理结果" },
  );
  modal(
    "核对登记关闭原因",
    group(
      h("h3", "flow-text", lead.title),
      row(badge(record.id, "violet"), badge("本地 · " + statuses[lead.status])),
      sub(
        "来自《" +
          lead.meeting_title +
          "》 · " +
          lead.owner +
          " · 第 " +
          lead.task_version +
          " 版",
      ),
      h("strong", {}, "最初分工"),
      h("blockquote", "source-block", record.origin),
      sub("登记人 " + record.assignee + " · 登记期限 " + record.due),
      h("strong", {}, "本次记录"),
      h("blockquote", "source-block", lead.prompt.text, "\n", lead.text),
    ),
    hint(
      "登记关闭不代表工作已完成。请核对原因。无法确认时直接返回，任务将保持原状。",
      "alert",
    ),
    label("本地处理结果", next),
    sub(
      "只更新原本地任务。不会请求外部平台。已分享的项目可能展示更新后的状态。",
    ),
    buttons(
      btn("返回", closeModal),
      primary(
        "确认本地结果",
        async () => {
          const resolution = next.value;
          if (!resolution)
            return fieldError("请选择已核对的结果，无法确认时请返回。");
          await api(path("/followups", doc), {
            ...version(doc),
            task_id: lead.task_id,
            task_version: lead.task_version,
            preview_hash: lead.resolutions[resolution],
            resolution,
            decision: "confirm",
          });
          closeModal();
          reload();
          toast("原任务已更新为" + statuses[resolution]);
        },
        "check",
      ),
    ),
  );
}
function followups(doc) {
  if (!doc.followups?.length && !doc.applied?.length) return null;
  return h(
    "section",
    "minutes-section",
    titleRow("上次会议的行动", null, "history"),
    doc.followups.map((t) =>
      h(
        "div",
        {
          id: "review-lead-" + t.task_id,
          class:
            "small-card" +
            (S.earlierOrigin?.valid && S.earlierOrigin.task === t.task_id
              ? " reviewed-lead"
              : ""),
        },
        div(
          "title-row",
          btn(t.title, () => editTask(t), "plain item-title"),
          badge(statuses[t.status]),
        ),
        sub("来自《" + t.meeting_title + "》 · " + t.owner),
        t.registration &&
          div(
            "row wrap",
            badge(t.registration.id, "violet"),
            badge(
              t.registration.state === "reopened" ? "记录中重开" : "记录中关闭",
              "gold",
            ),
            btn(
              "回看最初分工",
              () =>
                navigate(
                  "meetings/" +
                    t.meeting_id +
                    "/transcript/" +
                    t.registration.source_ref,
                ),
              "plain sm link",
              "leave",
            ),
          ),
        t.prompt &&
          h(
            "p",
            "flow-text",
            (t.prompt.speaker || "未标注") + "　",
            t.prompt.text,
            " ",
            citations([t.prompt.id], true),
          ),
        h(
          "p",
          "flow-text",
          t.prompt && (t.speaker || "未标注") + "　",
          t.text,
          " ",
          citations(t.prompt ? [t.ref] : t.refs, true),
        ),
        div(
          "title-row",
          t.issue
            ? sub(issueNames[t.issue])
            : badge("可能已更新为「" + statuses[t.suggested] + "」", "sea"),
          t.resolutions
            ? btn(
                "核对关闭原因",
                () => resolveFiling(t, doc),
                "btn sm",
                "history",
              )
            : t.suggested
              ? btn(
                  "核对进度",
                  () => confirmProgress(t, doc),
                  "btn sm",
                  "checked",
                )
              : btn("查看原任务", () => editTask(t), "btn sm", "leave"),
        ),
      ),
    ),
    doc.applied.map((t) =>
      div(
        "small-card",
        div(
          "title-row",
          btn(t.title, () => editTask(t), "plain item-title"),
          badge("已确认 · " + statuses[t.status], "sea"),
        ),
        row(
          sub("本次会议曾更新至任务 v" + t.task_version),
          t.content_revision === doc.content_revision
            ? citations(t.refs || [t.ref], true)
            : badge("原话已修订"),
        ),
      ),
    ),
  );
}
const writtenReasons = {
  written_ambiguous: "AI 缩写需核实",
  written_multiple: "多人或群组",
  written_owner: "未确认承接人",
  written_uncertain: "语气或条件不明确",
};

function writtenReview(doc) {
  const entries = doc.minutes.written_checks || [];
  if (!entries.length) return null;
  const active =
    S.written?.meeting === doc.meeting_id &&
    S.written.revision === doc.content_revision
      ? S.written
      : (S.written = {
          meeting: doc.meeting_id,
          revision: doc.content_revision,
          opened: false,
          filter: "",
        });
  const tags = new Set(entries.map((v) => v.kind));
  const chosen = entries.filter(
    (v) => !active.filter || v.kind === active.filter,
  );
  const page = paginate(chosen, "written-" + (active.filter || "all"), 12);
  const filter = select(
    [["", "全部线索"], ...[...tags].map((k) => [k, writtenReasons[k]])],
    active.filter,
    {
      "aria-label": "筛选书面分工线索",
      onchange: (e) => {
        active.filter = e.target.value;
        active.opened = true;
        paint();
      },
    },
  );
  const show = h(
    "details",
    {
      id: page.key,
      class: "chapter-index speech-review written-review",
      open: active.opened,
    },
    h(
      "summary",
      {},
      icon("file", 17),
      h("strong", {}, "书面分工待核对"),
      badge(entries.length),
      spacer(),
      icon("down", 16),
    ),
    h(
      "p",
      "chapter-note",
      "提及账号不代表已接受任务。核实事项和负责人后再单独补充，这些线索不参与批量建任务。",
    ),
    tags.size > 1 && filter,
    page.items.map(({ ref, text, kind }) => {
      const t = S.byId.get(ref);
      const item = { text, refs: [ref], owner: null, review_marker: true };
      const saved = approvedFor(item);
      return div(
        "speech-cue",
        div(
          "row wrap",
          badge(writtenReasons[kind], "gold"),
          citations([ref], true),
          spacer(),
          btn(
            saved ? "查看原任务" : "核实分工",
            () => (saved ? editTask(saved) : prepareTasks([item])),
            "plain link sm",
            "checked",
          ),
          btn(
            "回看原文",
            () => gotoTab("transcript", ref),
            "plain link sm",
            "align",
          ),
        ),
        h("p", "flow-text", t.text),
      );
    }),
    page.nav,
  );
  show.ontoggle = () => {
    if (show.isConnected) active.opened = show.open;
  };
  return show;
}

function speechReview(doc) {
  const items = [
    ...(doc.minutes.recording_checks || []),
    ...(doc.minutes.review_cues || []),
    ...(doc.minutes.request_cues || []),
  ];
  if (!items.length) return null;
  return h(
    "details",
    "chapter-index speech-review",
    h(
      "summary",
      {},
      icon("chat", 17),
      h(
        "strong",
        {},
        doc.minutes.recording_checks?.length
          ? "录音线索待复听"
          : items.some((c) => c.kind === "request")
            ? "待复核的分工线索"
            : "待复核的口头承诺",
      ),
      badge(items.length),
      spacer(),
      icon("down", 16),
    ),
    h(
      "p",
      "chapter-note",
      "这些发言可能是建议或当场操作。请核对上下文、工作内容和承接人，需要时再从逐字稿补充任务。",
    ),
    items.map(({ ref, kind }) => {
      const t = S.byId.get(ref);
      return div(
        "speech-cue",
        row(
          span("muted tiny", t.speaker || "未标注"),
          kind === "request" && badge("有请求，未确认承接", "gold"),
          kind === "check_owner" && badge("负责人未核实", "gold"),
          kind === "incomplete_object" && badge("缺少具体事项", "gold"),
          doc.parts[t.part]?.recording &&
            btn(
              "复听",
              () => {
                const i = doc.turns.indexOf(t);
                const nearby = doc.turns
                  .slice(Math.max(0, i - 1), i + 2)
                  .filter(
                    (r) =>
                      r.part === t.part &&
                      r.end >= t.start - 3 &&
                      r.start <= t.end + 3,
                  );
                modal(
                  "复听行动线索",
                  listening(t),
                  hint(
                    "邻近片段可能来自其他人。标注发言人或校正文字后，系统会重新提取。",
                  ),
                  nearby.map((v) =>
                    div(
                      "small-card",
                      row(
                        badge(
                          v === t ? "当前段" : "上下文",
                          v === t ? "sea" : "",
                        ),
                        span(
                          "muted",
                          stamp(v) + " · " + (v.speaker || "未标注"),
                        ),
                      ),
                      h("p", "flow-text", v.text),
                    ),
                  ),
                  buttons(
                    btn("关闭窗口", closeModal),
                    primary("定位到逐字稿", () => {
                      closeModal();
                      gotoTab("transcript", ref);
                    }),
                  ),
                );
              },
              "plain link sm",
              "play",
            ),
          citations([ref], true),
          spacer(),
          btn(
            "回看原文",
            () => gotoTab("transcript", ref),
            "plain sm link",
            "align",
          ),
        ),
        h("p", "flow-text", t.text),
      );
    }),
  );
}
function chapterIndex(doc) {
  const chapters = doc.chapters;
  if (!chapters?.length) return null;
  return h(
    "details",
    {
      class: "chapter-index",
      open: chapters.length <= 4 || S.chaptersOpen,
      ontoggle: (e) => {
        if (e.target.isConnected && S.doc === doc)
          S.chaptersOpen = e.target.open;
      },
    },
    h(
      "summary",
      {},
      icon("align", 17),
      h("strong", {}, "分段导航"),
      badge(chapters.length + " 节"),
      spacer(),
      span(
        "muted tiny",
        chapters.every((c) => c.kind !== "automatic") ? "原议程" : "含本地估计",
      ),
      icon("down", 16),
    ),
    h(
      "p",
      "chapter-note",
      chapters.every((c) => c.kind !== "automatic")
        ? "按来源议程分节。点击一节回看开头，点击时间或段号定位摘录原话。"
        : "点击一节回看开头，点击引用定位摘录原话。自动分段可能有偏差。",
    ),
    chapters.map((c) => {
      const first = S.byId.get(c.first);
      return div(
        "chapter-row",
        btn(
          [
            span("chapter-index-number", String(c.number).padStart(2, "0")),
            span(
              "chapter-main",
              span(
                "chapter-meta",
                doc.parts.length > 1 && "文件 " + (c.part + 1) + " · ",
                stamp(first),
                " · ",
                c.turn_count + " 段",
                c.kind === "agenda" ? " · 原议程" : "",
              ),
              c.title && h("strong", "chapter-title", c.title),
              span("chapter-excerpt", c.excerpt),
            ),
          ],
          () => gotoTab("transcript", c.first),
          "chapter-link",
          null,
          { title: "跳到第 " + c.number + " 节开头" },
        ),
        div(
          "chapter-side",
          citations([c.ref], true),
          btn(
            "问本节",
            () => {
              S.chapterStart = c.first;
              S.assistant = true;
              S.rail = "ask";
              if (S.askMode === "model") S.askMode = "local";
              paint();
              document
                .querySelector("#question-form textarea")
                ?.focus({ preventScroll: true });
            },
            "plain sm link",
            null,
            { "aria-label": "仅询问第 " + c.number + " 节" },
          ),
        ),
      );
    }),
  );
}
function minutes() {
  const m = current();
  const local = m.engine === "local";
  const doc = S.doc;
  const summary = m.summary;
  const identical =
    local &&
    m.decisions.length > 0 &&
    summary.length === m.decisions.length &&
    summary.every(
      (x, i) =>
        m.decisions[i].text === x.text &&
        x.refs.join() === m.decisions[i].refs.join(),
    );
  return div(
    "minutes",
    div(
      "overview",
      div(
        "title-row",
        h(
          "h3",
          "section-title",
          icon("spark", 19, true),
          local ? (identical ? "会议决定" : "会议概览") : "智能摘要",
        ),
        span("note-source", local ? "本地摘录" : m.model),
      ),
      div(
        "overview-copy",
        summary.map((item) =>
          h(
            "p",
            "flow-text",
            item.agenda_number && badge("议题 " + item.agenda_number, "violet"),
            item.agenda_number && " ",
            item.text,
            " ",
            citations(item.refs, true),
          ),
        ),
      ),
      !local && claimNotice(m),
      !local &&
        !m.claim_protocol &&
        sub("这是旧版结果，未使用最新的语义检查。使用前请重新核对。"),
      doc.ai_minutes &&
        div(
          "row wrap",
          btn(
            S.mode === "ai" ? "切回本地摘录" : "查看模型归纳",
            () => {
              S.mode = S.mode === "ai" ? "local" : "ai";
              paint();
            },
            "plain link sm",
            "history",
          ),
        ),
    ),
    !isSample() &&
      (!doc.meeting_date || !doc.meeting_timezone) &&
      m.actions.some((t) => !t.due_date && t.due_raw) &&
      div(
        "date-prompt",
        span(
          "flow-text",
          "转写含相对日期。补充会议日期和时区后，可自动换算明确的期限。",
        ),
        btn("补充信息", editContext, "plain sm link", "calendar"),
      ),
    local && topicsPanel(m.agenda, citations),
    wordBoard(doc, citations, correct),
    chapterIndex(doc),
    differences(doc),
    earlierReturn(doc),
    followups(doc),
    !identical && minutesGroup("关键决定", "flag", "violet", m.decisions, true),
    m.actions.length ? actionList(m.actions) : null,
    local &&
      spokenWork(doc, {
        citations,
        correct,
        prepareTasks,
        approvedFor,
        editTask,
      }),
    local && writtenReview(doc),
    local && speechReview(doc),
    minutesGroup("风险与阻塞", "alert", "gold", m.risks),
    minutesGroup("待确认问题", "chat", "blue", m.questions),
    minutesGroup("变更与更正", "history", "sea", m.changes),
    minutesGroup("讨论中的建议", "idea", "sage", m.proposals),
    !m.actions.length &&
      !m.followup_cues?.length &&
      !m.followup_extra?.length &&
      !doc.word_pairs?.length &&
      !m.decisions.length &&
      div(
        "small-card",
        h("strong", {}, "没有提取到明确的决定或承诺"),
        sub("可以在逐字稿中选中一段原文，用加号补充行动。"),
        btn("查看逐字稿", () => gotoTab("transcript"), "plain link", "align"),
      ),
    div(
      "endnote",
      icon("shield", 15),
      span(
        "",
        local
          ? "本地提取已检查 " +
              m.scanned_turns +
              (hasWord(doc)
                ? " 段内容。若有遗漏，可从逐字稿补充行动。"
                : " 段发言。若有遗漏，可从逐字稿补充行动。")
          : "内容由模型归纳，请逐项核对来源。",
      ),
    ),
    isSample() &&
      div(
        "small-card sample-callout",
        group(
          h("strong", {}, "这是合成示例"),
          sub("保存到会议库后可以校正发言和跟进行动。"),
        ),
        btn("保存示例", storeSample, "btn", "plus"),
      ),
  );
}

export function meetingTools() {
  const doc = S.doc;
  const item = S.meetings.find((m) => m.meeting_id === doc.meeting_id);
  return [
    item &&
      ib(
        "star",
        item.pinned ? "取消收藏" : "收藏会议",
        async () => {
          await api(path("/flags"), { pinned: !item.pinned }, "PATCH");
          item.pinned = !item.pinned;
          paint();
          toast(item.pinned ? "会议已收藏" : "已取消收藏");
        },
        item.pinned ? "starred" : "",
      ),
    ib("history", "版本记录", history, "desktop-only"),
    btn("导出", exportPanel, "btn sm export", "download"),
    isSample() && btn("保存示例", storeSample, "btn sm desktop-only", "plus"),
    ib("more", "会议信息", details),
    !S.assistant &&
      btn(
        [icon("spark", 16, true), span("desktop-only", "会议助手")],
        () => {
          S.assistant = true;
          S.rail = "ask";
          paint();
        },
        "btn tint sm",
        null,
        { "aria-label": "打开会议助手" },
      ),
  ];
}

export function meetingPage() {
  const doc = S.doc;
  const speakers = Object.keys(doc.speakers);
  const last = doc.turns.at(-1);
  const duration =
    doc.parts.length === 1 && last?.end != null
      ? Math.ceil((doc.parts[0].recording?.duration ?? last.end) / 60)
      : null;
  const tabs = [
    ["minutes", "会议纪要"],
    ["transcript", "逐字稿"],
    ["verify", "纪要核对"],
    ["notes", "笔记"],
  ];
  const piece = { minutes, transcript, verify, notes }[S.tab] || minutes;
  return div(
    "meeting-content",
    div(
      "meeting-heading",
      div(
        "headline",
        h("h1", "flow-text", doc.title),
        isSample() && badge("示例", "demo"),
      ),
      div(
        "metadata",
        isSample()
          ? span("", icon("calendar", 15), date(doc.meeting_date))
          : btn(
              [icon("calendar", 15), date(doc.meeting_date)],
              editContext,
              "plain meta-date",
              null,
              { title: "编辑会议信息" },
            ),
        span("meta-dot"),
        span(
          "",
          icon(duration ? "clock" : "align", 15),
          duration ? duration + " 分钟" : wordCount(doc),
        ),
        speakers.length > 0 && [
          span("meta-dot"),
          btn(
            [
              span(
                "avatars",
                speakers.slice(0, 4).map((s) => avatar(s, "small")),
              ),
              speakers.length + " 位发言人",
            ],
            details,
            "speaker-group",
          ),
        ],
        !!doc.project_id && [
          span("meta-dot"),
          btn(
            projectName(doc.project_id),
            () => navigate("projects/" + doc.project_id),
            "plain meta-project",
            "folder",
          ),
        ],
      ),
    ),
    headingStrip(doc),
    !doc.parts.every((p) => p.speaker_md) && timeline(doc),
    jobBanner(),
    div(
      "tabs",
      tabs.map(([id, name]) =>
        btn(
          name,
          () => {
            stopReview();
            gotoTab(id);
          },
          "tab " + (S.tab === id ? "active" : ""),
          null,
          { "aria-pressed": String(S.tab === id) },
        ),
      ),
      spacer(),
      S.tab === "minutes" &&
        btn(
          [
            icon("spark", 15),
            span("desktop-only", S.gateway.available ? "模型精读" : "连接模型"),
          ],
          () => cloud("minutes"),
          "plain link sm model-read",
          null,
          {
            "aria-label": S.gateway.available ? "模型精读" : "连接模型",
            title: S.gateway.available
              ? "使用模型归纳本场会议"
              : "配置可选的模型网关",
          },
        ),
    ),
    h("section", { class: "tab-body", id: "content-" + S.tab }, piece()),
  );
}
