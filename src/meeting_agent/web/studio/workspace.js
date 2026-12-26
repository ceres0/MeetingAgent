import {
  S,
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
  api,
  product,
  toast,
  navigate,
  reload,
  hint,
  date,
  badge,
  fieldError,
  spacer,
  statuses,
  choice,
  active,
  saveFile,
  link,
  copy,
  empty,
  spinner,
  titleRow,
  projectName,
  meetingName,
  showError,
} from "./ui.js";
import { openImport, newProject, projectInput } from "./intake.js";
import { editTask } from "./tasks.js";

function meetingRow(m) {
  return div(
    "meeting-line",
    btn(
      [
        span("meeting-glyph", icon("sound", 19)),
        div(
          "meeting-list-title",
          h("strong", "ellipsis", m.title),
          sub(
            date(m.meeting_date) +
              " · " +
              m.char_count.toLocaleString() +
              " 字",
          ),
        ),
        m.project_id && badge(projectName(m.project_id), "project-chip"),
        spacer(),
        span(
          "desktop-only muted",
          m.segment_count ? m.segment_count + " 段发言" : "",
        ),
      ],
      () => navigate("meetings/" + m.meeting_id),
      "meeting-open",
    ),
    ib(
      "star",
      m.pinned ? "取消收藏" : "收藏会议",
      async () => {
        await api(
          "/meetings/" + m.meeting_id + "/flags",
          { pinned: !m.pinned },
          "PATCH",
        );
        reload();
      },
      m.pinned ? "starred" : "",
    ),
    ib("archive", m.archived ? "移回会议库" : "归档会议", async () => {
      await api(
        "/meetings/" + m.meeting_id + "/flags",
        { archived: !m.archived },
        "PATCH",
      );
      reload();
      toast(m.archived ? "已移回会议库" : "已归档，可在归档列表中恢复");
    }),
  );
}
export function library(project = null) {
  const items = S.meetings.filter(
    (m) => !project || m.project_id === project.project_id,
  );
  const query = input(S.libraryQuery || "", {
    type: "search",
    placeholder: "按会议名称筛选",
    "aria-label": "按会议名称筛选",
  });
  const selectProject = projectInput(S.libraryProject || "", "全部项目", {
    "aria-label": "所属项目",
  });
  const dateSort = select(
    [
      ["new", "最近导入"],
      ["date", "按会议日期"],
      ["old", "最早导入"],
    ],
    S.sort || "new",
    { "aria-label": "会议排序" },
  );
  const chips = div("chips");
  const list = div("meeting-list");
  const update = () => {
    S.libraryQuery = query.value;
    S.libraryProject = selectProject.value;
    S.sort = dateSort.value;
    const visible = items.filter(
      (m) =>
        m.title.toLowerCase().includes(query.value.toLowerCase().trim()) &&
        (project ||
          !selectProject.value ||
          m.project_id === selectProject.value),
    );
    const choices = [
      ["all", "全部会议", (m) => !m.archived],
      ["favorites", "已收藏", (m) => m.pinned && !m.archived],
      ["archive", "已归档", (m) => m.archived],
    ];
    const filter = S.libraryFilter || "all";
    chips.replaceChildren(
      ...choices.map(([key, name, test]) =>
        btn(
          [name, span("count", visible.filter(test).length)],
          () => {
            S.libraryFilter = key;
            update();
          },
          "chip " + (filter === key ? "active" : ""),
        ),
      ),
    );
    const shown = visible.filter(choices.find((c) => c[0] === filter)[2]);
    if (S.sort === "date")
      shown.sort((a, b) =>
        (b.meeting_date || "").localeCompare(a.meeting_date || ""),
      );
    if (S.sort === "old") shown.reverse();
    list.replaceChildren(...shown.map(meetingRow));
    if (!shown.length)
      list.append(
        empty(
          items.length ? "当前筛选下没有会议" : "把第一场会议放到这里",
          items.length
            ? "切换分类，或更换名称试试。"
            : "导入已有转写，或在合成示例中体验纪要核对和发言回看。",
          items.length
            ? null
            : row(
                btn(
                  "打开示例",
                  () => navigate("meetings/sample"),
                  "btn",
                  "sound",
                ),
                primary(
                  "导入会议",
                  () => openImport(project?.project_id),
                  "plus",
                ),
              ),
          "library",
        ),
      );
  };
  query.oninput = update;
  selectProject.onchange = update;
  dateSort.onchange = update;
  update();
  const body = [
    div("filters", query, !project && selectProject, dateSort),
    chips,
    list,
  ];
  if (project) return group(...body);
  return div(
    "directory",
    div(
      "title-row",
      h("h1", {}, "会议库"),
      primary("导入会议", () => openImport(), "plus"),
    ),
    sub("集中管理本地转写、纪要和行动。"),
    body,
    items.length > 0 &&
      btn(
        "打开合成示例",
        () => navigate("meetings/sample"),
        "plain link sm",
        "sound",
      ),
  );
}

export function searchBox() {
  let timer = null,
    token = 0;
  const output = div("search-results");
  const query = input("", {
    type: "search",
    autofocus: true,
    placeholder: "搜索会议、发言人或原文关键词…",
    maxlength: 200,
    "aria-label": "全局搜索",
  });
  const scope = projectInput("", "所有项目", { "aria-label": "搜索范围" });
  const run = async (offset = 0) => {
    const ticket = ++token;
    const q = query.value.trim();
    if (!q) {
      output.replaceChildren(
        sub("最近导入"),
        ...S.meetings
          .filter((m) => !m.archived)
          .slice(0, 5)
          .map((m) =>
            btn(
              [icon("file", 16), span("ellipsis", m.title)],
              () => navigate("meetings/" + m.meeting_id),
              "search-hit",
            ),
          ),
        btn(
          [icon("sound", 16), "拾光 App 2.4 发布评审", badge("示例")],
          () => navigate("meetings/sample"),
          "search-hit",
        ),
      );
      return;
    }
    output.replaceChildren(spinner("正在检索原文…"));
    try {
      const result = await api("/search", {
        query: q,
        project_id: scope.value || null,
        offset,
      });
      if (ticket !== token) return;
      const tasks = S.tasks.filter(
        (t) =>
          (!scope.value || t.project_id === scope.value) &&
          (t.title + t.owner).toLowerCase().includes(q.toLowerCase()),
      );
      output.replaceChildren(
        row(
          sub(
            "已查本页 " +
              result.checked +
              " 场 · 共 " +
              result.total +
              " 场未归档会议",
          ),
        ),
        ...tasks
          .slice(0, 5)
          .map((t) =>
            btn(
              [
                icon("checked", 16),
                span("ellipsis", t.title + " · " + t.owner),
                badge("任务"),
              ],
              () => editTask(t),
              "search-hit",
            ),
          ),
        ...result.meetings.map((m) =>
          div(
            "search-section",
            btn(
              [
                icon("file", 16),
                span("ellipsis", m.title),
                badge(m.exact ? "命中" : "相关"),
              ],
              () => navigate("meetings/" + m.meeting_id),
              "search-hit",
            ),
            m.hits.map((t) =>
              btn(
                [
                  h("strong", {}, t.speaker || "发言"),
                  span("line-clamp", t.text),
                ],
                () =>
                  navigate("meetings/" + m.meeting_id + "/transcript/" + t.ref),
                "search-excerpt",
              ),
            ),
          ),
        ),
        ...(!tasks.length && !result.meetings.length
          ? [
              empty(
                "未找到匹配的结果",
                "尝试其他词，或更换项目范围。",
                null,
                "search",
              ),
            ]
          : []),
        row(
          offset > 0 && btn("上一页", () => run(offset - 40), "btn sm"),
          spacer(),
          offset + 40 < result.total &&
            btn("下一页", () => run(offset + 40), "btn sm"),
        ),
      );
    } catch (err) {
      if (ticket === token) showError(err);
    }
  };
  query.oninput = () => {
    token++;
    clearTimeout(timer);
    timer = setTimeout(() => run(), 180);
  };
  scope.onchange = () => run();
  query.onkeydown = (e) => {
    if (e.key === "Enter" && !e.isComposing) {
      clearTimeout(timer);
      run();
    }
  };
  modal("搜索工作区", div("filters", query, scope), output);
  run();
}

function decision(project, old) {
  const meetings = S.meetings.filter(
    (m) => m.project_id === project.project_id && !m.archived,
  );
  const source = select(
    meetings.map((m) => [m.meeting_id, m.title]),
    meetings[0]?.meeting_id,
  );
  const title = input("", {
    autofocus: true,
    placeholder: "明确记录已达成的决定",
    maxlength: 200,
  });
  const detail = h("textarea", {
    rows: 3,
    maxlength: 10000,
    placeholder: "写下理由或限制条件",
  });
  const save = async () => {
    if (!source.value || !title.value.trim())
      return fieldError("请选择来源会议并填写决定。");
    await product("/projects/" + project.project_id + "/decisions", {
      meeting_id: source.value,
      title: title.value,
      detail: detail.value,
      supersedes_id: old?.decision_id || null,
    });
    closeModal();
    reload();
    toast("已保存项目决定");
  };
  modal(
    old ? "更新决定" : "记录决定",
    old && hint("原决定将标为历史记录：" + old.title, "history"),
    label("来源会议", source),
    label("决定", title),
    label("补充说明", detail),
    buttons(btn("取消", closeModal), primary("保存决定", save, "check")),
  );
}
function briefCard(data) {
  const human = data.decisions.filter((d) => d.status === "active");
  const copyText = () =>
    [
      "# " + data.project + " · 会前简报",
      data.date +
        " · 查阅 " +
        data.meetings.length +
        " / " +
        data.total +
        " 场未归档会议",
      "",
      ...data.topics.flatMap((t) => [
        "## " + t.title,
        ...t.evidence.map(
          (v) =>
            "- " +
            v.text +
            "（" +
            v.title +
            " · " +
            (v.speaker || "未标注") +
            " · " +
            v.ref +
            "）",
        ),
      ]),
      "## 已记录决定",
      ...human.map(
        (t) => "- " + t.title + "（" + meetingName(t.meeting_id) + "）",
      ),
      "## 未完成行动",
      ...data.tasks.map(
        (t) =>
          "- " +
          t.owner +
          " · " +
          t.title +
          " · " +
          (t.due_date || "日期未定") +
          " · " +
          statuses[t.status],
      ),
      "## 建议追问",
      ...data.prompts.map((p) => "- " + p.text),
    ].join("\n");
  const labels = {
    decisions: "决定",
    actions: "行动",
    proposals: "建议",
    risks: "风险",
    changes: "变更",
    questions: "待确认",
    excerpt: "发言",
  };
  return group(
    div(
      "brief-banner",
      group(
        h("h2", {}, data.project + " · 会前简报"),
        sub(
          data.date +
            " · " +
            data.timezone +
            " · 已查 " +
            data.meetings.length +
            " / " +
            data.total +
            " 场未归档会议",
        ),
      ),
      div(
        "row wrap",
        btn("复制简报", () => copy(copyText()), "btn sm", "copy"),
        btn(
          "下载",
          () =>
            saveFile(
              data.project + "-会前简报.md",
              copyText(),
              "text/markdown",
            ),
          "btn sm",
          "download",
        ),
      ),
    ),
    data.prompts.length > 0 &&
      div(
        "suggest-box",
        titleRow("建议追问", null, "spark"),
        data.prompts.map((p) => h("p", "flow-text", "· " + p.text)),
      ),
    data.topics.map((t) =>
      group(
        titleRow(t.title, badge(t.evidence.length + " 条相关发言"), "flag"),
        t.evidence.length
          ? t.evidence.map((hit) =>
              btn(
                [
                  div(
                    "stack-tight",
                    row(
                      badge(
                        labels[hit.kind],
                        hit.kind === "changes" ? "gold" : "violet",
                      ),
                      span(
                        "muted ellipsis",
                        (hit.meeting_date || "日期未知") +
                          " · " +
                          hit.title +
                          " · " +
                          (hit.speaker || "发言"),
                      ),
                    ),
                    h("p", "flow-text", hit.text),
                  ),
                  icon("right", 16),
                ],
                () =>
                  navigate(
                    "meetings/" + hit.meeting_id + "/transcript/" + hit.ref,
                  ),
                "brief-hit",
              ),
            )
          : sub("所查会议中没有定位到相关原话，请在会上补充确认。"),
      ),
    ),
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
    h(
      "details",
      "details",
      h("summary", {}, "本次查阅范围"),
      data.meetings.map((m) => sub(date(m.meeting_date) + " · " + m.title)),
    ),
  );
}

export function briefPage() {
  if (!S.projects.length)
    return div(
      "directory",
      h("h1", {}, "会前简报"),
      empty(
        "先选择一组相关会议",
        "创建项目并归入会议后，可以按议题查找原话和需要带到下一次会议的问题。",
        primary("新建项目", () => newProject(), "plus"),
        "folder",
      ),
    );
  const pid =
    S.projects.find((p) => p.project_id === S.id)?.project_id ||
    S.projects[0].project_id;
  const project = select(
    S.projects.map((p) => [p.project_id, p.name]),
    pid,
    { "aria-label": "选择项目" },
  );
  const scope = div("scope-list");
  const topics = h("textarea", {
    rows: 3,
    placeholder: "每行一个关键词，例如：\n灰度发布\n兼容性测试",
    maxlength: 966,
  });
  const output = div("brief-body");
  let checks = [];
  const rebuild = () => {
    output.replaceChildren();
    checks = [];
    const meetings = S.meetings.filter(
      (m) => m.project_id === project.value && !m.archived,
    );
    scope.replaceChildren(
      ...meetings.map((m) => {
        const tick = choice(date(m.meeting_date) + " · " + m.title);
        checks.push({ id: m.meeting_id, box: tick.node });
        return tick.view;
      }),
    );
    if (!meetings.length)
      scope.append(
        sub("暂无未归档会议。"),
        btn("导入到此项目", () => openImport(project.value), "btn sm", "plus"),
      );
  };
  project.onchange = rebuild;
  rebuild();
  const generate = async () => {
    if (!checks.length) return openImport(project.value);
    const meeting_ids = checks.filter((c) => c.box.checked).map((c) => c.id);
    const lines = topics.value
      .split("\n")
      .map((s) => s.trim())
      .filter(Boolean);
    if (
      lines.length > 6 ||
      lines.some((s) => s.length > 160) ||
      meeting_ids.length > 24
    )
      return toast(
        "每次最多 6 个议题，每个不超过 160 字，最多指定 24 场会议。",
        true,
      );
    const id = project.value;
    const data = await api("/brief", {
      project_id: id,
      meeting_ids,
      topics: lines,
      timezone:
        Intl.DateTimeFormat().resolvedOptions().timeZone || "Asia/Shanghai",
    });
    if (project.value !== id) return;
    output.replaceChildren(briefCard(data));
    output.scrollIntoView({ behavior: "smooth", block: "start" });
  };
  return div(
    "directory",
    h("h1", {}, "会前简报"),
    sub("从项目原话、变更和未完成任务中准备下一次讨论。仅在本地整理。"),
    div(
      "panel-form",
      label("项目", project),
      label(
        "本次议题（可选）",
        topics,
        "留空回顾项目进展。最多 6 项，建议用简短关键词。",
      ),
      h(
        "details",
        "details",
        h("summary", {}, "指定历史会议 · 默认最近 12 场"),
        scope,
      ),
      row(spacer(), primary("生成会前简报", generate, "spark")),
    ),
    output,
  );
}
export function projectsPage() {
  const project = S.projects.find((p) => p.project_id === S.id);
  if (!project)
    return div(
      "directory",
      div(
        "title-row",
        h("h1", {}, "项目空间"),
        primary("新建项目", () => newProject(), "plus"),
      ),
      sub("按项目组织连续会议，追踪决定与后续行动。"),
      S.projects.length
        ? div(
            "project-grid",
            S.projects.map((p, i) =>
              btn(
                [
                  row(
                    span("meeting-glyph", icon("folder", 20)),
                    spacer(),
                    icon("right", 16),
                  ),
                  h("h3", "flow-text", p.name),
                  p.description && sub(p.description),
                  sub(
                    S.meetings.filter((m) => m.project_id === p.project_id)
                      .length +
                      " 场会议 · " +
                      S.tasks.filter(
                        (t) => t.project_id === p.project_id && active(t),
                      ).length +
                      " 项未完成",
                  ),
                ],
                () => navigate("projects/" + p.project_id),
                "project-card",
              ),
            ),
          )
        : empty(
            "项目让会议延续下去",
            "归入历史会议，记录二次决策，准备下一次议程。",
            null,
            "folder",
          ),
    );
  const hasMeetings = S.meetings.some(
    (m) => m.project_id === S.id && !m.archived,
  );
  const free = S.meetings.filter((m) => !m.project_id && !m.archived);
  const attach = () => {
    const selection = select(
      free.map((m) => [m.meeting_id, m.title]),
      free[0].meeting_id,
      { "aria-label": "选择已有会议" },
    );
    modal(
      "关联已有会议",
      selection,
      hint(
        "此会议的已确认任务、引用和标题也将对项目共享链接持有人可见。",
        "alert",
      ),
      buttons(
        btn("取消", closeModal),
        primary(
          "关联会议",
          async () => {
            await product(
              "/projects/" +
                project.project_id +
                "/meetings/" +
                selection.value,
              {},
              "PUT",
            );
            closeModal();
            reload();
            toast("会议已归入项目");
          },
          "link",
        ),
      ),
    );
  };
  const decisions = div("decision-list");
  const ticket = S.loading;
  product("/projects/" + S.id + "/agenda")
    .then((agenda) => {
      if (ticket !== S.loading) return;
      decisions.replaceChildren(
        ...agenda.decisions.map((d) =>
          div(
            "small-card",
            row(
              badge(
                d.status === "active" ? "当前" : "历史",
                d.status === "active" ? "sea" : "",
              ),
              h("strong", "flow-text", d.title),
              spacer(),
              d.status === "active" &&
                hasMeetings &&
                btn(
                  "更新",
                  () => decision(project, d),
                  "plain link sm",
                  "history",
                ),
            ),
            d.detail && sub(d.detail),
            btn(
              meetingName(d.meeting_id),
              () => navigate("meetings/" + d.meeting_id),
              "plain link sm",
              "file",
            ),
          ),
        ),
      );
      if (!agenda.decisions.length)
        decisions.append(
          sub("把经确认的决定登记在这里，更新时保留旧版本和来源。"),
        );
    })
    .catch(showError);
  return div(
    "directory",
    h("h1", "flow-text", project.name),
    project.description && sub(project.description),
    div(
      "row wrap",
      primary("导入会议", () => openImport(project.project_id), "plus"),
      free.length > 0 && btn("关联已有会议", attach, "btn", "link"),
      btn("会前简报", () => navigate("brief/" + S.id), "btn", "spark"),
      link("成员与共享", "/classic#/projects/" + S.id, "plain link sm"),
    ),
    titleRow(
      "项目决定",
      hasMeetings &&
        btn("记录决定", () => decision(project), "plain link sm", "plus"),
      "flag",
    ),
    decisions,
    titleRow("项目会议", null, "library"),
    library(project),
  );
}
