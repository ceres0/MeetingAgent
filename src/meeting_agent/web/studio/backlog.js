import {
  S,
  api,
  badge,
  btn,
  date,
  dialog,
  div,
  h,
  hint,
  modal,
  navigate,
  overdue,
  row,
  showError,
  span,
  spacer,
  spinner,
  statuses,
  sub,
} from "./ui.js";
import { editTask } from "./tasks.js";

const types = {
  all: "全部",
  observed: "有后续线索",
  unmatched: "未定位线索",
  blocked: "阻塞",
};
const descriptions = {
  closed: "记录中关闭",
  reopened: "记录中重开",
  mention: "同名提及",
};

export function earlierNotice(data, packet) {
  if (!data.earlier_open || data.scope.explicit) return null;
  return div(
    "earlier-notice",
    div(
      "stack-tight",
      h(
        "strong",
        {},
        "近期范围外还有 " + data.earlier_open + " 项本地未完成任务",
      ),
      sub("这些任务不在简报正文中。可另行查看后续会议的记录。"),
    ),
    btn("核对早期任务", () => openEarlier(packet), "btn sm", "history"),
  );
}
export function openEarlier(packet, initial = {}) {
  if (packet.meeting_ids.length) return;
  const tabs = div("row wrap task-review-tabs");
  const list = div("earlier-list");
  const pager = div("row wrap");
  const note = h("p", { class: "muted", role: "status" });
  const body = modal(
    "核对早期任务",
    hint(
      "仅看同一项目最近 12 场以外的未归档来源。记录关闭不代表工作完成，未定位也不代表没有进展。",
    ),
    tabs,
    note,
    list,
    pager,
  );
  dialog.className = "wide earlier-dialog";
  let version = 0,
    current = initial,
    request;
  function closed() {
    if (dialog.open && body.isConnected) return;
    version++;
    request?.abort();
    dialog.removeEventListener("close", closed);
  }
  dialog.addEventListener("close", closed);
  function visit(t) {
    S.pendingOlder = {
      packet,
      review: current,
      meeting: t.evidence.meeting_id,
      ref: t.evidence.ref,
      revision: t.evidence.content_revision,
      task: t.task_id,
      taskVersion: t.version,
    };
    navigate("meetings/" + t.evidence.meeting_id + "/minutes");
  }
  function item(t) {
    const v = t.evidence;
    return h(
      "article",
      "earlier-task",
      div(
        "row wrap",
        badge(statuses[t.status], t.status === "blocked" ? "gold" : "violet"),
        span("muted tiny", t.owner),
        t.due_date &&
          badge(
            (overdue(t) ? "已逾期 · " : "截止 ") + t.due_date,
            overdue(t) ? "gold" : "",
          ),
      ),
      h("strong", "flow-text", t.title),
      sub("来自 " + date(t.meeting_date) + " · " + t.meeting_title),
      v
        ? div(
            "row wrap",
            badge(descriptions[v.kind], v.kind === "closed" ? "gold" : ""),
            span("muted tiny", v.meeting_date),
            v.number && span("code", v.number),
            v.needs_check && span("muted tiny", "需核对归属与顺序"),
          )
        : sub("未定位到日期更晚、可关联的发言。"),
      row(
        btn("查看原任务", () => editTask(t), "plain sm link", "align"),
        spacer(),
        v && btn("回看后续会议", () => visit(t), "btn sm", "leave"),
      ),
    );
  }
  async function load(category = "all", offset = 0) {
    const job = ++version;
    request?.abort();
    request = new AbortController();
    list.replaceChildren(spinner("正在核对项目记录…"));
    pager.replaceChildren();
    try {
      const data = await api(
        "/task-review",
        {
          project_id: packet.project_id,
          category,
          offset,
          snapshot: current.snapshot || null,
        },
        "POST",
        request.signal,
      );
      if (job !== version || !dialog.open || !body.isConnected) return;
      current = { category, offset: data.offset, snapshot: data.snapshot };
      const n = data.counts[category];
      const here = data.offset;
      const end = here + data.tasks.length;
      const msg = n
        ? "第 " + (here + 1) + "–" + end + " 项，共 " + n + " 项。"
        : "没有符合条件的任务。";
      note.textContent =
        (data.restarted ? "项目记录有变化，已回到第一页。" : "") + msg;
      tabs.replaceChildren(
        ...Object.entries(types).map(([key, name]) =>
          btn(
            name + " " + data.counts[key],
            () => load(key),
            "chip" + (category === key ? " active" : ""),
            null,
            { "aria-pressed": String(key === category) },
          ),
        ),
      );
      list.replaceChildren(...data.tasks.map(item));
      if (here > 0 || data.has_more) {
        pager.replaceChildren(
          btn(
            "上一页",
            () => load(category, Math.max(0, here - data.page_size)),
            "btn sm",
            "back",
            { disabled: !here },
          ),
          spacer(),
          btn("下一页", () => load(category, end), "btn sm", "right", {
            disabled: !data.has_more,
          }),
        );
      }
      dialog.scrollTop = list.scrollTop = 0;
    } catch (err) {
      if (
        job === version &&
        body.isConnected &&
        dialog.open &&
        err.name !== "AbortError"
      ) {
        list.replaceChildren(
          btn("重新核对", () => load(category, offset), "btn sm", "history"),
        );
        showError(err);
      }
    }
  }
  load(initial.category, initial.offset);
}
export function reviewRoute(doc) {
  const opening = !!S.pendingOlder;
  const p = S.pendingOlder || S.earlierOrigin;
  S.pendingOlder = null;
  if (
    !p ||
    !doc ||
    doc.meeting_id !== p.meeting ||
    doc.project_id !== p.packet.project_id
  ) {
    S.earlierOrigin = null;
    return;
  }
  const unchanged = doc.content_revision === p.revision;
  const valid =
    unchanged &&
    doc.followups?.some(
      (t) =>
        t.task_id === p.task &&
        t.ref === p.ref &&
        t.task_version === p.taskVersion,
    );
  const transcript = opening && !valid && unchanged && S.byId.has(p.ref);
  S.earlierOrigin = { ...p, valid, transcript };
  if (opening && innerWidth < 1090) S.assistant = false;
  if (transcript) {
    S.tab = "transcript";
    S.focus = p.ref;
    S.speaker = S.transcriptFilter = "";
    S.bookmarks = false;
  }
  requestAnimationFrame(() => {
    if (doc !== S.doc) return;
    (
      (transcript
        ? document.getElementById("turn-" + p.ref)
        : valid && document.getElementById("review-lead-" + p.task)) ||
      document.querySelector(".review-return")
    )?.scrollIntoView({ block: "center" });
  });
}
export function earlierReturn(doc, turn = null) {
  const p = S.earlierOrigin;
  if (!p || doc.meeting_id !== p.meeting || (turn && turn.id !== p.ref))
    return null;
  return div(
    "row wrap review-return",
    btn(
      "返回早期任务",
      () => {
        S.restoreBrief = { packet: p.packet, review: p.review };
        navigate("brief/" + p.packet.project_id);
      },
      "plain link sm",
      "back",
    ),
    !p.valid &&
      sub(
        p.transcript && p.revision === doc.content_revision
          ? "此处只有原记录可供核对。"
          : "原线索已变化或不再适用，请重新核对任务。",
      ),
  );
}
