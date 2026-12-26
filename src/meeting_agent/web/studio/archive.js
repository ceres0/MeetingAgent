import {
  S,
  api,
  badge,
  btn,
  date,
  dialog,
  div,
  empty,
  h,
  icon,
  input,
  label,
  modal,
  navigate,
  row,
  showError,
  spacer,
  span,
  spinner,
  stamp,
  sub,
} from "./ui.js";
import { projectInput } from "./intake.js";
import { editTask } from "./tasks.js";

function snippet(t) {
  if (!t.highlight) return t.text;
  const a = Array.from(t.text),
    { start, end } = t.highlight;
  const i = Math.max(0, start - 42),
    j = Math.min(end + 48, a.length);
  return [
    (i ? "…" : "") + a.slice(i, start).join(""),
    h("mark", {}, a.slice(start, end).join("")),
    a.slice(end, j).join("") + (j < a.length ? "…" : ""),
  ];
}

function visit(t, params) {
  const { highlight, position } = t;
  if (params.brief)
    S.pendingBrief = { ...params.brief, meeting: t.meeting_id, ref: t.ref };
  S.pendingSearch = {
    params,
    revision: t.content_revision,
    meeting: t.meeting_id,
    ref: t.ref,
    position,
    selected: highlight
      ? Array.from(t.text).slice(highlight.start, highlight.end).join("")
      : null,
  };
  navigate("meetings/" + t.meeting_id + "/transcript/" + t.ref);
}

// Keep query text in memory only. A changed passage cannot inherit a stale highlight.
export function fromSearch(doc, ref) {
  const source = S.pendingSearch;
  S.pendingSearch = null;
  S.searchOrigin =
    source && doc && source.meeting === doc.meeting_id && source.ref === ref
      ? source
      : null;
}

export function returnSearch(doc, t) {
  const saved = S.searchOrigin;
  if (!saved || saved.meeting !== doc.meeting_id || saved.ref !== t.id)
    return null;
  return div(
    "row wrap archive-return",
    btn(
      "返回搜索结果",
      () => openArchive(saved.params),
      "plain link sm",
      "back",
    ),
    saved.revision != null &&
      saved.revision !== doc.content_revision &&
      sub("发言已更新，请重新查询。"),
  );
}

export function locatedText(t) {
  const saved = S.searchOrigin;
  if (
    !saved?.position ||
    saved.revision !== S.doc.content_revision ||
    saved.meeting !== S.doc.meeting_id ||
    saved.ref !== t.id ||
    S.focus !== t.id
  )
    return t.text;
  const a = Array.from(t.text);
  const { start, end } = saved.position;
  if (a.slice(start, end).join("") !== saved.selected) return t.text;
  return [
    a.slice(0, start).join(""),
    h("mark", "archive-match", saved.selected),
    a.slice(end).join(""),
  ];
}

function resultRow(m, params) {
  const title =
    m.kind === "title"
      ? "完整标题"
      : m.kind === "topic"
        ? "完整议题"
        : m.in_title
          ? "标题含词"
          : m.exact
            ? "原词"
            : "相关";
  return div(
    "search-section",
    btn(
      [
        icon("file", 16),
        div(
          "archive-name",
          span("flow-text", m.title),
          span("muted tiny", date(m.meeting_date)),
        ),
        badge(title, m.exact ? "sea" : ""),
      ],
      () => navigate("meetings/" + m.meeting_id),
      "search-hit",
    ),
    m.hits.map((t) =>
      btn(
        [
          span(
            "archive-speaker",
            t.speaker || "发言",
            span("tiny", stamp({ id: t.ref, start: t.start })),
          ),
          span("archive-text", snippet(t)),
        ],
        () => visit(t, params),
        "search-excerpt",
      ),
    ),
  );
}

function eligible(m, params) {
  return (
    !m.archived &&
    (!params.project_id || m.project_id === params.project_id) &&
    (!params.after || (m.meeting_date && m.meeting_date >= params.after)) &&
    (!params.before || (m.meeting_date && m.meeting_date <= params.before))
  );
}

function tasks(params, allowed) {
  if (params.offset) return [];
  const q = params.query.toLowerCase();
  return S.tasks
    .filter(
      (t) =>
        allowed.has(t.meeting_id) &&
        [t.title, t.owner].some((v) => (v || "").toLowerCase().includes(q)),
    )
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
    );
}

export function openArchive(saved = {}) {
  let timer = null,
    ticket = 0,
    active;
  const output = div("search-results");
  const query = input(saved.query || "", {
    type: "search",
    autofocus: true,
    placeholder: "输入标题、发言人、编号或一段原话",
    maxlength: 200,
    "aria-label": "全局搜索",
  });
  const scope = projectInput(saved.project_id || "", "所有项目", {
    "aria-label": "搜索范围",
  });
  const since = input(saved.after || "", { type: "date" });
  const until = input(saved.before || "", { type: "date" });
  let mode = saved.mode || "exact";
  const literal = btn("查原词", () => switchMode("exact"), "chip");
  const related = btn("相关线索", () => switchMode("related"), "chip");
  const range = h(
    "details",
    { class: "archive-period", open: !!(saved.after || saved.before) },
    h("summary", {}, "按会议日期筛选"),
    div(
      "date-search",
      label("开始日期", since),
      label("结束日期", until),
      btn(
        "清除日期",
        () => {
          since.value = until.value = "";
          return run();
        },
        "plain link sm",
      ),
    ),
    sub("含起止日期。设置范围时，日期不明的会议不参与。"),
  );
  const body = modal(
    "搜索工作区",
    query,
    div("row wrap archive-controls", div("row", literal, related), scope),
    range,
    output,
  );
  dialog.className = "wide archive-dialog";
  function switchMode(next) {
    mode = next;
    return run();
  }
  function reset() {
    clearTimeout(timer);
    active?.abort();
    ticket++;
  }
  function close() {
    if (dialog.open && body.isConnected) return;
    reset();
    dialog.removeEventListener("close", close);
  }
  dialog.addEventListener("close", close);
  async function run(offset = 0) {
    reset();
    const turn = ticket;
    const params = {
      query: query.value.trim(),
      mode,
      project_id: scope.value || null,
      after: since.value || null,
      before: until.value || null,
      offset,
    };
    for (const [item, v] of [
      [literal, "exact"],
      [related, "related"],
    ]) {
      item.setAttribute("aria-pressed", String(v === mode));
      item.classList.toggle("active", v === mode);
    }
    dialog.scrollTop = 0;
    if (since.value && until.value && since.value > until.value) {
      output.replaceChildren(
        h("p", { class: "muted", role: "alert" }, "开始日期不能晚于结束日期。"),
      );
      return;
    }
    const matches = S.meetings.filter((m) => eligible(m, params));
    if (!params.query) {
      const examples =
        scope.value || since.value || until.value
          ? []
          : [
              btn(
                [icon("sound", 16), "拾光 App 2.4 发布评审", badge("示例")],
                () => navigate("meetings/sample"),
                "search-hit",
              ),
            ];
      output.replaceChildren(
        sub(matches.length ? "最近导入" : "此范围没有未归档会议"),
        ...matches
          .slice(0, 5)
          .map((m) =>
            btn(
              [icon("file", 16), span("ellipsis", m.title)],
              () => navigate("meetings/" + m.meeting_id),
              "search-hit",
            ),
          ),
        ...examples,
      );
      return;
    }
    output.replaceChildren(spinner("正在检索原文…"));
    active = new AbortController();
    try {
      const result = await api("/search", params, "POST", active.signal);
      if (ticket !== turn || !body.isConnected || !dialog.open) return;
      const actions = tasks(params, new Set(matches.map((m) => m.meeting_id)));
      const isExact = result.mode === "exact";
      const note = isExact
        ? "已查 " +
          result.checked +
          " 场 · " +
          result.matched +
          (result.reference ? " 场含此编号或链接" : " 场包含原词")
        : "相关线索按日期分批查找 · 本页查了 " +
          result.checked +
          " / " +
          result.total +
          " 场";
      const fallback = isExact ? "改查相关线索" : "查找完整原词";
      const count = isExact ? result.matched : result.total;
      const pager =
        offset > 0 || result.has_more
          ? row(
              btn(
                "上一页",
                () => run(Math.max(0, offset - 40)),
                "btn sm",
                "back",
                { disabled: !offset },
              ),
              spacer(),
              span(
                "tiny muted",
                "第 " +
                  (Math.floor(offset / 40) + 1) +
                  " / " +
                  Math.ceil(count / 40) +
                  " 页",
              ),
              spacer(),
              btn("下一页", () => run(offset + 40), "btn sm", "right", {
                disabled: !result.has_more,
              }),
            )
          : null;
      output.replaceChildren(
        h("p", { role: "status", class: "archive-tally" }, note),
        ...actions,
        ...result.meetings.map((m) =>
          resultRow(m, { ...params, brief: saved.brief }),
        ),
        ...(!result.meetings.length
          ? [
              empty(
                isExact ? "当前范围没有逐字命中的会议" : "本页没有相关发言",
                isExact
                  ? "可以缩短关键词，或查找相关线索。"
                  : "仅检查了本页的会议，可换页或更换搜索方式。",
                btn(
                  fallback,
                  () => switchMode(isExact ? "related" : "exact"),
                  "btn sm",
                  "search",
                ),
                "search",
              ),
            ]
          : []),
        ...(pager ? [pager] : []),
      );
    } catch (error) {
      if (
        ticket === turn &&
        dialog.open &&
        body.isConnected &&
        error.name !== "AbortError"
      ) {
        output.replaceChildren(
          btn("重新查找", () => run(offset), "btn sm", "search"),
        );
        showError(error);
      }
    }
  }
  query.oninput = (event) => {
    reset();
    if (!event.isComposing) timer = setTimeout(() => run(), 200);
  };
  query.oncompositionend = () => {
    reset();
    timer = setTimeout(() => run(), 200);
  };
  scope.onchange = since.onchange = until.onchange = () => run();
  query.onkeydown = (e) => {
    if (e.key === "Enter" && !e.isComposing) {
      e.preventDefault();
      run();
    }
  };
  run(saved.offset || 0);
}
export function searchBox() {
  openArchive({});
}
