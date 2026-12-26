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
  active,
  link,
  empty,
  titleRow,
  projectName,
  meetingName,
  showError,
} from "./ui.js";
import { openImport, newProject, projectInput } from "./intake.js";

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
  api("/projects/" + S.id + "/decisions")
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
