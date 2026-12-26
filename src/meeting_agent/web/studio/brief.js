import {
  S,
  api,
  badge,
  btn,
  choice,
  copy,
  date,
  div,
  empty,
  group,
  h,
  hint,
  icon,
  label,
  meetingName,
  navigate,
  primary,
  row,
  saveFile,
  select,
  showError,
  span,
  spacer,
  statuses,
  sub,
  titleRow,
  toast,
} from "./ui.js";
import { newProject, openImport } from "./intake.js";
import { editTask } from "./tasks.js";
import { openArchive } from "./archive.js";
import { earlierNotice, openEarlier } from "./backlog.js";

const labels = {
  decisions: "决定",
  actions: "行动",
  proposals: "建议",
  risks: "风险",
  changes: "变更",
  questions: "待确认",
  excerpt: "原话",
  heading: "议题",
  outcome: "会议结论",
  condition: "限制条件",
  pending: "遗留事项",
  none_pending: "记录为无",
  notes: "讨论记录",
  reference: "原文链接",
  reference_short: "编号简写",
};

function description(data) {
  const scope = data.scope;
  if (scope.explicit)
    return "仅查手动指定的 " + scope.core + " 场，未补查其他会议。";
  if (!scope.supplement)
    return (
      "查阅最近 " + scope.core + " 场未归档会议。任务和项目决定来自这些会议。"
    );
  return (
    "在项目内检索 " +
    scope.scanned +
    " 场。保留最近 " +
    scope.core +
    " 场，另补查 " +
    scope.historical.length +
    " 场。任务和项目决定只取最近的 " +
    scope.core +
    " 场。"
  );
}
const edge = (v) =>
  v.when === "latest" ? "所查最新" : v.when === "earliest" ? "所查最早" : "";
function detail(v) {
  return [
    edge(v),
    labels[v.kind],
    v.historical ? "历史补查" : "",
    v.meeting_date || "日期未知",
    v.title,
    v.speaker,
    "第 " + v.ref.slice(1) + " 段",
  ]
    .filter(Boolean)
    .join(" · ");
}
function plain(value, md) {
  const text = String(value ?? "").replace(/[\r\n]+/g, " ");
  return md
    ? text
        .replaceAll("&", "&amp;")
        .replaceAll("<", "&lt;")
        .replaceAll(">", "&gt;")
        .replace(/([\\\x60*_\[\]#|])/g, "\\$1")
    : text;
}
function coverage(t) {
  if (t.direct_only) {
    return (
      "按仓库与编号匹配。仅表示记录提及，不能据此判断是否已解决。" +
      (t.more_records ? " 另有 " + t.more_records + " 场未在简报展开。" : "")
    );
  }
  if (t.related_only) return "只找到词项相关的片段，请核对是否为同一议题。";
  return t.history_matches > t.history_read
    ? "历史匹配中还有 " + (t.history_matches - t.history_read) + " 场未补入。"
    : "";
}
function compose(data, md = false) {
  const text = (v) => plain(v, md);
  const decisions = data.decisions.filter((v) => v.status === "active");
  const out = [
    "# " + text(data.project) + " · 会前简报",
    data.date + " · " + description(data),
    "",
  ];
  for (const t of data.topics) {
    out.push("## " + text(t.title));
    if (coverage(t)) out.push(coverage(t));
    for (const v of t.evidence) {
      out.push("- " + text(v.text) + "（" + text(detail(v)) + "）");
      if (v.remaining_lines)
        out.push(
          "  - 同一议题另有 " + v.remaining_lines + " 条记录，请查看原文。",
        );
    }
    if (!t.evidence.length) out.push("本次未找到直接依据。");
    out.push("");
  }
  out.push(
    "## 已记录决定",
    ...decisions.map(
      (v) =>
        "- " + text(v.title) + "（" + text(meetingName(v.meeting_id)) + "）",
    ),
  );
  out.push(
    "## 未完成行动",
    ...data.tasks.map(
      (t) =>
        "- " +
        text(
          [t.owner, t.title, t.due_date || "日期未定", statuses[t.status]]
            .filter(Boolean)
            .join(" · "),
        ),
    ),
  );
  out.push("## 建议追问", ...data.prompts.map((p) => "- " + text(p.text)));
  return out.join("\n");
}
function visit(hit, packet, title) {
  S.pendingBrief = { packet, title, meeting: hit.meeting_id, ref: hit.ref };
  navigate("meetings/" + hit.meeting_id + "/transcript/" + hit.ref);
}
export function fromBrief(doc, ref) {
  const p = S.pendingBrief;
  S.pendingBrief = null;
  S.briefOrigin =
    p && doc && p.meeting === doc.meeting_id && p.ref === ref ? p : null;
}
export function returnBrief(doc, t) {
  const saved = S.briefOrigin;
  if (!saved || saved.meeting !== doc.meeting_id || saved.ref !== t.id)
    return null;
  return div(
    "row wrap archive-return",
    btn(
      "返回会前简报",
      () => {
        S.restoreBrief = saved;
        navigate("brief/" + saved.packet.project_id);
      },
      "plain link sm",
      "back",
    ),
  );
}

function sourceGroup(list, packet, title) {
  const v = list[0];
  return div(
    "brief-source",
    div(
      "row wrap",
      v.meeting_date ? span("brief-date", v.meeting_date) : badge("日期不明"),
      edge(v) && badge(edge(v), "violet"),
      v.historical && badge("历史补查", "blue"),
      span("muted flow-text", v.title),
    ),
    list.map((hit) =>
      btn(
        [
          badge(
            labels[hit.kind] || "原话",
            ["condition", "pending", "changes", "reference_short"].includes(
              hit.kind,
            )
              ? "gold"
              : "sea",
          ),
          div(
            "stack-tight",
            hit.speaker && span("muted tiny", hit.speaker),
            h("p", "flow-text", hit.text),
            hit.remaining_lines > 0 &&
              sub(
                "同一议题另有 " + hit.remaining_lines + " 条记录，请查原文。",
              ),
          ),
          icon("right", 15),
        ],
        () => visit(hit, packet, title),
        "brief-hit",
      ),
    ),
  );
}
function evidenceGroup(t, data, packet) {
  const by = new Map();
  for (const hit of t.evidence) {
    if (!by.has(hit.meeting_id)) by.set(hit.meeting_id, []);
    by.get(hit.meeting_id).push(hit);
  }
  const block = div(
    "brief-topic",
    titleRow(
      t.title,
      badge(by.size + " 场 · " + t.evidence.length + " 处"),
      "flag",
    ),
    coverage(t) && sub(coverage(t)),
    t.more_records > 0 &&
      data.scope.supplement &&
      btn(
        "查看此编号的全部记录",
        () =>
          openArchive({
            project_id: packet.project_id,
            mode: "exact",
            query: t.title,
            brief: { packet, title: t.title },
          }),
        "btn sm",
        "search",
      ),
    t.evidence.length
      ? [...by.values()].map((rows) => sourceGroup(rows, packet, t.title))
      : sub(
          t.direct_only
            ? "所查范围没有提及该完整编号。"
            : "所查会议中没有定位到相关原话，请在会上补充确认。",
        ),
  );
  block.dataset.topic = t.title;
  return block;
}

function briefCard(data, packet) {
  const sections = data.topics.map((t) => evidenceGroup(t, data, packet));
  const human = data.decisions.filter((d) => d.status === "active");
  return group(
    div(
      "brief-banner",
      group(
        h("h2", {}, data.project + " · 会前简报"),
        sub(
          data.date +
            " · " +
            data.timezone +
            " · 已查阅 " +
            data.meetings.length +
            " / " +
            data.total +
            " 场未归档会议",
        ),
      ),
      div(
        "row wrap",
        btn("复制简报", () => copy(compose(data)), "btn sm", "copy"),
        btn(
          "下载",
          () =>
            saveFile(
              data.project + "-会前简报.md",
              compose(data, true),
              "text/markdown",
            ),
          "btn sm",
          "download",
        ),
      ),
    ),
    h(
      "details",
      "details brief-scope",
      h("summary", {}, description(data)),
      data.meetings.map((v) =>
        div(
          "row wrap",
          badge(
            data.scope.historical.includes(v.meeting_id)
              ? "历史补查"
              : data.scope.explicit
                ? "手动选择"
                : "近期",
          ),
          sub(date(v.meeting_date) + " · " + v.title),
        ),
      ),
    ),
    earlierNotice(data, packet),
    sections.length > 1 &&
      h(
        "nav",
        { "aria-label": "跳到简报议题", class: "brief-jumps" },
        data.topics.map((t, index) =>
          btn(
            [span("code", String(index + 1)), span("ellipsis", t.title)],
            () =>
              sections[index].scrollIntoView({
                behavior: "smooth",
                block: "start",
              }),
            "btn sm",
            null,
            {
              title: t.title,
              "aria-label": "跳到议题 " + (index + 1) + " " + t.title,
            },
          ),
        ),
      ),
    data.prompts.length > 0 &&
      div(
        "suggest-box",
        titleRow("建议追问", null, "spark"),
        data.prompts.map((p) => h("p", "flow-text", "· " + p.text)),
      ),
    sections,
    human.length > 0 &&
      group(
        titleRow("已记录的项目决定", null, "done"),
        human.map((d) =>
          row(
            badge(d.supersedes_id ? "已更新" : "有效", "sea"),
            span("flow-text", d.title),
          ),
        ),
      ),
    titleRow("需要跟进", badge(data.tasks.length + " 项"), "checked"),
    data.tasks.length
      ? data.tasks.map((t) =>
          btn(
            [
              h("strong", {}, t.owner),
              span("flow-text", t.title),
              spacer(),
              badge(
                t.overdue ? "逾期" : statuses[t.status],
                t.overdue || t.status === "blocked" ? "gold" : "sea",
              ),
            ],
            () => editTask(t),
            "search-hit",
          ),
        )
      : sub("所查会议中暂无未完成任务。"),
  );
}
export function briefPage() {
  const previous = S.restoreBrief;
  S.restoreBrief = null;
  if (!S.projects.length)
    return div(
      "directory",
      h("h1", {}, "会前简报"),
      empty(
        "先选择一组相关会议",
        "创建项目并归入会议后，可以按议题查找原话和下次讨论要问的问题。",
        primary("新建项目", () => newProject(), "plus"),
        "folder",
      ),
    );
  const pid =
    S.projects.find((p) => p.project_id === S.id)?.project_id ||
    S.projects[0].project_id;
  const saved = previous?.packet.project_id === pid ? previous.packet : null;
  const project = select(
    S.projects.map((p) => [p.project_id, p.name]),
    pid,
    { "aria-label": "选择项目" },
  );
  const topics = h("textarea", {
    rows: 3,
    placeholder: "灰度发布\n门店验收\nteam/project#42",
    maxlength: 1930,
    value: saved?.topics.join("\n") || "",
  });
  const scope = div("scope-list");
  const hintText = sub("");
  const supplement = choice(
    "按议题补查更早的会议",
    saved ? saved.include_history : true,
    reset,
  );
  const output = div("brief-body");
  let checks = [],
    token = 0,
    controller;
  const manualSummary = h("summary", {}, "指定历史会议");
  const list = h(
    "details",
    { class: "details", open: !!saved?.meeting_ids.length },
    manualSummary,
    scope,
  );
  const generateButton = primary("生成会前简报", () => generate(), "spark");
  const getSelected = () =>
    checks.filter((c) => c.box.checked).map((c) => c.id);
  function reset() {
    token++;
    controller?.abort();
    generateButton.disabled = false;
    output.replaceChildren();
    const count = getSelected().length;
    manualSummary.textContent = count
      ? "仅查看已指定的 " + count + " 场会议"
      : "指定历史会议 · 默认最近 12 场";
    if (!supplement.node.disabled && count) {
      supplement.node.dataset.previous = String(supplement.node.checked);
      supplement.node.checked = false;
    } else if (supplement.node.disabled && !count) {
      supplement.node.checked = supplement.node.dataset.previous === "true";
    }
    supplement.node.disabled = !!count;
    hintText.textContent = count
      ? "只读已勾选的会议。取消全部选择后才可补查。"
      : supplement.node.checked
        ? "填写议题后，保留最近 12 场，另从本项目未归档会议中补查最多 12 场。任务和决定按近期范围整理。"
        : "仅看最近 12 场未归档会议。";
  }
  function rebuild(picked = []) {
    checks = [];
    const meetings = S.meetings
      .filter((m) => m.project_id === project.value && !m.archived)
      .sort((a, b) =>
        (b.meeting_date || "").localeCompare(a.meeting_date || ""),
      );
    scope.replaceChildren(
      ...meetings.map((m) => {
        const tick = choice(
          date(m.meeting_date) + " · " + m.title,
          picked.includes(m.meeting_id),
          reset,
        );
        checks.push({ id: m.meeting_id, box: tick.node });
        return tick.view;
      }),
    );
    if (!meetings.length)
      scope.append(
        sub("暂无未归档会议。"),
        btn("导入到此项目", () => openImport(project.value), "btn sm", "plus"),
      );
    reset();
  }
  async function generate(focus, review = null) {
    if (!checks.length) return openImport(project.value);
    const meeting_ids = getSelected();
    const lines = topics.value
      .split("\n")
      .map((t) => t.trim())
      .filter(Boolean);
    if (
      lines.length > 6 ||
      lines.some((t) => Array.from(t).length > 160) ||
      meeting_ids.length > 24
    )
      return toast(
        "每次最多 6 个议题，每个不超过 160 字，最多指定 24 场会议。",
        true,
      );
    const packet = {
      project_id: project.value,
      meeting_ids,
      topics: lines,
      include_history: !meeting_ids.length && supplement.node.checked,
      timezone:
        Intl.DateTimeFormat().resolvedOptions().timeZone || "Asia/Shanghai",
    };
    const here = ++token;
    controller = new AbortController();
    generateButton.disabled = true;
    output.replaceChildren(sub("正在本机整理所选会议…"));
    try {
      const data = await api("/brief", packet, "POST", controller.signal);
      if (token !== here || !output.isConnected) return;
      output.replaceChildren(briefCard(data, packet));
      if (review && data.earlier_open && !data.scope.explicit)
        openEarlier(packet, review);
      const element = [...output.querySelectorAll(".brief-topic")].find(
        (n) => n.dataset.topic === focus,
      );
      (element || output).scrollIntoView({
        behavior: "smooth",
        block: "start",
      });
    } catch (err) {
      if (here === token && output.isConnected && err.name !== "AbortError") {
        output.replaceChildren();
        showError(err);
      }
    } finally {
      if (here === token) generateButton.disabled = false;
    }
  }
  project.onchange = () => rebuild();
  topics.oninput = reset;
  rebuild(saved?.meeting_ids || []);
  if (saved) {
    if (getSelected().length !== saved.meeting_ids.length) {
      output.append(hint("指定会议已变化。请重新核对范围后再生成。", "alert"));
    } else {
      const current = token;
      requestAnimationFrame(() => {
        if (output.isConnected && token === current)
          generate(previous.title, previous.review);
      });
    }
  }
  return div(
    "directory",
    h("h1", {}, "会前简报"),
    sub(
      "按议题回看相关会议，带着未完成的行动和需要核对的问题开会。仅在本地整理。",
    ),
    div(
      "panel-form",
      label("项目", project),
      label(
        "本次议题（可选）",
        topics,
        "一行一个，最多 6 个。可输入完整议题名、GitHub 工单链接或 组织/仓库#编号。不会打开外部链接。",
      ),
      div("brief-option", supplement.view, hintText),
      list,
      row(spacer(), generateButton),
    ),
    output,
  );
}
