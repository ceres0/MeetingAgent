import {
  S,
  active,
  api,
  badge,
  btn,
  choice,
  copy,
  div,
  empty,
  group,
  h,
  hint,
  icon,
  input,
  label,
  navigate,
  primary,
  select,
  showError,
  spacer,
  span,
  statuses,
  sub,
  toast,
} from "./ui.js";
import { newProject, openImport } from "./intake.js";

const standard = "核对未完成的承诺，整理下次例会要追问的问题";
const verdicts = {
  waiting: "前提待确认",
  closed: "登记已关闭",
  reopened: "登记已重开",
  reported: "有人报告完成",
  in_progress: "提及进展",
  blocked: "提及阻塞",
  gap: "缺少后续证据",
  mention: "同名提及",
  conflict: "说法有差异",
  undated: "先后未明",
  unverified: "依据未查完",
  unassigned: "分工待复核",
};
const parts = {
  origin: "原始分工",
  record: "登记信息",
  notice: "状态通知",
  mention: "相关发言",
  reply: "相邻答复",
  bridge: "同段提及",
  label: "行首标签",
  candidate: "承诺线索",
};

export function fromInquiry(doc, ref) {
  const saved = S.pendingInquiry;
  S.pendingInquiry = null;
  S.inquiryOrigin =
    saved && doc && saved.meeting === doc.meeting_id && saved.ref === ref
      ? saved
      : null;
}
export function returnInquiry(doc, t) {
  const item = S.inquiryOrigin;
  if (!item || item.meeting !== doc.meeting_id || item.ref !== t.id)
    return null;
  return div(
    "row wrap archive-return",
    btn(
      "返回跨会调查",
      () => {
        S.resumeInquiry = item.request;
        navigate("inquiry/" + item.request.project_id);
      },
      "plain link sm",
      "back",
    ),
    item.revision !== doc.content_revision &&
      badge("原话有更新，返回后将重新核对", "gold"),
  );
}

function evidence(hit, packet) {
  const name =
    hit.edge === "latest"
      ? "最近提及"
      : hit.edge === "earliest"
        ? "最早提及"
        : parts[hit.kind] || "原话";
  return btn(
    [
      div(
        "stack-tight",
        div(
          "row wrap",
          badge(name, hit.kind === "origin" ? "violet" : "sea"),
          hit.kind === "label" && hit.edge && badge("只命中行首标签", "gold"),
          hit.kind === "reply" &&
            badge(
              hit.same_owner_label ? "与负责人同名" : "责任人未核实",
              "gold",
            ),
          span(
            "muted tiny",
            hit.meeting_date || "日期未知",
            " · ",
            hit.title,
            " · 第 ",
            hit.ref.slice(1),
            " 段",
          ),
        ),
        h("p", "flow-text", hit.speaker && hit.speaker + "　", hit.text),
      ),
      icon("right", 15),
    ],
    () => {
      S.pendingInquiry = {
        request: packet,
        meeting: hit.meeting_id,
        ref: hit.ref,
        revision: hit.content_revision,
      };
      navigate("meetings/" + hit.meeting_id + "/transcript/" + hit.ref);
    },
    "brief-hit inquiry-hit",
  );
}

function trace(result) {
  const c = result.coverage;
  return h(
    "details",
    "inquiry-trace",
    h("summary", {}, "查看调查过程 · ", c.steps, " / ", c.max_steps, " 步"),
    h(
      "ol",
      {},
      result.trace.map((t, i) =>
        h(
          "li",
          {},
          span("trace-step", String(i + 1)),
          div(
            "stack-tight",
            div(
              "row wrap",
              h("strong", {}, t.label),
              badge(t.selected_by === "model" ? "本机模型" : "本地策略"),
            ),
            sub(
              t.reason +
                " 找到 " +
                t.hits +
                " 条，新读 " +
                t.documents +
                " 场。",
            ),
          ),
        ),
      ),
    ),
    sub(
      "在选定范围内预筛 " +
        c.text_prefilter +
        " 场，实际打开 " +
        c.documents_read +
        " 场。每份材料只计一次。",
    ),
    result.focus === "timeline" &&
      sub(
        "在同一份候选索引上查找 " +
          c.filter_passes +
          " 次，只返回首尾日期的依据。",
      ),
    result.planner.calls > 0 &&
      sub(
        "本机模型选择工具 " +
          result.planner.calls +
          " 次。" +
          (result.planner.fallback
            ? "一次选择未能确定，后续改用本地策略。"
            : ""),
      ),
    c.co_mentions > 0 &&
      sub(
        "同段提到 " +
          c.co_mentions +
          " 个其他工单，继续追查 " +
          c.links_tried +
          " 个。只查会议库，没有打开外部链接。",
      ),
  );
}

function answer(result, packet, compare) {
  const c = result.coverage;
  const header = div(
    "inquiry-outcome",
    div(
      "row wrap",
      icon("target", 19),
      h(
        "h2",
        {},
        result.state === "clarify"
          ? "需要补充线索"
          : result.state === "partial"
            ? "已核对部分线索"
            : "调查结果",
      ),
      spacer(),
      badge("范围内 " + c.meetings + " 场", "violet"),
      badge("只读", "sea"),
    ),
    sub(result.message),
    result.focus === "locate" &&
      result.subject &&
      c.meetings > 1 &&
      div(
        "stack-tight",
        sub(
          result.trace.some((step) => step.selected_by === "model")
            ? "本机模型只选了一个时间方向。也可以直接查看首尾两次记录。"
            : "想看另一个时间方向？可在原查阅范围内再查一次。",
        ),
        btn("在原范围对照首尾", compare, "btn sm", "history"),
      ),
    result.focus === "timeline" &&
      c.undated > 0 &&
      sub("另有 " + c.undated + " 场未标日期，未用于判定先后。"),
    result.focus === "timeline" &&
      c.timeline_complete &&
      result.evidence.length === 1 &&
      sub("只在一个日期找到匹配。相同日期不推断先后。"),
    result.trace.length > 0 && trace(result),
  );
  const list = result.findings.map((item) => {
    const uncertain = [
      "conflict",
      "undated",
      "waiting",
      "unverified",
      "unassigned",
      "blocked",
    ].includes(item.verdict);
    return h(
      "article",
      "inquiry-item",
      div(
        "row wrap",
        badge(verdicts[item.verdict], uncertain ? "gold" : "blue"),
        item.identity && badge(item.identity),
      ),
      h("h3", "flow-text", item.title),
      sub(
        [
          item.owner || "负责人未定",
          "任务表仍为" + (statuses[item.status] || "未完成"),
          item.due_date && "期限 " + item.due_date,
        ]
          .filter(Boolean)
          .join(" · "),
      ),
      h("p", "inquiry-question", item.question),
      item.evidence.map((x) => evidence(x, packet)),
    );
  });
  const questions = result.questions;
  return group(
    header,
    result.findings.length > 0 && div("inquiry-cards", list),
    result.evidence.length > 0 &&
      group(
        h("h2", "section-title", result.subject + " · 原话"),
        result.evidence.map((x) => evidence(x, packet)),
      ),
    result.clues.length > 0 &&
      group(
        h("h2", "section-title", "尚未建成任务的线索"),
        sub("请先回看原话，确认承诺和责任人。"),
        result.clues.map((x) => evidence(x, packet)),
      ),
    result.related.map((link) =>
      div(
        "inquiry-item",
        h("h3", "flow-text", "关联线索 · " + link.subject),
        sub("两个编号曾在同一段出现。以下另列单独提及关联编号的其他会议。"),
        evidence(link.via, packet),
        link.evidence.map((x) => evidence(x, packet)),
      ),
    ),
    questions.length > 0 &&
      div(
        "suggest-box inquiry-prompts",
        div(
          "row wrap",
          h("h2", "section-title", "下次会议可以问"),
          spacer(),
          btn(
            "复制追问",
            () => copy(questions.map((q, i) => i + 1 + ". " + q).join("\n")),
            "btn sm",
            "copy",
          ),
        ),
        h(
          "ol",
          {},
          questions.map((q) => h("li", "flow-text", q)),
        ),
      ),
  );
}

export function inquiryPage() {
  const saved = S.resumeInquiry;
  S.resumeInquiry = null;
  if (!S.projects.length)
    return div(
      "directory",
      h("h1", {}, "跨会调查"),
      empty(
        "先把几场会议放到同一个项目",
        "在项目内核对承诺、变化和后续发言。",
        primary("新建项目", () => newProject(), "plus"),
        "folder",
      ),
    );
  const pid =
    S.projects.find((p) => p.project_id === S.id)?.project_id ||
    S.projects[0].project_id;
  const resume = saved?.project_id === pid ? saved : null;
  const project = select(
    S.projects.map((p) => [p.project_id, p.name]),
    pid,
    { "aria-label": "调查项目" },
  );
  const goal = h("textarea", {
    rows: 2,
    maxlength: 360,
    value: resume?.goal || standard,
    "aria-label": "调查目标",
  });
  const focus = select(
    [
      ["investigate", "跨会查证"],
      ["locate", "定位一处原话"],
      ["timeline", "对照首尾记录"],
    ],
    resume?.focus || "investigate",
    { "aria-label": "调查方式" },
  );
  const subject = input(resume?.subject || "", {
    maxlength: 160,
    placeholder: "例如 灰度发布、ACTION-72、team/repo#42",
    "aria-label": "指定主题",
  });
  const tasks = select([], "", { "aria-label": "聚焦任务" });
  const planner = select(
    [
      ["auto", "自动选择"],
      ["local", "只用本地策略"],
      ...(S.planner_available ? [["model", "优先本机模型"]] : []),
    ],
    resume?.planner || "auto",
    { "aria-label": "规划方式" },
  );
  const budget = select(
    [1, 2, 3, 5, 8, 10, 14].map((n) => [String(n), n + " 步"]),
    String(resume?.max_steps || 10),
    { "aria-label": "最多步骤" },
  );
  const choices = div("scope-list");
  const summary = h("summary", {}, "调整查阅范围");
  const help = sub("");
  const range = sub("");
  const output = div("brief-body inquiry-output");
  const run = primary("开始调查", submit, "spark");
  const settings = h(
    "details",
    { class: "details inquiry-options", open: !!resume?.meeting_ids.length },
    summary,
    group(
      div(
        "investigate-pair",
        label("聚焦一项未完成任务", tasks),
        label("最多步骤", budget),
      ),
      label(
        "工具选择",
        planner,
        S.planner_available
          ? "只使用本机已加载的模型。"
          : "未加载本机规划模型，自动使用本地策略。",
      ),
      range,
      choices,
    ),
  );
  let boxes = [],
    sequence = 0,
    controller;
  const selected = () => boxes.filter((x) => x.checked).map((x) => x.value);
  function reset() {
    sequence++;
    controller?.abort();
    run.disabled = false;
    output.replaceChildren();
    const ids = selected();
    summary.textContent =
      (ids.length ? "指定 " + ids.length + " 场" : boxes.length + " 场可查") +
      " · 任务、范围和步骤";
    range.textContent = ids.length
      ? "只查勾选的会议，重复点击可取消。"
      : "未勾选时在当前项目内查找。最多指定 24 场。";
    const locate = focus.value !== "investigate";
    if (locate || subject.value.trim()) tasks.value = "";
    tasks.disabled = locate || !!subject.value.trim();
    subject.disabled = !!tasks.value;
    help.textContent =
      focus.value === "timeline"
        ? "输入主题或完整编号，对照它最早与最近出现的日期。仅查会议，不读任务表。"
        : locate
          ? "请写明想查最早依据还是最近进展，填写主题后只返回一处原话。"
          : "按需核对任务、查阅原话和后续记录。填写工单号并在目标里写“追查关联”，可继续查其他工单。";
  }
  function rebuild(initial = false) {
    const meetings = S.meetings
      .filter((m) => m.project_id === project.value && !m.archived)
      .sort((a, b) =>
        (b.meeting_date || "").localeCompare(a.meeting_date || ""),
      );
    boxes = [];
    choices.replaceChildren(
      ...meetings.map((m) => {
        const item = choice(
          (m.meeting_date || "日期未知") + " · " + m.title,
          initial && !!resume?.meeting_ids.includes(m.meeting_id),
          reset,
        );
        item.node.value = m.meeting_id;
        boxes.push(item.node);
        return item.view;
      }),
    );
    tasks.replaceChildren(
      h("option", { value: "" }, "自动选择，最多 5 项"),
      ...S.tasks
        .filter(
          (t) =>
            active(t) && meetings.some((m) => m.meeting_id === t.meeting_id),
        )
        .map((t) =>
          h(
            "option",
            { value: t.task_id },
            (t.owner || "未分配") + " · " + t.title,
          ),
        ),
    );
    if (initial && resume?.task_id) tasks.value = resume.task_id;
    reset();
  }
  function sample(text, mode = "investigate", topic = "") {
    goal.value = text;
    subject.value = topic;
    focus.value = mode;
    tasks.value = "";
    reset();
    if (mode !== "investigate" && !topic) subject.focus();
    else goal.focus();
  }
  async function submit() {
    if (!boxes.length) return openImport(project.value);
    if (!goal.value.trim()) return goal.focus();
    if (
      focus.value === "timeline" &&
      !subject.value.trim() &&
      !/[「“《"]|#\d+|ACTION-\d+|github\.com\//i.test(goal.value)
    ) {
      toast("请填写要对照的主题或工单号。", true);
      return subject.focus();
    }
    if (selected().length > 24) return toast("请指定不超过 24 场会议。", true);
    if (
      tasks.value &&
      selected().length &&
      !selected().includes(
        S.tasks.find((t) => t.task_id === tasks.value)?.meeting_id,
      )
    )
      return toast("请将任务来源会议加入选定范围。", true);
    const packet = {
      goal: goal.value.trim(),
      project_id: project.value,
      subject: subject.value.trim(),
      task_id: tasks.value || null,
      max_steps: Number(budget.value),
      meeting_ids: selected(),
      planner: planner.value,
      focus: focus.value,
    };
    const seq = ++sequence;
    controller = new AbortController();
    run.disabled = true;
    output.replaceChildren(sub("正在本机核对会议和任务…"));
    try {
      const data = await api("/investigate", packet, "POST", controller.signal);
      if (seq !== sequence || !output.isConnected) return;
      output.replaceChildren(
        answer(data, packet, () => {
          // Keep the goal verbatim: it may specify a narrower time range.
          focus.value = "timeline";
          reset();
          return submit();
        }),
      );
      output.scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (err) {
      if (seq === sequence && output.isConnected && err.name !== "AbortError") {
        output.replaceChildren(
          hint("没有完成这次调查，请重新核对会议范围。", "alert"),
        );
        showError(err);
      }
    } finally {
      if (seq === sequence) run.disabled = false;
    }
  }
  project.onchange = () => {
    subject.value = "";
    rebuild();
  };
  for (const field of [tasks, planner, budget]) field.onchange = reset;
  focus.onchange = () => {
    const defaults = {
      investigate: standard,
      locate: "找到最早提及的原话",
      timeline: "对照第一次与最后一次提及的原话",
    };
    if (Object.values(defaults).includes(goal.value))
      goal.value = defaults[focus.value];
    reset();
  };
  goal.oninput = subject.oninput = reset;
  rebuild(true);
  if (resume) {
    if (
      selected().length !== resume.meeting_ids.length ||
      (resume.task_id && tasks.value !== resume.task_id) ||
      !planner.value
    )
      output.append(hint("原来的范围或任务已变化，请确认后再查。", "alert"));
    else
      requestAnimationFrame(() => {
        if (output.isConnected) submit();
      });
  }
  return div(
    "directory investigation",
    div(
      "title-row",
      h("h1", {}, "跨会调查"),
      spacer(),
      badge("本机只读", "sea"),
    ),
    sub("给一个目标，按线索查证。每条结果都能点回原话，不会自动更新任务。"),
    div(
      "panel-form inquiry-form",
      div("investigate-pair", label("项目", project), label("调查方式", focus)),
      label("这次想查什么？", goal),
      div(
        "row wrap inquiry-samples",
        btn("核对承诺", () => sample(standard), "plain link sm", "checked"),
        btn(
          "只看阻塞",
          () => sample("只查阻塞的任务，需要谁确认前提？"),
          "plain link sm",
          "flag",
        ),
        btn(
          "找最早依据",
          () => sample("找到最早提及的原话", "locate", subject.value),
          "plain link sm",
          "history",
        ),
        btn(
          "对照首尾",
          () =>
            sample("对照第一次与最后一次提及的原话", "timeline", subject.value),
          "plain link sm",
          "calendar",
        ),
        btn(
          "追查关联",
          () =>
            sample(
              "核对原始与最近记录，追查关联工单",
              "investigate",
              subject.value,
            ),
          "plain link sm",
          "link",
        ),
      ),
      label("指定主题、登记号或工单号（可选）", subject),
      help,
      settings,
      div(
        "row wrap",
        span("muted tiny", "原文与调查过程仅在本机查阅"),
        spacer(),
        run,
      ),
    ),
    output,
  );
}
