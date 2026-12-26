import {
  S,
  h,
  div,
  span,
  sub,
  icon,
  btn,
  badge,
  input,
  select,
  titleRow,
  group,
  row,
  spacer,
  gotoTab,
  hint,
} from "./ui.js";

const names = { outcome: "结论原文", pending: "遗留事项", notes: "讨论记录" };
const unresolved = (t) => t.pending.length && !t.explicit_empty;
const gapCopy = {
  conflict: "编号与标题无法同时对应。请核对议题名称或编号。",
  ambiguous: "不止一项符合这个描述。请补充完整标题，或在相关章节中提问。",
  missing: "这份记录中没有对应的议题，请核对编号或标题。",
  multiple: "请一次比较至多四个明确编号，或分别带上匹配的标题。",
  empty: "找到了议题，但没有对应字段的正文。讨论记录不能当作已作出的决议。",
};

export function gapReason(result) {
  return gapCopy[result.agenda_gap];
}
export function fieldContext(result) {
  if (result.intent !== "agenda" || result.insufficient) return null;
  return group(
    result.agenda_topics.map((t) =>
      h("strong", "flow-text", "议题 " + t.number + " · " + t.title),
    ),
    sub("按原文摘录。请连同条件和后续说明核对。"),
    result.agenda_missing?.length > 0 &&
      hint(
        "以下内容缺少正文　" +
          result.agenda_missing
            .map((x) => "议题 " + x.number + " " + names[x.field])
            .join("、"),
        "alert",
      ),
    result.total > result.items.length &&
      sub(
        "已展示前 " +
          result.items.length +
          " 条，请展开纪要中的对应议题查看其余内容。",
      ),
  );
}
export const fieldLabel = (item) =>
  names[item.field]
    ? badge(
        "议题 " + item.agenda_number + " · " + names[item.field],
        item.field === "pending" ? "gold" : "violet",
      )
    : null;

function topicDetails(t, citations, view) {
  const panel = div("agenda-detail");
  const flags = div(
    "row wrap",
    S.doc.parts.length > 1 && badge("文件 " + (t.part + 1)),
    t.caveats.length > 0 && badge("核对条件", "gold"),
    !!unresolved(t) && badge("有遗留", "gold"),
    !t.outcome.length && badge(t.notes.length ? "仅有纪要" : "未见结论"),
  );
  const details = h(
    "details",
    "agenda-item",
    h(
      "summary",
      "agenda-title",
      badge("#" + t.number, "violet"),
      span("flow-text", t.title),
      flags,
      icon("down", 15),
    ),
    panel,
  );
  details.ontoggle = () => {
    if (details.open) view.open.add(t.ref);
    else view.open.delete(t.ref);
    if (!details.open || panel.hasChildNodes()) return;
    panel.append(
      row(
        btn(
          "查看议题原文",
          () => gotoTab("transcript", t.ref),
          "plain link sm",
          "align",
        ),
        spacer(),
        span("muted", "标题依据"),
        ...citations([t.ref], true),
      ),
    );
    for (const [name, title] of Object.entries(names)) {
      if (!t.labels[name]) continue;
      panel.append(h("h4", {}, title));
      if (!t[name].length) panel.append(sub("字段为空，未推断结论或任务。"));
      for (const item of t[name]) {
        panel.append(
          h(
            "p",
            "flow-text",
            t.caveats.includes(item.refs[0]) &&
              name === "outcome" &&
              badge("请复核", "gold"),
            " ",
            item.text,
            " ",
            citations(item.refs, true),
          ),
        );
      }
    }
  };
  if (view.open.has(t.ref)) details.open = true;
  return details;
}

export function topicsPanel(topics, citations) {
  if (!topics?.length) return;
  const scope = S.doc.meeting_id + ":" + S.doc.content_revision;
  if (S.agendaView?.scope !== scope)
    S.agendaView = {
      scope,
      open: new Set(),
      phrase: "",
      filter: "all",
      page: 0,
    };
  const view = S.agendaView;
  const total = topics.length;
  const follow = topics.filter(unresolved).length;
  const pending = topics.filter((t) => t.caveats.length > 0).length;
  const node = h("section", {
    "aria-label": "按议题核对",
    class: "agenda-board",
  });
  const search = input(view.phrase, {
    type: "search",
    placeholder: "查标题或记录原文",
    "aria-label": "搜索议题",
  });
  const filter = select(
    [
      ["all", "全部 " + total + " 项"],
      ["follow", "有遗留 " + follow + " 项"],
      ["condition", "核对条件 " + pending + " 项"],
      ["missing", "未见结论"],
    ],
    view.filter,
    { "aria-label": "筛选议题" },
  );
  const list = div("agenda-list");
  let page = view.page;
  const count = span("muted");
  count.setAttribute("role", "status");
  const prev = btn(
    "上页",
    () => {
      page--;
      draw();
    },
    "btn sm",
    "back",
  );
  const next = btn(
    "下页",
    () => {
      page++;
      draw();
    },
    "btn sm",
    "right",
  );
  const pager = row(count, spacer(), prev, next);
  function draw() {
    const term = search.value.toLowerCase().trim();
    const matches = topics.filter((t) => {
      if (filter.value === "follow" && !unresolved(t)) return false;
      if (filter.value === "condition" && !t.caveats.length) return false;
      if (filter.value === "missing" && t.outcome.length) return false;
      return (
        !term ||
        ("议题" + t.number + " " + t.title).toLowerCase().includes(term) ||
        Object.keys(names).some((k) =>
          t[k].some((item) => item.text.toLowerCase().includes(term)),
        )
      );
    });
    page = Math.max(0, Math.min(page, Math.ceil(matches.length / 6) - 1));
    Object.assign(view, { page, phrase: search.value, filter: filter.value });
    prev.disabled = !page;
    next.disabled = (page + 1) * 6 >= matches.length;
    pager.hidden = matches.length <= 6;
    count.textContent =
      "第 " + (page + 1) + " / " + Math.ceil(matches.length / 6) + " 页";
    list.replaceChildren(
      ...matches
        .slice(page * 6, page * 6 + 6)
        .map((t) => topicDetails(t, citations, view)),
    );
    if (!matches.length) list.append(sub("没有符合条件的议题。"));
  }
  search.oninput = filter.onchange = () => {
    page = 0;
    draw();
  };
  draw();
  node.append(
    titleRow("议题与遗留事项", badge(total + " 项"), "grid"),
    sub("逐项保留会议原话。提醒只标出需要复核的用语，不能据此认定已通过。"),
    div("agenda-tools", search, filter),
    list,
    pager,
  );
  return node;
}
