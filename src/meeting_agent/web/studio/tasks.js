import {
  S,
  paginate,
  empty,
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
  product,
  toast,
  navigate,
  uid,
  path,
  reload,
  isSample,
  hint,
  date,
  badge,
  fieldError,
  spacer,
  avatar,
  statuses,
  overdue,
  choice,
  version,
  day,
  current,
  active,
  stamp,
  link,
} from "./ui.js";
import { samplePrompt, projectInput } from "./intake.js";
import { citations } from "./assistant.js";

export function approvedFor(item) {
  const turns = item.refs.map((ref) => S.byId.get(ref)).filter(Boolean);
  return S.tasks.find(
    (task) =>
      task.meeting_id === S.doc.meeting_id &&
      task.citations?.some((c) =>
        turns.some(
          (t) => c.char_start === t.char_start && c.char_end === t.char_end,
        ),
      ) &&
      (task.approved?.title === item.text ||
        task.title === item.text ||
        (item.review_marker && item.refs.length === 1) ||
        current().actions.filter((a) =>
          a.refs.some((r) => item.refs.includes(r)),
        ).length === 1),
  );
}
function priorTasks(title) {
  const doc = S.doc;
  if (!doc.project_id) return [];
  const key = (value) =>
    value.toLocaleLowerCase().replace(/[\s\p{P}\p{S}]+/gu, "");
  const label = key(title);
  if (label.length < 4) return [];
  return S.tasks.filter(
    (t) =>
      t.meeting_id !== doc.meeting_id &&
      t.project_id === doc.project_id &&
      active(t) &&
      key(t.title) === label &&
      S.meetings.some(
        (m) =>
          m.meeting_id === t.meeting_id &&
          !m.archived &&
          (!m.meeting_date ||
            !doc.meeting_date ||
            m.meeting_date <= doc.meeting_date),
      ),
  );
}
function placeholderOwner(name) {
  return /^(?:我|你|他|她|我们|你们|他们|她们|团队|某人|谁|大家|待定|未定|未指定|未知|待确认|待分配|tbd|unassigned|unknown|i|we|you|he|she|it|提问|答复|回答|主持人|记者|發言人|提問|答覆|記者|未标注|scribe|trackbot|rrsagent|meetbot|they|them|〔成员[A-Z]+〕|(?:speaker|user|发言人|说话人|参会者)[ _-]*\d+)$/i.test(
    name,
  );
}
const recordLabels = {
  created: "记录中已登记",
  closed: "记录中已关闭",
  reopened: "记录中重新打开",
  error: "记录中登记失败",
  ambiguous: "多条登记待核对",
};
// Voice transcription is not identity evidence, including in optional model output.
function inRecording(item) {
  return item.refs.some((ref) => S.doc.parts[S.byId.get(ref)?.part]?.recording);
}
function markerCheck(item) {
  const notes = S.doc.minutes;
  return (
    item.review_marker ||
    notes.written_checks?.some((t) => item.refs.includes(t.ref)) ||
    notes.actions.some(
      (a) =>
        a.from_marker &&
        a.owner !== item.owner &&
        a.refs.some((ref) => item.refs.includes(ref)),
    )
  );
}
function mentions(item, owner) {
  if (!markerCheck(item)) return null;
  const words = new Set();
  for (const id of item.refs) {
    const passage = S.byId.get(id).text;
    for (const match of passage.matchAll(
      /(?:^|[\s([,:;，：、&/])@([a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}[a-zA-Z0-9]|[a-zA-Z0-9])(?=$|[\s):,;\].!?，。：、/&])/g,
    )) {
      if (!placeholderOwner(match[1])) words.add(match[1]);
    }
  }
  return div(
    "marker-assignment",
    sub(
      words.size
        ? "仅在确认承接后选用原文中的账号，或手动填写负责人。"
        : "请先核对原话和实际分工，手动填写负责人。",
    ),
    div(
      "row wrap",
      [...words].slice(0, 8).map((name) =>
        btn(
          "@" + name,
          () => {
            owner.value = name;
            owner.focus();
            owner.dispatchEvent(new Event("input", { bubbles: true }));
          },
          "btn sm flow-text",
          null,
          { "aria-label": "填写负责人 " + name },
        ),
      ),
    ),
  );
}

function suggestedOwner(item) {
  if (markerCheck(item)) return null;
  if (!inRecording(item)) return item.owner;
  return item.refs.some((ref) => S.byId.get(ref)?.speaker === item.owner)
    ? item.owner
    : null;
}
function registration(a) {
  if (a.source_record) return a.source_record;
  if (S.mode !== "ai") return null;
  return S.doc.minutes.actions.find(
    (v) => v.source_record && v.refs.some((ref) => a.refs.includes(ref)),
  )?.source_record;
}
function preferExisting(record) {
  return Boolean(record && record.state !== "error");
}
function recordNotice(record, action, editable) {
  if (!record) return null;
  const lines = record.refs.map((ref) => S.byId.get(ref)).filter(Boolean);
  return div(
    "record-notice",
    div(
      "row wrap",
      badge(recordLabels[record.state], "gold"),
      record.id && h("strong", {}, record.id),
    ),
    h("p", "flow-text", action),
    record.assignee &&
      sub("登记人 " + record.assignee + " · 登记期限 " + record.due),
    sub(
      record.state === "error"
        ? "登记未成功。确认是否需要另建本地任务。"
        : editable
          ? "仅为导入记录，未查询外部系统。如需本地跟进，请手动勾选。登记期限可能是系统默认值。"
          : "请确认需要在本地另建跟进。外部记录不会被更新。",
    ),
    h(
      "details",
      "details",
      h(
        "summary",
        {},
        record.retry_refs?.length ? "查看回执与此前失败的尝试" : "查看原始回执",
      ),
      [
        ...(record.retry_refs || [])
          .map((ref) => S.byId.get(ref))
          .filter(Boolean),
        ...lines,
      ].map((t) => h("p", "flow-text", stamp(t) + " · " + t.text)),
    ),
  );
}

export function prepareTasks(items, existing = null) {
  if (isSample()) return samplePrompt();
  const doc = S.doc;
  const form = items.map((a, i) => {
    const original = existing?.[i];
    const t = S.byId.get(a.refs[0]);
    const priors = priorTasks(a.text);
    const record = registration(a);
    const title = input(original?.title ?? a.text, {
      maxlength: 200,
      required: true,
      "aria-label": "行动内容 " + (i + 1),
    });
    const owner = input(original?.owner ?? suggestedOwner(a) ?? "", {
      placeholder: "请填写负责人",
      maxlength: 100,
      list: "owner-list",
      "aria-label": "负责人 " + (i + 1),
    });
    const due = input(original?.due_date ?? a.due_date ?? "", {
      type: "date",
      "aria-label": "截止日期 " + (i + 1),
    });
    const tick = choice(
      "行动 " + (i + 1),
      existing
        ? Boolean(original?.enabled)
        : !priors.length && !preferExisting(record),
    );
    const condition = choice(
      "需要满足前置条件",
      original?.conditional ?? Boolean(a.condition),
    );
    const content = group(
      inRecording(a) &&
        sub("来自录音，请复听后确认行动与负责人。未核实的姓名不会预填。"),
      a.from_marker &&
        !markerCheck(a) &&
        sub("账号来自书面分工标注。请核对真实承接人和原话。"),
      a.source_hint &&
        hint(
          "请先确认这是一项会后工作。改写任务标题，填写已同意承接的人，核对期限与前置条件。",
          "alert",
        ),
      label("任务标题", title),
      div("form-grid", label("负责人", owner), label("截止日期（可选）", due)),
      mentions(a, owner),
      a.due_raw &&
        sub(
          "原话日期为「" +
            a.due_raw +
            "」" +
            (!a.due_date ? "，缺少确定日期，请核对。" : ""),
        ),
      ["created", "reopened"].includes(record?.state) &&
        record.due &&
        btn(
          "采用登记期限 " + record.due,
          () => {
            due.value = record.due;
            due.focus();
          },
          "plain link sm",
          "calendar",
        ),
      condition.view,
      h(
        "blockquote",
        "source-block",
        a.refs.map((r) => {
          const u = S.byId.get(r);
          return h(
            "p",
            {},
            stamp(u) + " · " + (u.speaker || "未标注") + "　" + u.text,
          );
        }),
      ),
    );
    const wrap = div(
      "edit-task",
      tick.view,
      recordNotice(record, a.text, true),
      priors.length > 0 &&
        group(
          hint(
            "同项目已有同名的未完成任务。仅当这是新一轮工作时才勾选。",
            "alert",
          ),
          priors
            .slice(0, 3)
            .map((task) =>
              btn(
                "查看原任务 · " + task.title + " · " + task.owner,
                () => editTask(task),
                "plain sm link flow-text",
                "leave",
              ),
            ),
        ),
      content,
    );
    tick.node.onchange = () => (content.hidden = !tick.node.checked);
    content.hidden = !tick.node.checked;
    const phrase =
      a.text.length <= 200 && a.text && t.quote.split(a.text).length === 2
        ? a.text
        : null;
    return {
      wrap,
      get: () => ({
        enabled: tick.node.checked,
        title: title.value.trim(),
        owner: owner.value.trim(),
        due_date: due.value || null,
        conditional: condition.node.checked,
        refs: a.refs,
        phrase,
      }),
    };
  });
  const names = Object.keys(doc.speakers);
  async function preview() {
    const data = form.map((f) => f.get());
    const chosen = data
      .filter((item) => item.enabled)
      .map(({ enabled, ...item }) => item);
    if (!chosen.length) return fieldError("请至少选中一项。");
    if (chosen.some((a) => !a.title || !a.owner))
      return fieldError(
        "请补全选中行动的标题和负责人，也可取消选择暂时无法确认的项。",
      );
    if (chosen.some((a) => placeholderOwner(a.owner)))
      return fieldError(
        "负责人需填写具体姓名或账号。请先核对说话人，或取消勾选该项。",
      );
    const plan = { ...version(doc), items: chosen };
    const result = await api(path("/tasks/preview", doc), plan);
    if (!dialog.open || !form[0].wrap.isConnected) return;
    const separate =
      result.separate &&
      choice("已核对不同的登记编号、负责人和原始分工，确认分别建立任务");
    const repeats =
      chosen.some((t) => priorTasks(t.title).length) ||
      result.items.some((v) => preferExisting(v.source_record));
    modal(
      "确认创建 " + chosen.length + " 个本地任务",
      hint("请核对最终版本。确认后仅写入本地行动跟进，不会向参会人发送消息。"),
      result.items.map((a) =>
        div(
          "small-card",
          priorTasks(a.title).length > 0 &&
            hint("已有未完成的同名任务，确认后会另建一项。", "alert"),
          h("strong", {}, a.title),
          recordNotice(a.source_record, a.title, false),
          row(
            avatar(a.owner, "small"),
            a.owner,
            spacer(),
            badge(a.due_date || "日期未定"),
          ),
          a.condition &&
            hint("该任务将保持阻塞，待确认条件已满足后才能推进。", "alert"),
          h(
            "details",
            "details",
            h("summary", {}, "查看依据"),
            a.sources.map((t) =>
              group(sub(t.text), t.edited && sub("校正前：" + t.quote)),
            ),
          ),
        ),
      ),
      separate &&
        div(
          "record-notice",
          h("strong", {}, "同名分工需要分别确认"),
          result.separate.groups.map((entry) =>
            group(
              h("strong", "flow-text", entry.title),
              entry.records.map((v, i) =>
                h(
                  "p",
                  "flow-text",
                  (i < entry.existing ? "已有任务 · " : "本次选择 · ") +
                    v.record +
                    " · " +
                    v.owner +
                    "（登记人 " +
                    v.person +
                    "） · 第 " +
                    v.ref.slice(1) +
                    " 段",
                ),
              ),
            ),
          ),
          separate.view,
        ),
      buttons(
        btn("返回修改", () => prepareTasks(items, data)),
        primary(
          separate ? "确认分别创建" : repeats ? "确认另建任务" : "确认创建",
          async () => {
            if (separate && !separate.node.checked)
              return fieldError("请核对同名分工。若实际只有一项，请返回修改。");
            const receipt = await api(path("/tasks", doc), {
              ...plan,
              ...(separate ? { separate_records: result.separate.token } : {}),
              decision: "approve",
              preview_hash: result.preview_hash,
            });
            closeModal();
            toast(
              receipt.replayed || !receipt.created
                ? "任务已存在，未重复创建"
                : "已创建 " + receipt.created + " 个本地任务",
            );
            reload();
          },
          "check",
        ),
      ),
    );
  }
  modal(
    "核对行动",
    sub("修改内容会保留人工修订记录，可去掉暂不执行的行动。"),
    h(
      "datalist",
      { id: "owner-list" },
      names.map((n) => h("option", { value: n })),
    ),
    form.map((f) => f.wrap),
    buttons(btn("取消", closeModal), primary("预览任务", preview, "right")),
  );
  dialog.className = "wide";
}
export function actionList(items) {
  const page = paginate(items, "actions", 30);
  const pending = page.items.filter(
    (a) => !approvedFor(a) && !priorTasks(a.text).length,
  );
  const missing = pending.filter((a) => !preferExisting(registration(a)));
  const cards = page.items.map((a) => {
    const record = registration(a);
    const task = approvedFor(a);
    const owner = task?.owner ?? suggestedOwner(a);
    const prior = !task && priorTasks(a.text).length > 0;
    const due = task ? task.due_date : a.due_date || a.due_raw;
    const open = () => (task ? editTask(task) : prepareTasks([a]));
    return div(
      "action-row",
      ib(
        task ? "done" : "circle",
        task ? "查看任务" : "核对行动 " + a.text,
        open,
        task ? "completed" : "",
        18,
      ),
      div(
        "action-body",
        btn(task?.title || a.text, open, "plain item-title"),
        !task && inRecording(a) && badge("需复听", "gold"),
        !task &&
          (a.from_marker || markerCheck(a)) &&
          badge("核对承接人", "gold"),
        a.condition && badge("有前提", "gold"),
        prior && badge("上次已有同名任务", "gold"),
        record &&
          badge(
            [recordLabels[record.state], record.id].filter(Boolean).join(" · "),
            "gold",
          ),
        record && citations(record.refs, true),
        citations(a.refs, true),
      ),
      span("action-owner", owner && avatar(owner, "small"), owner || "待认领"),
      span(
        "action-due" + (task && overdue(task) ? " overdue" : ""),
        icon("calendar", 14),
        due?.match(/^\d{4}-\d{2}-\d{2}$/)
          ? date(due).split("年")[1]
          : due || "日期未定",
      ),
      task
        ? badge(statuses[task.status], task.status === "completed" ? "sea" : "")
        : ib("right", "核对 " + a.text, open, "", 15),
    );
  });
  return h(
    "section",
    { class: "minutes-section", id: page.key },
    div(
      "title-row",
      h(
        "h3",
        "section-title",
        span("section-icon blue", icon("checked", 18)),
        "行动项",
        span("count", items.length),
      ),
      missing.length
        ? btn(
            page.nav ? "核对本页" : "核对并创建",
            () => prepareTasks(missing.slice(0, 30)),
            "plain link sm",
            "check",
          )
        : pending.length
          ? btn(
              "核对登记记录",
              () => prepareTasks(pending),
              "plain link sm",
              "check",
            )
          : btn("查看跟进", () => navigate("tasks"), "plain link sm", "next"),
    ),
    div("action-list", cards),
    page.nav,
  );
}

export async function editTask(task) {
  const t = await api("/tasks/" + encodeURIComponent(task.task_id));
  const title = input(t.title, { maxlength: 200 });
  const owner = input(t.owner, { maxlength: 100 });
  const due = input(/^\d{4}-\d{2}-\d{2}$/.test(t.due_date) ? t.due_date : "", {
    type: "date",
  });
  const state = select(Object.entries(statuses), t.status);
  const blocked = input(t.blocked_reason || "", {
    placeholder: "请描述正在等待的内容",
  });
  const reason = input("", {
    placeholder: "例如  例会确认已完成验收",
    maxlength: 2000,
  });
  const resolution = select(
    [
      ["", "条件尚未满足"],
      ["fulfilled", "已确认条件满足"],
      ["waived_by_human", "人工决定豁免条件"],
    ],
    "",
  );
  const b = label("阻塞原因", blocked);
  const update = () => {
    b.hidden =
      state.value !== "blocked" ||
      (t.condition_unresolved && !resolution.value);
  };
  state.onchange = update;
  resolution.onchange = () => {
    if (resolution.value) state.value = "open";
    else state.value = "blocked";
    update();
  };
  update();
  const save = async () => {
    if (placeholderOwner(owner.value.trim()))
      return fieldError("请先填写明确的负责人姓名或账号。");
    if (!title.value.trim() || !owner.value.trim())
      return fieldError("请填写标题和负责人。");
    if (
      t.condition_unresolved &&
      !resolution.value &&
      state.value !== "blocked"
    )
      return fieldError("请先确认前置条件。");
    const patch = {};
    for (const [k, v] of Object.entries({
      title: title.value.trim(),
      owner: owner.value.trim(),
      due_date: due.value || null,
      status: state.value,
    })) {
      if (
        t[k] !== v &&
        !(
          k === "due_date" &&
          !due.value &&
          t.due_date &&
          !/^\d{4}-/.test(t.due_date)
        )
      )
        patch[k] = v;
    }
    if (resolution.value) patch.condition_resolution = resolution.value;
    if (state.value === "blocked" && !b.hidden) {
      if (!blocked.value.trim()) return fieldError("请填写阻塞原因。");
      if (blocked.value.trim() !== t.blocked_reason)
        patch.blocked_reason = blocked.value.trim();
    }
    if (!Object.keys(patch).length) return fieldError("请先调整任务信息。");
    if (
      !reason.value.trim() &&
      (resolution.value || patch.owner || patch.title || "due_date" in patch)
    )
      return fieldError("请简述修订原因，便于日后追溯。");
    await product(
      "/tasks/" + t.task_id,
      {
        base_version: t.version,
        patch,
        reason: reason.value.trim() || "状态更新为" + statuses[state.value],
        idempotency_key: uid(),
      },
      "PATCH",
    );
    closeModal();
    reload();
    toast("任务进度已保存");
  };
  const citation = t.citations?.[0];
  modal(
    "行动跟进",
    row(
      badge("第 " + t.version + " 版"),
      span("ellipsis muted", t.meeting_title),
    ),
    label("任务标题", title),
    div("form-grid", label("负责人", owner), label("截止日期", due)),
    label("当前状态", state),
    t.condition_unresolved &&
      group(
        hint(t.condition || t.blocked_reason, "alert"),
        label("前置条件", resolution),
      ),
    b,
    label("变更原因", reason),
    citation &&
      h(
        "details",
        "details",
        h("summary", {}, "原始批准内容与依据"),
        sub((t.approved?.owner || "") + " · " + (t.approved?.title || "")),
        t.citations.map((c) => h("blockquote", "source-block", c.quote)),
        btn(
          "查看会议",
          () =>
            navigate(
              "meetings/" +
                t.meeting_id +
                "/transcript/" +
                (citation.chunk_id.startsWith("studio_")
                  ? citation.chunk_id.slice(7)
                  : "t1"),
            ),
          "plain link sm",
          "leave",
        ),
      ),
    t.history?.length > 0 &&
      h(
        "details",
        "details",
        h("summary", {}, "变更历史 · " + t.history.length),
        [...t.history].reverse().map((v) =>
          div(
            "small-card",
            h("strong", {}, "v" + v.version + " · " + day(v.created_at)),
            sub(v.reason),
            v.followup &&
              group(
                h(
                  "blockquote",
                  "source-block",
                  (v.followup.prompt
                    ? (v.followup.prompt.speaker || "未标注") +
                      " · " +
                      v.followup.prompt.text +
                      "\n"
                    : "") +
                    (v.followup.speaker || "未标注") +
                    " · " +
                    v.followup.text,
                ),
                v.followup.registration &&
                  sub(
                    "已核对 " +
                      v.followup.registration.id +
                      " 的登记回执与最初分工",
                  ),
                btn(
                  "查看后续会议",
                  () =>
                    navigate(
                      "meetings/" +
                        v.followup.meeting_id +
                        "/transcript/" +
                        v.followup.ref,
                    ),
                  "plain link sm",
                  "leave",
                ),
              ),
            sub(
              v.after.owner +
                " · " +
                statuses[v.after.status] +
                " · " +
                (v.after.due_date || "日期未定"),
            ),
          ),
        ),
      ),
    buttons(
      link("飞书交付", "/classic#/tasks", "plain link sm"),
      spacer(),
      btn("取消", closeModal),
      primary("保存进度", save, "check"),
    ),
  );
}
export function taskPage() {
  const query = input("", {
    placeholder: "搜索任务或负责人",
    type: "search",
    "aria-label": "搜索任务或负责人",
  });
  const project = projectInput("", "所有项目", { "aria-label": "按项目筛选" });
  const filters = div("chips");
  const list = div("list-surface");
  let filter = "open";
  const choices = [
    ["open", "进行中及待开始", (t) => active(t) && t.status !== "blocked"],
    ["overdue", "已逾期", overdue],
    ["blocked", "阻塞", (t) => t.status === "blocked"],
    ["completed", "已完成", (t) => t.status === "completed"],
    ["all", "全部", () => true],
  ];
  filter = "all";
  function update() {
    const queryText = query.value.toLowerCase();
    const tasks = S.tasks.filter(
      (t) =>
        (!project.value || t.project_id === project.value) &&
        (t.owner + " " + t.title).toLowerCase().includes(queryText),
    );
    filters.replaceChildren(
      ...choices.map(([key, name, fn]) =>
        btn(
          [name, span("count", tasks.filter(fn).length)],
          () => {
            filter = key;
            update();
          },
          "chip " + (filter === key ? "active" : ""),
        ),
      ),
    );
    const shown = tasks
      .filter(choices.find((c) => c[0] === filter)[2])
      .sort(
        (a, b) =>
          Number(active(b)) - Number(active(a)) ||
          (a.due_date || "9999").localeCompare(b.due_date || "9999"),
      );
    list.replaceChildren(
      ...shown.map((t) =>
        btn(
          [
            icon(t.status === "completed" ? "done" : "circle", 18),
            div(
              "task-main",
              h("strong", "flow-text", t.title),
              sub(t.meeting_title),
            ),
            span("action-owner", avatar(t.owner, "small"), t.owner),
            span(
              overdue(t) ? "overdue code" : "muted code",
              t.due_date || "日期未定",
            ),
            badge(
              statuses[t.status],
              t.status === "blocked"
                ? "gold"
                : t.status === "completed"
                  ? "sea"
                  : "violet",
            ),
            icon("right", 16),
          ],
          () => editTask(t),
          "task-line",
        ),
      ),
    );
    if (!shown.length)
      list.append(
        empty(
          S.tasks.length ? "没有符合条件的任务" : "还没有已确认的行动",
          "在会议纪要中核对负责人和日期，确认后即可跟进。",
          btn("前往会议库", () => navigate("library"), "btn sm", "library"),
          "checked",
        ),
      );
  }
  query.oninput = update;
  project.onchange = update;
  update();
  return div(
    "directory",
    h("h1", {}, "行动跟进"),
    sub("查看已确认的任务和负责人，跟踪每次变更。"),
    div("filters", query, project),
    filters,
    list,
  );
}
