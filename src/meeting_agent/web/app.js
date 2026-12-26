/* Local, buildless meeting workspace. All user/model content is rendered as text. */
"use strict";
const BASE = new URL("../", document.currentScript.src).pathname.replace(/\/$/, "");
const API = `${ BASE }/v1/product`;
const app = document.getElementById("app");
const modal = document.getElementById("modal");
const state = {
  projects: [],
  meetings: [],
  tasks: [],
  config: {},
  route: [],
  load: 0,
  jobs: new Map(),
  search: "",
  projectFilter: "",
  taskFilter: "",
  key: ""
};
try {
  state.key = sessionStorage.getItem("meeting-agent-api-key") || "";
} catch (_) {
}
const ICONS = {
  meeting: "M4 3h16v18H4z M8 7h8 M8 11h8 M8 15h5",
  grid: "M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
  task: "M9 5h11 M9 12h11 M9 19h11 M3 5l1 1 2-3 M3 12l1 1 2-3 M3 19l1 1 2-3",
  plus: "M12 5v14 M5 12h14",
  arrow: "M9 5l7 7-7 7",
  back: "M15 5l-7 7 7 7",
  search: "M10.5 18a7.5 7.5 0 1 0 0-15 7.5 7.5 0 0 0 0 15 M16 16l5 5",
  check: "M5 12l4 4L19 6",
  link: "M10 13a5 5 0 0 0 7 0l3-3a5 5 0 0 0-7-7l-2 2 M14 11a5 5 0 0 0-7 0l-3 3a5 5 0 0 0 7 7l2-2",
  clock: "M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20 M12 6v6l4 2",
  settings: "M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8 M12 2v3 M12 19v3 M2 12h3 M19 12h3 M5 5l2 2 M17 17l2 2 M5 19l2-2 M17 7l2-2",
  close: "M6 6l12 12 M18 6 6 18",
  upload: "M12 16V3 M7 8l5-5 5 5 M4 15v6h16v-6",
  quote: "M4 5h6v6H5c0 4-2 6-2 6 M14 5h6v6h-5c0 4-2 6-2 6",
  spark: "M12 2l2.5 7.5L22 12l-7.5 2.5L12 22l-2.5-7.5L2 12l7.5-2.5z",
  people: "M9 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8 M2 21v-2a7 7 0 0 1 14 0v2 M16 4a4 4 0 0 1 0 8 M18 15a5 5 0 0 1 4 5v1",
  menu: "M4 6h16 M4 12h16 M4 18h16",
  info: "M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20 M12 11v6 M12 7h.01",
  external: "M14 3h7v7 M21 3l-12 12 M10 3H3v18h18v-7",
  send: "M22 2 9 15 M22 2l-7 20-6-7-7-6z",
  refresh: "M20 7V2l-4 4 M4 17v5l4-4 M20 7a9 9 0 0 0-15-3 M4 17a9 9 0 0 0 15 3",
  folder: "M3 5h7l2 3h9v13H3z"
};
function icon(name, size = 18) {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  for (const [k, v] of Object.entries({
      width: size,
      height: size,
      viewBox: "0 0 24 24",
      fill: "none",
      stroke: "currentColor",
      "stroke-width": "1.6",
      "stroke-linecap": "round",
      "stroke-linejoin": "round",
      "aria-hidden": "true"
    }))
    s.setAttribute(k, v);
  const p = document.createElementNS(s.namespaceURI, "path");
  p.setAttribute("d", ICONS[name] || ICONS.meeting);
  s.append(p);
  return s;
}
function el(tag, attrs = {}, ...children) {
  const n = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value == null)
      continue;
    if (key === "class")
      n.className = value;
    else if (key.startsWith("on"))
      n.addEventListener(key.slice(2).toLowerCase(), value);
    else if (key === "text")
      n.textContent = String(value);
    else if (key in n && !key.startsWith("aria"))
      n[key] = value;
    else
      n.setAttribute(key, value);
  }
  for (const child of children.flat(Infinity))
    if (child != null && child !== false)
      n.append(child instanceof Node ? child : document.createTextNode(String(child)));
  return n;
}
function button(label, action, style = "", symbol) {
  return el("button", {
    class: `btn ${ style }`,
    type: "button",
    onclick: action
  }, symbol && icon(symbol, 15), label);
}
function badge(label, tone = "") {
  return el("span", { class: `badge ${ tone }` }, label);
}
function field(label, control, help) {
  const id = control.id || `field-${ uid() }`;
  control.id = id;
  return el("div", { class: "field" }, el("label", { htmlFor: id }, label), control, help && el("p", { class: "help" }, help));
}
function input(value = "", attrs = {}) {
  return el("input", {
    type: "text",
    value: value ?? "",
    ...attrs
  });
}
function select(options, value = "", attrs = {}) {
  return el("select", { ...attrs }, options.map(([v, l]) => el("option", {
    value: v,
    selected: String(v) === String(value)
  }, l)));
}
function uid() {
  return crypto.randomUUID ? crypto.randomUUID() : `${ Date.now() }-${ Math.random().toString(36).slice(2) }`;
}
function list(value) {
  return Array.isArray(value) ? value : [];
}
function textOf(value) {
  if (typeof value === "string")
    return value;
  return value?.title || value?.text || value?.detail || value?.message || value?.reason || "待核对";
}
function when(value) {
  if (!value)
    return "日期未设置";
  const date = new Date(value);
  return Number.isNaN(date.valueOf()) ? String(value) : date.toLocaleDateString("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit"
  });
}
function dateValue(value) {
  return /^\d{4}-\d{2}-\d{2}$/.test(value || "") ? value : "";
}
function projectName(id) {
  return state.projects.find(p => p.project_id === id)?.name || "未归入项目";
}
function meetingName(id) {
  return state.meetings.find(m => m.meeting_id === id)?.title || "会议行动";
}
function taskStatus(s) {
  return {
    open: "待开始",
    pending: "待开始",
    in_progress: "进行中",
    blocked: "已阻塞",
    blocked_condition: "条件待满足",
    completed: "已完成",
    done: "已完成",
    cancelled: "已取消"
  }[s] || s || "待开始";
}
function runLabel(s) {
  return {
    queued: "排队中",
    running: "整理中",
    completed: "已完成",
    awaiting_approval: "待确认",
    needs_review: "需要补充",
    failed: "整理失败",
    interrupted: "整理中断",
    incomplete: "整理未完成",
    insufficient_evidence: "依据不足",
    budget_exhausted: "整理未完成",
    cancelled: "已取消",
    rejected: "已驳回"
  }[s] || "待整理";
}
function readinessLabel(s) {
  return {
    ready_for_approval: "可审批",
    needs_review: "待人工处理",
    incomplete: "处理不完整",
    insufficient_evidence: "证据不足",
    no_actions: "已核对，无行动",
    answered: "回答已就绪",
    failed: "交付未就绪",
    pending: "尚未就绪",
    approved: "已批准",
    completed: "任务已创建",
    rejected: "已驳回",
    cancelled: "已取消"
  }[s] || "尚未就绪";
}
function readinessTone(s) {
  return ["no_actions", "answered", "approved", "completed"].includes(s) ? "green"
    : ["failed", "rejected", "cancelled"].includes(s) ? "red"
    : s === "pending" ? "purple" : "amber";
}
function runReadiness(run) {
  if (!run)
    return "pending";
  if (run.result?.delivery_readiness)
    return run.result.delivery_readiness;
  if (run.status === "awaiting_approval")
    return "ready_for_approval";
  if (run.status === "completed")
    return run.result?.current_proposal?.status === "executed" ? "completed" : "pending";
  return ["needs_review", "incomplete", "insufficient_evidence", "failed", "rejected", "cancelled"].includes(run.status) ? run.status : "pending";
}
function deliveryBadge(delivery, run) {
  const readiness = delivery?.readiness || runReadiness(run);
  return badge(`交付：${ readinessLabel(readiness) }`, readinessTone(readiness));
}
function tone(s) {
  return [
    "completed",
    "done",
    "delivered",
    "succeeded"
  ].includes(s) ? "green" : [
    "failed",
    "cancelled",
    "rejected"
  ].includes(s) ? "red" : [
    "needs_review",
    "awaiting_approval",
    "blocked",
    "blocked_condition",
    "incomplete",
    "unknown"
  ].includes(s) ? "amber" : "purple";
}
async function api(path, options = {}) {
  const headers = {
    Accept: "application/json",
    ...options.body ? { "Content-Type": "application/json" } : {},
    ...state.key ? { "X-API-Key": state.key } : {},
    ...options.headers
  };
  const response = await fetch(path.startsWith("/v1") ? `${ BASE }${ path }` : `${ API }${ path }`, {
    ...options,
    headers,
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
    cache: "no-store"
  });
  let data;
  try {
    data = await response.json();
  } catch (_) {
    data = {};
  }
  if (!response.ok) {
    const code = data.code || data.error || data.detail;
    const messages = {
      feishu_not_configured: "请先由管理员完成飞书连接配置。",
      feishu_config_invalid: "飞书连接配置无效，请联系管理员检查。",
      feishu_member_mapping_required: "负责人尚未映射到飞书成员。请在项目成员中填写该负责人的飞书 Open ID。",
      feishu_due_invalid: "截止日期不明确。请先把任务期限改为 YYYY-MM-DD，或留空。",
      feishu_condition_unresolved: "任务前置条件尚未满足。请先在任务详情中明确处理条件。",
      feishu_preview_conflict: "任务已在预览后发生变化。请关闭窗口，重新预览后再交付。",
      feishu_delivery_conflict: "存在待处理的旧交付记录。请核对交付状态后继续。",
      feishu_task_ineligible: "这个任务当前不能交付，请先检查任务状态。",
      feishu_guid_invalid: "请填写有效的飞书任务 GUID。",
      feishu_receipt_mismatch: "飞书任务与当前交付记录不匹配，请核对任务后再关联。",
      condition_unresolved: "请先明确确认前置条件已满足，或记录人工豁免，再更新任务状态。",
      meeting_analysis_busy: "这场会议仍在整理中，请等待当前整理完成。",
      job_revision_conflict: "整理版本已更新，请刷新后重新预览修改范围。",
      stale_job_revision: "整理版本已更新，请刷新后重新预览修改范围。",
      job_revision_unchanged: "请至少修改一个阶段的整理要求。",
      review_packet_conflict: "复核草稿已更新，请刷新后核对最新版本。",
      review_packet_not_editable: "当前复核草稿无法修改，请刷新查看最新结果。",
      review_packet_not_resolvable: "当前复核范围尚未完整，暂不能生成提案。请先完成整理。",
      review_resolution_conflict: "这份草稿已被处理，请刷新查看生成的提案。",
      invalid_review_merge: "合并目标必须是保留的其他行动，请检查候选处理方式。",
      invalid_review_patch: "修正后的行动字段不符合要求，请检查标题、状态和前置条件。",
      source_revision_conflict: "会议原文版本已变化，请重新整理后核对。"
    };
    const e = new Error(messages[code] || (response.status === 401 ? "请输入工作区 API 密钥后连接。" : response.status === 409 ? "内容或状态已更新，请刷新后重试。" : response.status === 422 ? `填写的信息不符合要求，请检查必填字段。${ list(data.issues).map(i => i.loc?.slice(1).join(".")).filter(Boolean).join("、") }` : response.status === 503 ? "服务暂不可用，请检查服务器配置后重试。" : "操作未完成，请检查填写内容或稍后重试。"));
    e.status = response.status;
    e.data = data;
    throw e;
  }
  return data;
}
function toast(message, error = false) {
  const n = document.getElementById("toast");
  n.textContent = message;
  n.classList.toggle("error", error);
  n.hidden = false;
  clearTimeout(state.toastTimer);
  state.toastTimer = setTimeout(() => {
    n.hidden = true;
  }, 5000);
}
function showError(container, error) {
  container.replaceChildren(el("div", {
    class: "form-error",
    role: "alert"
  }, error.message || "操作失败，请重试。"));
}
async function guarded(btn, action, errors) {
  btn.disabled = true;
  const label = btn.textContent;
  btn.textContent = "处理中…";
  try {
    await action();
  } catch (e) {
    if (errors)
      showError(errors, e);
    else
      toast(e.message, true);
  } finally {
    if (btn.isConnected) {
      btn.disabled = false;
      btn.textContent = label;
    }
  }
}
function navigate(path) {
  if (location.hash === `#/${ path }`)
    renderRoute();
  else
    location.hash = `/${ path }`;
  modal.close();
}
function empty(title, description, action, symbol = "meeting") {
  return el("div", { class: "empty" }, el("div", { class: "empty-icon" }, icon(symbol, 27)), el("h3", {}, title), el("p", {}, description), action);
}
function heading(title, description, actions) {
  return el("div", { class: "page-heading" }, el("div", {}, el("h1", {}, title), description && el("p", {}, description)), actions);
}
function panel(title, body, extra) {
  return el("section", { class: "panel" }, el("div", { class: "panel-head" }, el("h2", {}, title), extra), el("div", {
    class: "padded",
    style: "padding:20px 22px"
  }, body));
}
function openModal(title, body) {
  modal.replaceChildren(el("div", { class: "modal-heading" }, el("h2", { id: "modal-title" }, title), el("button", {
    class: "icon-button",
    type: "button",
    "aria-label": "关闭",
    onclick: () => modal.close()
  }, icon("close"))), el("div", { class: "modal-body" }, body));
  if (!modal.open)
    modal.showModal();
}
function safeLink(url, label) {
  try {
    const parsed = new URL(url, location.origin);
    if (![
        "http:",
        "https:"
      ].includes(parsed.protocol))
      return el("span", { class: "muted" }, label);
    return el("a", {
      href: parsed.href,
      target: "_blank",
      rel: "noopener noreferrer",
      class: "text-button"
    }, label, icon("external", 12));
  } catch (_) {
    return el("span", {}, label);
  }
}
function sidebar() {
  const active = state.route[0] || "meetings";
  const nav = (id, label, symbol, count) => el("button", {
    class: `nav-item ${ active === id ? "active" : "" }`,
    onclick: () => navigate(id)
  }, icon(symbol, 17), label, count > 0 && el("span", { class: "nav-count" }, count));
  return el("aside", {
    class: "sidebar",
    id: "sidebar"
  }, el("a", {
    class: "brand",
    href: "#/meetings"
  }, el("span", { class: "brand-mark" }, icon("meeting", 21)), el("span", {}, el("span", { class: "brand-name" }, "DecisionOps"), el("small", {}, "会议行动确认助手"))), el("div", { class: "nav-label" }, "工作空间"), nav("meetings", "会议", "meeting", state.meetings.length), nav("tasks", "行动跟进", "task", state.tasks.filter(t => ![
    "completed",
    "cancelled"
  ].includes(t.status)).length), nav("projects", "项目", "grid"), el("div", { class: "nav-label" }, "我的项目"), state.projects.slice(0, 6).map(p => el("button", {
    class: `nav-item ${ active === "projects" && state.route[1] === p.project_id ? "active" : "" }`,
    onclick: () => navigate(`projects/${ p.project_id }`)
  }, el("span", { class: "project-dot" }), el("span", { class: "truncate" }, p.name))), el("button", {
    class: "nav-item",
    onclick: newProject
  }, icon("plus", 15), "新建项目"), el("div", { class: "spacer" }), nav("integrations", "飞书任务", "link"), el("div", { class: "sidebar-footer" }, el("div", { class: "row" }, el("span", { class: "avatar" }, "我"), el("div", {}, el("p", {}, "本地工作空间"), el("small", { class: "muted" }, el("span", { class: "local-dot" }), "数据存储在此设备")))));
}
function shell() {
  const names = {
    meetings: "会议",
    tasks: "行动跟进",
    projects: "项目",
    integrations: "飞书任务"
  };
  const content = el("main", {
    class: "content",
    id: "main-content",
    tabIndex: -1
  });
  app.replaceChildren(el("div", { class: "app-shell" }, sidebar(), el("button", {
    class: "mobile-backdrop",
    "aria-label": "关闭导航",
    onclick: toggleMenu
  }), el("div", { class: "main-shell" }, el("header", { class: "topbar" }, el("div", { class: "row" }, el("button", {
    class: "icon-button mobile-menu",
    "aria-label": "打开导航",
    onclick: toggleMenu
  }, icon("menu")), el("div", { class: "breadcrumb" }, "工作空间", icon("arrow", 11), el("strong", {}, names[state.route[0]] || "会议"))), el("div", { class: "topbar-actions" }, el("span", { class: "environment" }, el("span", { class: "local-dot" }), state.config.fake ? "离线演示模式" : "本地优先"), el("button", {
    class: "icon-button",
    "aria-label": "连接设置",
    title: "连接设置",
    onclick: connectionSettings
  }, icon("settings", 17)))), content)));
  return content;
}
function toggleMenu() {
  document.getElementById("sidebar")?.classList.toggle("open");
  document.querySelector(".mobile-backdrop")?.classList.toggle("open");
}
async function refreshData() {
  const results = await Promise.all([
    api("/projects"),
    api("/meetings"),
    api("/tasks"),
    api("/config")
  ]);
  [state.projects, state.meetings, state.tasks, state.config] = results;
}
async function renderRoute() {
  state.route = (location.hash ? location.hash.replace(/^#\/?/, "") : location.pathname.replace(new RegExp(`^${ BASE }/?`), "")).split("/").filter(Boolean);
  const ticket = ++state.load;
  let main = shell();
  main.append(el("div", { class: "loading-page" }, el("span", { class: "spinner" }), "正在加载工作空间…"));
  try {
    await refreshData();
    if (ticket !== state.load)
      return;
    main = shell();
    const fresh = main;
    const [view, id] = state.route;
    if (view === "projects" && id)
      await projectDetail(fresh, id, ticket);
    else if (view === "projects")
      projectsPage(fresh);
    else if (view === "tasks")
      tasksPage(fresh);
    else if (view === "integrations")
      await integrationsPage(fresh);
    else if (view === "meetings" && id)
      await meetingDetail(fresh, id, ticket);
    else
      meetingsPage(fresh);
  } catch (e) {
    if (ticket !== state.load)
      return;
    main.replaceChildren(el("div", { class: "error-page" }, empty("工作空间暂时无法加载", e.message, button(e.status === 401 ? "连接工作区" : "重新加载", e.status === 401 ? connectionSettings : renderRoute, "primary", e.status === 401 ? "settings" : "refresh"), "info")));
  }
}
function connectionSettings() {
  const key = input(state.key, {
    type: "password",
    autocomplete: "off",
    placeholder: "仅配置了服务端密钥时需要"
  });
  const errors = el("div");
  const form = el("form", { class: "stack" }, el("p", { class: "small muted" }, "本机默认无需密钥。共享服务请填写管理员分配的工作区 API 密钥；仅保留在当前浏览器会话。"), field("工作区 API 密钥", key), errors);
  const save = button("连接", () => {
  }, "primary");
  form.append(el("div", { class: "form-footer" }, save));
  form.onsubmit = e => {
    e.preventDefault();
    guarded(save, async () => {
      state.key = key.value.trim();
      try {
        if (state.key)
          sessionStorage.setItem("meeting-agent-api-key", state.key);
        else
          sessionStorage.removeItem("meeting-agent-api-key");
      } catch (_) {
      }
      await refreshData();
      modal.close();
      renderRoute();
    }, errors);
  };
  save.type = "submit";
  openModal("连接工作区", form);
}
function stat(label, value, description, symbol) {
  return el("div", { class: "stat" }, el("div", {}, el("p", { class: "stat-label" }, label), el("div", { class: "stat-value" }, value), el("p", { class: "stat-foot" }, description)), el("span", { class: "stat-icon" }, icon(symbol, 18)));
}
function meetingsPage(main) {
  const pending = state.meetings.filter(m => m.delivery
    ? ["needs_review", "ready_for_approval"].includes(m.delivery.readiness)
    : ["needs_review", "awaiting_approval"].includes(m.latest_run?.status));
  main.append(heading("把会议，变成下一步行动", "整理讨论，确认行动，让每一次会议都有后续。", button("导入会议", newMeeting, "primary", "plus")), el("div", { class: "stats" }, stat("全部会议", state.meetings.length, "汇集每一次讨论与决定", "meeting"), stat("待跟进行动", state.tasks.filter(t => ![
    "completed",
    "cancelled"
  ].includes(t.status)).length, "从已确认的会议行动继续推进", "task"), stat("等待确认", pending.length, "补齐信息，核对后创建任务", "clock")));
  const rows = el("div", { class: "panel" });
  const search = input(state.search, {
    placeholder: "搜索会议名称…",
    "aria-label": "搜索会议名称"
  });
  const projects = select([
    [
      "",
      "全部项目"
    ],
    ...state.projects.map(p => [
      p.project_id,
      p.name
    ])
  ], state.projectFilter, {
    class: "control",
    "aria-label": "筛选项目"
  });
  const draw = () => {
    const filtered = [...state.meetings].filter(m => (!search.value || m.title.toLowerCase().includes(search.value.toLowerCase())) && (!projects.value || m.project_id === projects.value));
    rows.replaceChildren(...filtered.length ? filtered.map(meetingRow) : [empty(state.meetings.length ? "没有找到匹配的会议" : "从第一场会议开始", state.meetings.length ? "试试其他关键词，或查看全部项目。" : "粘贴会议转写或上传文本，生成可以核对、修改和跟进的行动。", state.meetings.length ? null : button("导入会议", newMeeting, "primary", "plus"))]);
  };
  search.oninput = () => {
    state.search = search.value;
    draw();
  };
  projects.onchange = () => {
    state.projectFilter = projects.value;
    draw();
  };
  main.append(el("div", { class: "section-heading" }, el("h2", {}, "最近会议", el("span", { class: "count" }, `${ state.meetings.length } 场`))), el("div", { class: "toolbar" }, el("div", { class: "search-wrap" }, icon("search", 15), search), el("div", { class: "spacer" }), projects), rows, el("div", { class: "hint-card" }, icon("spark", 21), el("div", {}, el("h3", {}, "每一项行动，都能回到原文"), el("p", {}, "AI 整理的内容由你核对。补充负责人、调整日期，再确认创建任务。"))), el("div", { class: "footer-note" }, icon("link", 12), "确认后的任务，可继续在飞书中推进"));
  draw();
}
function meetingRow(m) {
  return el("button", {
    class: "meeting-row",
    onclick: () => navigate(`meetings/${ m.meeting_id }`)
  }, el("span", { class: "meeting-icon" }, icon("meeting", 19)), el("div", { class: "grow" }, el("div", { class: "meeting-title truncate" }, m.title), el("div", { class: "meeting-meta" }, projectName(m.project_id), "·", when(m.meeting_date), m.task_count != null && `· ${ m.task_count } 项行动`)), el("span", { class: "meeting-date" }, when(m.created_at)),
    el("div", { class: "meeting-status" }, badge(`运行：${ runLabel(m.latest_job?.status || m.latest_run?.status) }`, tone(m.latest_job?.status || m.latest_run?.status)), m.delivery && deliveryBadge(m.delivery, m.latest_run)), icon("arrow", 13));
}
function newMeeting(defaultProject = "") {
  if (typeof defaultProject !== "string")
    defaultProject = "";
  const title = input("", {
    required: true,
    maxLength: 200,
    placeholder: "例如：产品研发周会"
  });
  const transcript = el("textarea", {
    required: true,
    rows: 9,
    placeholder: "粘贴会议转写，保留发言人和上下文…",
    maxLength: 200000
  });
  const date = input("", { type: "date" });
  const zone = input(Intl.DateTimeFormat().resolvedOptions().timeZone || "Asia/Shanghai", { required: true });
  const project = select([
    [
      "",
      "暂不归入项目"
    ],
    ...state.projects.map(p => [
      p.project_id,
      p.name
    ])
  ], defaultProject);
  const file = input("", {
    type: "file",
    accept: ".txt,.md,.srt,.json,text/plain,application/json"
  });
  const errors = el("div");
  let segments = [];
  file.onchange = async () => {
    try {
      const f = file.files[0];
      if (!f)
        return;
      if (f.size > 850000)
        throw new Error("文件过大，请选择小于 850 KB 的转写文本。");
      const raw = await f.text();
      segments = [];
      if (f.name.toLowerCase().endsWith(".json")) {
        const data = JSON.parse(raw);
        if (typeof data.transcript !== "string")
          throw new Error("JSON 需要包含 transcript 文本字段。");
        transcript.value = data.transcript;
        title.value = data.title || f.name.replace(/\.[^.]+$/, "");
        date.value = data.meeting_date || "";
        if (data.meeting_timezone)
          zone.value = data.meeting_timezone;
        segments = list(data.segments);
      } else {
        transcript.value = raw.replace(/^\uFEFF/, "");
        if (!title.value)
          title.value = f.name.replace(/\.[^.]+$/, "");
      }
      errors.replaceChildren();
    } catch (e) {
      showError(errors, new Error(e instanceof SyntaxError ? "JSON 格式不正确，请检查文件。" : e.message));
    }
  };
  transcript.oninput = () => {
    segments = [];
  };
  const form = el("form", { class: "stack" }, field("会议名称", title), el("div", { class: "field-grid" }, field("所属项目", project), field("会议日期（可选）", date, "不确定时留空，不自动推断会议日期。")), field("会议时区", zone), el("label", { class: "upload" }, icon("upload", 22), "上传 TXT、Markdown、SRT 或 JSON", el("small", {}, "转写文本最多 200,000 个字符"), file), field("会议转写", transcript), button("填入示例会议", () => {
    title.value = state.config.fake ? "离线流程演示 · 固定格式样例" : "产品研发周会 · 行动确认示例";
    date.value = "2026-10-08";
    transcript.value = state.config.fake
      ? "离线演示：以下为固定格式的合成样例，仅用于体验核对、批准和跟进流程，不代表真实会议理解效果。\n决定：先完成会议行动核对页面，录音接入放到下一阶段。\n行动：整理验收清单；负责人：小林；截止：2026-10-12。\n行动：完成原文定位页面；负责人：陈宇；截止：2026-10-13。"
      : "林青：这次我们先上线会议行动核对页面，录音接入放到下一阶段。\n陈宇：我负责实现原文定位和行动编辑，10 月 12 日前交付。\n林青：好的。林青负责 10 月 13 日前整理用户测试反馈。\n陈宇：飞书集成需要等管理员授权，授权完成后再联调。\n林青：确认。下次周会检查行动核对页面的测试进度。";
    segments = [];
  }, "soft"), errors);
  const submit = button("导入并查看", () => {
  }, "primary", "plus");
  submit.type = "submit";
  form.append(el("div", { class: "form-footer" }, button("取消", () => modal.close()), submit));
  form.onsubmit = e => {
    e.preventDefault();
    guarded(submit, async () => {
      const payload = {
        title: title.value.trim(),
        transcript: transcript.value,
        meeting_timezone: zone.value.trim()
      };
      if (!payload.title || !payload.transcript.trim())
        throw new Error("请填写会议名称与转写。");
      if (Array.from(payload.transcript).length > 200000)
        throw new Error("转写超过 200,000 个字符，请拆分文件。");
      if (date.value)
        payload.meeting_date = date.value;
      if (project.value)
        payload.project_id = project.value;
      if (segments.length)
        payload.segments = segments;
      const m = await api("/meetings", {
        method: "POST",
        body: payload
      });
      toast("会议已导入，可以开始整理。");
      navigate(`meetings/${ m.meeting_id }`);
    }, errors);
  };
  openModal("导入会议", form);
}
function newProject() {
  const name = input("", {
    required: true,
    maxLength: 120,
    placeholder: "例如：会议助手研发"
  });
  const description = el("textarea", {
    rows: 3,
    maxLength: 2000,
    placeholder: "这个项目希望达成什么？"
  });
  const errors = el("div");
  const form = el("form", { class: "stack" }, field("项目名称", name), field("项目说明", description), errors);
  const submit = button("创建项目", () => {
  }, "primary", "plus");
  submit.type = "submit";
  form.append(el("div", { class: "form-footer" }, submit));
  form.onsubmit = e => {
    e.preventDefault();
    guarded(submit, async () => {
      const p = await api("/projects", {
        method: "POST",
        body: {
          name: name.value.trim(),
          description: description.value.trim()
        }
      });
      navigate(`projects/${ p.project_id }`);
      toast("项目已创建。");
    }, errors);
  };
  openModal("新建项目", form);
}
function projectsPage(main) {
  main.append(heading("项目", "把连续的会议和行动，放回同一条工作主线。", button("新建项目", newProject, "primary", "plus")));
  if (!state.projects.length) {
    main.append(el("div", { class: "panel" }, empty("为持续推进的工作建一个项目", "归集相关会议，带出未完成行动，在下一场会议继续讨论。", button("新建项目", newProject, "primary", "plus"), "folder")));
    return;
  }
  main.append(el("div", { class: "project-grid" }, state.projects.map(p => {
    const meetings = state.meetings.filter(m => m.project_id === p.project_id);
    const tasks = state.tasks.filter(t => t.project_id === p.project_id && ![
      "completed",
      "cancelled"
    ].includes(t.status));
    return el("button", {
      class: "panel project-card",
      onclick: () => navigate(`projects/${ p.project_id }`)
    }, el("div", { class: "row spread" }, el("span", { class: "project-monogram" }, Array.from(p.name)[0]), icon("arrow", 14)), el("div", {}, el("h3", {}, p.name), el("p", { style: "margin-top:7px" }, p.description || "记录会议决定，持续跟进行动。")), el("footer", {}, `${ meetings.length } 场会议`, `${ tasks.length } 项待跟进`));
  })));
}
async function projectDetail(main, id, ticket) {
  const [project, agenda] = await Promise.all([
    api(`/projects/${ id }`),
    api(`/projects/${ id }/agenda`)
  ]);
  if (ticket !== state.load)
    return;
  const meetings = list(project.meetings).length
    ? project.meetings.map(m => ({...m, ...state.meetings.find(row => row.meeting_id === m.meeting_id), project_id: id}))
    : state.meetings.filter(m => m.project_id === id);
  const openTasks = list(agenda.open_tasks || agenda.tasks || agenda.unfinished_tasks);
  main.append(heading(project.name, project.description || "让每次会议接上之前的进展。", el("div", { class: "row wrap" }, button("共享", () => shareProject(project), "", "link"), button("导入会议", () => newMeeting(id), "primary", "plus"))), el("div", { class: "stats" }, stat("项目会议", meetings.length, "所有讨论都能回到出处", "meeting"), stat("待跟进行动", openTasks.length, "下次会议可继续确认进展", "task"), stat("项目成员", list(project.members).length, "负责人可以映射到飞书成员", "people")));
  const left = el("div", { class: "stack" });
  const suggestions = list(agenda.agenda || agenda.suggested_agenda || agenda.agenda_items || agenda.next_meeting_agenda || agenda.suggested_topics);
  left.append(panel("下次会议 · 建议议题", suggestions.length ? el("div", {}, suggestions.map((item, i) => el("div", { class: "agenda-item" }, el("span", { class: "agenda-number" }, i + 1), el("div", {}, textOf(item), item.reason && el("small", {
    class: "muted",
    style: "display:block;margin-top:3px"
  }, item.reason))))) : el("p", { class: "small muted" }, "确认会议行动后，这里会汇集未完成事项和阻塞问题。"), badge("跟进提示", "purple")));
  left.append(panel("未完成行动", openTasks.length ? el("div", {}, openTasks.map(task => el("button", {
    class: "agenda-item",
    style: "width:100%;text-align:left",
    onclick: () => taskDetail(task.task_id)
  }, icon("task", 16), el("div", { class: "grow" }, el("p", {}, task.title), el("small", { class: "muted" }, `${ task.owner || "负责人待定" } · ${ task.due_date || "未定期限" }`)), badge(taskStatus(task.status), tone(task.status))))) : el("p", { class: "small muted" }, "当前没有待跟进的已确认任务。")));
  const decisions = list(agenda.decisions || agenda.decision_changes);
  left.append(panel("决定与变更", decisions.length ? el("div", {}, decisions.map(d => el("div", { class: "claim" }, el("div", { class: "row wrap" }, el("strong", {}, d.title || d.text || d.detail), d.status === "superseded" ? badge("已被更新") : badge("当前决定", "green"), d.supersedes_id && badge("更新了既有决定", "amber")), d.detail && d.detail !== d.title && el("p", {
    class: "small subtle",
    style: "margin-top:5px"
  }, d.detail), el("small", { class: "muted" }, d.meeting_id ? meetingName(d.meeting_id) : "人工确认记录"), d.meeting_id && button("查看会议", () => navigate(`meetings/${ d.meeting_id }`), "compact soft"), d.status !== "superseded" && button("记录变更", () => newDecision(project, d), "compact")))) : el("p", { class: "small muted" }, "可以把已确认的关键决定记录在这里，后续变更会保留前后关联。"), button("记录决定", () => newDecision(project), "compact soft", "plus")));
  if (list(agenda.task_links).length) {
    left.append(panel("行动之间的关联", el("div", {}, agenda.task_links.map(relation => {
      const source = state.tasks.find(t => t.task_id === relation.task_id);
      const target = state.tasks.find(t => t.task_id === relation.related_task_id);
      return el("div", {class:"agenda-item"}, icon("link",15), el("div", {},
        el("p", {}, `${source?.title || "行动"} → ${target?.title || "关联行动"}`),
        badge(relation.relation === "duplicate" ? "人工标记重复" : "后续行动", "purple"),
        el("p", {class:"small muted"}, relation.reason)));
    }))));
  }
  left.append(el("div", {}, el("div", { class: "section-heading" }, el("h2", {}, "项目会议")), el("div", { class: "panel" }, meetings.length ? meetings.map(meetingRow) : empty("还没有会议", "将会议归入这个项目，开始积累连续的工作记录。", button("导入会议", () => newMeeting(id), "soft", "plus")))));
  const right = el("div", { class: "stack" }, panel("项目成员", list(project.members).length ? el("div", {}, project.members.map(m => el("div", { class: "member-row" }, el("span", { class: "avatar" }, Array.from(m.name || "成员")[0]), el("div", { class: "grow" }, el("p", {}, m.name), el("small", { class: "muted" }, m.email || "项目成员")), m.feishu_open_id && badge("已映射", "green"), button("编辑", () => newMember(project, m), "compact")))) : el("p", { class: "small muted" }, "添加成员，将会议中的负责人关联到真实的协作者。"), button("添加", () => newMember(project), "compact soft", "plus")), el("div", {
    class: "hint-card",
    style: "margin-top:0"
  }, icon("info", 18), el("div", {}, el("h3", {}, "关于共享"), el("p", {}, "共享链接展示项目进度、已确认任务及其原文引用片段。不会分享转写全文、待审批草稿或成员映射。"))));
  main.append(el("div", { class: "project-layout" }, left, right));
}
function newMember(project, member) {
  const name = input(member?.name || "", {
      required: true,
      maxLength: 100,
      placeholder: "与会议行动中的负责人姓名一致"
    }), email = input(member?.email || "", {
      type: "email",
      placeholder: "可选"
    }), openId = input(member?.feishu_open_id || "", {
      placeholder: "ou_…（可选）",
      autocomplete: "off"
    }), errors = el("div");
  const form = el("form", { class: "stack" }, field("成员姓名", name), field("邮箱", email), field("飞书 Open ID", openId, "用于把任务交付给对应的飞书成员，由工作区管理员提供。"), errors);
  const submit = button(member ? "保存成员" : "添加成员", () => {
  }, "primary");
  submit.type = "submit";
  form.append(el("div", { class: "form-footer" }, submit));
  form.onsubmit = e => {
    e.preventDefault();
    guarded(submit, async () => {
      const body = {
        name: name.value.trim(),
        email: email.value.trim() || null,
        feishu_open_id: openId.value.trim() || null
      };
      await api(`/projects/${ project.project_id }/members${ member ? `/${ member.member_id }` : "" }`, {
        method: member ? "PATCH" : "POST",
        body
      });
      modal.close();
      renderRoute();
      toast(member ? "成员已更新。" : "成员已添加。");
    }, errors);
  };
  openModal(member ? "编辑项目成员" : "添加项目成员", form);
}
function newDecision(project, previous) {
  const title = input(previous?.title || "", {
      required: true,
      maxLength: 200
    }), detail = el("textarea", {
      required: true,
      rows: 4,
      maxLength: 4000,
      placeholder: "明确记录本次确认的决定及原因。"
    }), meeting = select([
      [
        "",
        "选择来源会议"
      ],
      ...state.meetings.filter(m => m.project_id === project.project_id).map(m => [
        m.meeting_id,
        m.title
      ])
    ], "", { required: true }), errors = el("div");
  const form = el("form", { class: "stack" }, previous && el("div", { class: "alert info" }, "此次记录将作为新决定，保留与原决定的变更关联。"), field("来源会议", meeting), field("决定标题", title), field("决定内容", detail), errors);
  const submit = button("保存决定", () => {
  }, "primary");
  submit.type = "submit";
  form.append(el("div", { class: "form-footer" }, submit));
  form.onsubmit = e => {
    e.preventDefault();
    guarded(submit, async () => {
      const body = {
        meeting_id: meeting.value,
        title: title.value.trim(),
        detail: detail.value.trim()
      };
      if (previous)
        body.supersedes_id = previous.decision_id;
      await api(`/projects/${ project.project_id }/decisions`, {
        method: "POST",
        body
      });
      modal.close();
      renderRoute();
      toast("决定已记录。");
    }, errors);
  };
  openModal(previous ? "记录决定变更" : "记录已确认的决定", form);
}
async function shareProject(project) {
  const body = el("div", { class: "stack" }, el("p", { class: "small muted" }, "持有链接的人可以查看项目概况、会议名称、已确认任务与决定，以及已确认任务的原文引用片段。转写全文、待审批草稿、成员映射和连接密钥不在分享范围内。链接默认 7 天后过期，可随时撤销。"));
  const errors = el("div"), links = el("div", { class: "stack" });
  const refresh = async () => {
    const rows = await api(`/projects/${ project.project_id }/share-links`);
    links.replaceChildren(...list(rows).map(row => {
      const url = row.url ? new URL(row.url, location.origin).href : null;
      return el("div", { class: "check-item" }, el("div", { class: "grow" }, el("p", {}, row.revoked ? "已撤销" : `有效期至 ${ when(row.expires_at) }`), url && safeLink(url, "打开共享页")), url && button("复制链接", () => copyText(url), "compact"), !row.revoked && button("撤销", e => guarded(e.currentTarget, async () => {
        await api(`/projects/${ project.project_id }/share-links/${ row.share_id }`, { method: "DELETE" });
        await refresh();
        toast("共享链接已撤销。");
      }, errors), "compact danger"));
    }));
  };
  body.append(button("创建 7 天共享链接", e => guarded(e.currentTarget, async () => {
    const row = await api(`/projects/${ project.project_id }/share-links`, {
      method: "POST",
      body: { expires_in_days: 7 }
    });
    await refresh();
    if (row.url) {
      const url = new URL(row.url, location.origin).href;
      links.prepend(el("div", { class: "alert success" }, safeLink(url, "新建共享链接"), button("复制链接", () => copyText(url), "compact")));
    }
  }, errors), "primary", "link"), errors, links);
  openModal("共享项目进度", body);
  try {
    await refresh();
  } catch (e) {
    showError(errors, e);
  }
}
async function copyText(value) {
  try {
    await navigator.clipboard.writeText(value);
    toast("链接已复制。");
  } catch (_) {
    const valueInput = input(value, { readOnly: true });
    openModal("复制链接", el("div", { class: "stack" }, el("p", { class: "small muted" }, "浏览器未允许自动复制，请选中以下链接后复制。"), valueInput));
    valueInput.select();
  }
}
async function meetingDetail(main, id, ticket) {
  const data = await api(`/meetings/${ id }/overview`);
  if (ticket !== state.load)
    return;
  const meeting = data.meeting;
  const latestJob = list(data.jobs).find(j => j.kind === "analysis");
  if (latestJob) {
    state.jobs.set(id, latestJob);
    if ([
        "queued",
        "running"
      ].includes(latestJob.status))
      pollJob(id, latestJob.job_id);
  }
  const run = latestJob?.run || data.latest_run;
  const result = run?.result || {};
  const proposal = result.current_proposal || data.proposal;
  const analyze = button(run ? "重新整理" : "开始整理", e => guarded(e.currentTarget, () => startAnalysis(id)), "primary", "spark");
  const active = state.jobs.get(id);
  if (active && [
      "queued",
      "running"
    ].includes(active.status))
    analyze.disabled = true;
  main.append(el("div", { class: "page-heading detail-heading" }, el("div", { class: "grow" }, el("button", {
    class: "text-button",
    style: "margin-bottom:13px",
    onclick: () => navigate("meetings")
  }, icon("back", 12), "全部会议"), el("h1", {}, meeting.title), el("div", { class: "detail-meta" }, el("span", {}, when(meeting.meeting_date)), "·", el("button", {
    class: "text-button",
    onclick: () => assignProject(meeting, data.project_id || meeting.project_id)
  }, projectName(data.project_id || meeting.project_id)), "·", el("span", {}, `${ Array.from(meeting.transcript).length.toLocaleString() } 字`), badge(`运行：${ active ? runLabel(active.status) : runLabel(run?.status) }`, tone(active?.status || run?.status)), deliveryBadge(active?.delivery, run))), el("div", {
    class: "row wrap",
    style: "padding-top:8px"
  }, analyze)));
  if (state.config.fake)
    main.append(el("div", {
      class: "alert info",
      style: "margin-bottom:20px"
    }, "当前为离线演示模式，生成结果来自演示模型。切换真实模型需由服务端完成配置。"));
  const progressHost = el("div", {
    id: "job-progress",
    style: "margin-bottom:20px"
  });
  main.append(progressHost);
  if (active)
    renderJob(progressHost, active, id);
  if (latestJob?.producer_plan)
    main.append(renderProducer(latestJob, id));
  if (run && [
      "failed",
      "incomplete",
      "budget_exhausted",
      "needs_migration",
      "insufficient_evidence"
    ].includes(run.status)) {
    main.append(el("div", {
      class: "result-warning",
      style: "margin-bottom:20px"
    }, "本次整理未形成完整可批准的结果。下方如有内容仅供核对，请先检查失败原因或重新整理。", run.error?.retryable && button("恢复整理", e => guarded(e.currentTarget, async () => {
      await api(`/v1/runs/${ run.run_id }/retry`, { method: "POST" });
      await renderRoute();
    }), "compact")));
  }
  const transcriptBody = el("div", {
    class: "transcript-body",
    id: "transcript-text",
    tabIndex: 0
  }, meeting.transcript);
  const source = el("aside", { class: "panel transcript-panel" }, el("div", { class: "panel-head" }, el("h2", { class: "row" }, icon("quote", 15), "会议原文"), button("清除高亮", () => transcriptBody.replaceChildren(document.createTextNode(meeting.transcript)), "compact")), transcriptBody, el("div", { class: "transcript-footer" }, "点击内容下方的引用，定位相关发言"));
  const cite = citation => citationButton(citation, meeting, transcriptBody);
  const left = el("div", { class: "stack" });
  const tabs = el("div", { class: "tabs" });
  const sections = el("div", { class: "stack" });
  const showTab = tab => {
    tabs.querySelectorAll("button").forEach(b => b.classList.toggle("active", b.dataset.tab === tab));
    sections.replaceChildren();
    if (tab === "actions") {
      renderSpecialists(sections, result, cite);
      renderProposal(sections, {
        meeting,
        run,
        proposal,
        result,
        delivery: active?.delivery,
        cite
      });
    }
    else if (tab === "questions")
      renderQuestions(sections, meeting, cite, data.runs);
    else
      renderSummary(sections, data, cite);
  };
  for (const [tab, label] of [
      [
        "overview",
        "会议概览"
      ],
      [
        "actions",
        `行动核对${ proposal?.actions?.length ? ` · ${ proposal.actions.length }` : "" }`
      ],
      [
        "questions",
        "会议问答"
      ]
    ]) {
    tabs.append(el("button", {
      class: "tab",
      dataset: undefined,
      "data-tab": tab,
      onclick: () => showTab(tab)
    }, label));
  }
  left.append(tabs, sections);
  main.append(el("div", { class: "detail-grid" }, left, source));
  showTab(proposal || result.review_packet ? "actions" : "overview");
}
function citationButton(c, meeting, transcript) {
  return el("button", {
    class: "citation",
    title: c.quote || "定位会议原文",
    onclick: () => {
      const points = Array.from(meeting.transcript);
      let start = c.char_start, end = c.char_end;
      if (!Number.isInteger(start) || !Number.isInteger(end)) {
        const index = meeting.transcript.indexOf(c.quote || "\0");
        if (index < 0) {
          toast("这条引用没有可定位的原文范围。", true);
          return;
        }
        start = Array.from(meeting.transcript.slice(0, index)).length;
        end = start + Array.from(c.quote).length;
      }
      if (start < 0 || end > points.length || end <= start) {
        toast("引用范围已失效，请刷新会议。", true);
        return;
      }
      const mark = el("mark", {}, points.slice(start, end).join(""));
      transcript.replaceChildren(document.createTextNode(points.slice(0, start).join("")), mark, document.createTextNode(points.slice(end).join("")));
      mark.scrollIntoView({
        behavior: "smooth",
        block: "center"
      });
    }
  }, icon("quote", 11), el("span", {}, c.quote || "查看原文"));
}
function renderSummary(host, data, cite) {
  const result = data.latest_run?.result || {};
  const summary = data.summary;
  let claims = Array.isArray(summary) ? summary : list(summary?.answer || summary?.draft?.answer || summary?.result?.draft?.answer);
  if (!claims.length)
    claims = list(result.draft?.answer);
  const decisions = list(data.decisions);
  if (!claims.length && !decisions.length) {
    host.append(el("div", { class: "panel" }, empty("先整理这场会议", "整理后在这里查看会议概览、关键决定和待确认问题。", null, "spark")));
  } else
    host.append(panel("会议概览", el("div", {}, claims.length ? claims.map(c => el("div", { class: "claim" }, el("p", {}, textOf(c)), list(c.citations).map(cite))) : el("p", { class: "small muted" }, typeof summary === "string" ? summary : "暂无概览"))));
  if (decisions.length)
    host.append(panel("关键决定", el("div", {}, decisions.map(d => el("div", { class: "claim" }, el("p", {}, d.title || d.text || d.detail), d.detail && el("p", { class: "small subtle" }, d.detail), list(d.citations).map(cite))))));
  const uncertainties = [
    ...list(result.draft?.uncertainties),
    ...list(summary?.result?.draft?.uncertainties || summary?.uncertainties)
  ];
  if (uncertainties.length)
    host.append(panel("待确认问题", el("div", {}, uncertainties.map(u => el("div", { class: "agenda-item" }, icon("info", 15), textOf(u)))), badge(`${ uncertainties.length } 项`, "amber")));
}
function phaseLabel(phase) {
  if (typeof phase === "string" && phase.startsWith("requirement:"))
    return `${ phaseLabel(phase.slice("requirement:".length)) }要求`;
  return { summary: "会议概览与决定", actions: "会议行动", question: "会议问答", source: "会议原文", configuration: "处理配置", config: "处理配置" }[phase] || phase || "整理阶段";
}
function renderProducer(job, meetingId) {
  const phases = list(job.producer_plan?.tasks);
  const phaseResults = list(job.delivery?.phase_results);
  const busy = ["queued", "running"].includes(job.status);
  const revise = button("调整要求并局部重算", () => reviseAnalysis(job, meetingId), "compact soft", "refresh");
  revise.disabled = busy;
  const body = el("div", { class: "producer-body stack" },
    el("p", { class: "small muted" }, "每个阶段保留输入要求与产物版本。调整要求后先预览受影响范围，再生成新一版整理结果。"),
    el("div", { class: "producer-phases" }, phases.map(task => {
      const artifact = list(job.artifacts).find(a => a.phase === task.phase);
      const delivery = phaseResults.find(p => p.phase === task.phase);
      return el("article", { class: "producer-phase" },
        el("div", { class: "row spread wrap" }, el("h3", {}, task.label || phaseLabel(task.phase)), delivery && badge(delivery.readiness_label || readinessLabel(delivery.readiness), readinessTone(delivery.readiness))),
        el("p", { class: "small subtle preserve-lines" }, task.objective),
        list(task.acceptance_criteria).length && el("ul", { class: "producer-criteria small muted" }, task.acceptance_criteria.map(c => el("li", {}, textOf(c)))),
        artifact && el("div", { class: "artifact-meta" }, badge(artifact.label || task.required_artifact || "阶段产物"), artifact.reused_from_job_id && badge("复用既有产物", "purple"), el("small", { class: "muted" }, `产物 ${ artifact.artifact_id || "待生成" }`), artifact.run_id && el("small", { class: "muted" }, `来源运行 ${ artifact.run_id }`)),
        list(task.dependencies).length && el("p", { class: "small muted" }, `依赖：${ task.dependencies.map(d => typeof d === "string" ? phaseLabel(d) : textOf(d)).join("、") }`));
    })),
    el("div", { class: "row spread wrap" }, el("p", { class: "small muted" }, "重新生成的提案需要重新核对和批准。复用的已确认产物会保留原记录。"), revise));
  return el("details", { class: "panel producer-panel" }, el("summary", { class: "producer-heading" }, el("span", { class: "row wrap" }, icon("grid", 16), el("strong", {}, "整理计划与产物"), badge(`整理版本 ${ job.revision || 1 }`, "purple"))), body);
}
function reviseAnalysis(job, meetingId) {
  const tasks = list(job.producer_plan?.tasks);
  const controls = new Map();
  const errors = el("div");
  const previewHost = el("div");
  const reason = el("textarea", { rows: 2, maxLength: 2000, required: true, placeholder: "例如：只关注本周已确认的交付，不提取建议事项。" });
  let previewed = null;
  const submit = button("按预览生成新版本", () => {}, "primary", "refresh");
  submit.disabled = true;
  const resetPreview = () => {
    previewed = null;
    submit.disabled = true;
    previewHost.replaceChildren();
  };
  const form = el("form", { class: "stack" }, el("div", { class: "alert info" }, "选择需要修改的阶段并填写完整要求。系统将核对原文和配置变化，显示实际重算与复用范围。"));
  for (const task of tasks) {
    const enabled = input("", { type: "checkbox", "aria-label": `修改${ task.label || phaseLabel(task.phase) }` });
    const instruction = el("textarea", { rows: 4, maxLength: 2000, value: job.requirements?.[task.phase] || task.objective || "", disabled: true, "aria-label": `${ task.label || phaseLabel(task.phase) }整理要求` });
    enabled.onchange = () => {
      instruction.disabled = !enabled.checked;
      resetPreview();
    };
    instruction.oninput = resetPreview;
    controls.set(task.phase, { enabled, instruction });
    form.append(el("div", { class: "producer-requirement" }, el("label", { class: "row" }, enabled, el("strong", {}, task.label || phaseLabel(task.phase))), field("整理要求", instruction)));
  }
  const requirements = () => {
    const values = {};
    for (const [phase, control] of controls)
      if (control.enabled.checked) {
        if (!control.instruction.value.trim())
          throw new Error("已选择阶段的整理要求不能为空。");
        values[phase] = control.instruction.value.trim();
      }
    if (!Object.keys(values).length)
      throw new Error("请先选择至少一个要调整的阶段。");
    return values;
  };
  const preview = button("预览影响范围", e => guarded(e.currentTarget, async () => {
    resetPreview();
    const values = requirements();
    const impact = await api(`/jobs/${ job.job_id }/revision-preview`, {
      method: "POST",
      body: { base_revision: job.revision || 1, requirements: values }
    });
    const impactReasons = { source_changed: "会议原文已变化", configuration_changed: "处理配置已变化", requirement_changed: "阶段要求已变化", not_materialized: "该阶段尚无可复用产物", dependencies_unchanged: "输入与依赖未变化" };
    previewHost.replaceChildren(el("div", { class: "impact-preview stack" },
      el("h3", {}, "本次修改的影响"),
      (impact.source_changed || impact.config_changed) && el("p", { class: "small subtle" }, "会议原文或配置已变化，受影响阶段会重新整理。"),
      list(impact.phases).map(p => el("div", { class: "row wrap" }, badge(p.action === "reuse" ? "复用" : "重新整理", p.action === "reuse" ? "green" : "amber"), el("strong", { class: "small" }, p.label || phaseLabel(p.phase)), el("span", { class: "small muted" }, impactReasons[p.reason] || textOf(p.reason)))),
      !list(impact.rerun_phases).length && el("p", { class: "small muted" }, "要求没有变化，当前产物均可复用。")));
    previewed = values;
    submit.disabled = !list(impact.rerun_phases).length;
  }, errors), "soft");
  form.append(field("调整原因", reason, "原因将与新版本一起保留。"), errors, previewHost, el("div", { class: "form-footer wrap" }, preview, submit));
  form.onsubmit = e => e.preventDefault();
  submit.onclick = () => guarded(submit, async () => {
    if (!previewed || JSON.stringify(requirements()) !== JSON.stringify(previewed))
      throw new Error("整理要求已变化，请先重新预览影响范围。");
    if (!reason.value.trim())
      throw new Error("请填写调整原因。");
    const next = await api(`/jobs/${ job.job_id }/revisions`, {
      method: "POST",
      body: { base_revision: job.revision || 1, requirements: previewed, reason: reason.value.trim(), idempotency_key: uid() }
    });
    state.jobs.set(meetingId, next);
    modal.close();
    await renderRoute();
    pollJob(meetingId, next.job_id);
    toast("新版本已进入整理队列。");
  }, errors);
  openModal("调整阶段整理要求", form);
}
function renderSpecialists(host, result, cite) {
  const audits = list(result.specialist_reviews).filter(audit => audit.triggered !== false);
  if (!audits.length)
    return;
  const body = el("div", { class: "stack" });
  for (const audit of audits) {
    const review = audit.review || {};
    const comparisons = list(audit.comparisons);
    const issues = list(review.issues || audit.issues || comparisons.flatMap(c => list(c.issues)));
    const roles = list(audit.roles).length ? audit.roles : list(audit.evidence_reports).map(r => r.role);
    const roleNames = { action_boundary: "任务边界复核", temporal_condition: "时序与条件复核" };
    const reasonNames = { multiple_action_boundaries: "存在多个行动边界", empty_window_coverage: "需核对空窗口覆盖", candidate_disposition: "候选发生取舍", revision_or_condition: "存在变更或前置条件", contested_concrete_field: "字段依据存在争议", temporal_or_conditional_source: "原文含时序或条件线索" };
    const reasons = list(audit.reasons || audit.risk_reasons);
    const evidence = new Map(list(result.evidence_units).map(e => [e.unit_id, e]));
    const detail = el("div", { class: "specialist-audit" },
      el("div", { class: "row wrap" }, el("strong", {}, roles.length ? roles.map(r => roleNames[r] || textOf(r)).join("、") : audit.role || "专业复核"), audit.status && badge(audit.status, tone(audit.status))),
      reasons.length && el("p", { class: "small muted" }, reasons.map(r => reasonNames[r] || textOf(r)).join("；")),
      !issues.length && el("p", { class: "small subtle" }, review.rationale || "本轮专业复核未留下待处理问题。"),
      issues.map(issue => el("div", { class: "specialist-issue" }, el("p", {}, textOf(issue)),
        list(issue.citations || issue.evidence).filter(c => c && typeof c === "object" && c.quote).map(cite),
        list(issue.evidence_ids).map(id => evidence.has(id) ? cite(evidence.get(id)) : badge(`证据 ${ id }`)))));
    const extra = audit.adjudication || audit.ruling || { evidence_reports: audit.evidence_reports, comparisons, review };
    if (extra && Object.keys(extra).length)
      detail.append(el("details", { class: "history-toggle" }, el("summary", {}, "查看复核与裁决记录"), el("pre", { class: "structured-record" }, JSON.stringify(extra, null, 2))));
    body.append(detail);
  }
  host.append(el("details", { class: "panel specialist-panel" }, el("summary", { class: "producer-heading" }, el("strong", {}, "专业复核结果"), badge(`${ audits.length } 轮`, "purple")), el("div", { class: "producer-body" }, body)));
}
async function startAnalysis(id) {
  const job = await api(`/meetings/${ id }/analyze`, {
    method: "POST",
    body: { idempotency_key: uid() }
  });
  state.jobs.set(id, job);
  await renderRoute();
  pollJob(id, job.job_id);
}
function renderJob(host, job, id) {
  host.replaceChildren();
  if ([
      "queued",
      "running"
    ].includes(job.status))
    host.append(el("div", { class: "progress" }, el("span", { class: "spinner" }), el("div", {}, el("h3", {}, "正在整理会议"), el("p", {}, {
      queued: "已进入处理队列",
      summary: "正在整理概览与决定",
      actions: "正在核对会议行动",
      review: "正在审核证据",
      starting: "正在准备会议"
    }[job.phase] || "正在读取内容并核对依据，可切换页面继续工作。"))));
  else if ([
      "failed",
      "interrupted"
    ].includes(job.status))
    host.append(el("div", { class: "alert" }, "整理中断，已完成的内容会保留。", button("继续整理", e => guarded(e.currentTarget, async () => {
      const next = await api(`/jobs/${ job.job_id }/retry`, { method: "POST" });
      state.jobs.set(id, next);
      renderJob(host, next, id);
      pollJob(id, next.job_id);
    }), "compact")));
  if (job.delivery && !["queued", "running"].includes(job.status))
    host.append(el("div", { class: "delivery-readiness" },
      el("div", { class: "row spread wrap" }, el("strong", {}, "交付结果"), deliveryBadge(job.delivery, job.run)),
      list(job.delivery.phase_results).map(phase => el("div", { class: "row wrap small" }, el("span", { class: "subtle" }, phase.label || phaseLabel(phase.phase)), badge(phase.readiness_label || readinessLabel(phase.readiness), readinessTone(phase.readiness)))),
      ["needs_review", "incomplete", "insufficient_evidence", "failed"].includes(job.delivery.readiness) && el("p", { class: "small subtle" }, "运行已结束，交付仍需处理。请查看下方结果、复核草稿或阶段计划。")));
}
async function pollJob(meetingId, jobId, onDone) {
  const key = `${ meetingId }:${ jobId }`;
  if (state.polling?.has(key))
    return;
  if (!state.polling)
    state.polling = new Set();
  state.polling.add(key);
  let failures = 0;
  while (state.polling.has(key)) {
    try {
      const job = await api(`/jobs/${ jobId }`);
      failures = 0;
      state.jobs.set(meetingId, job);
      if (state.route[1] === meetingId) {
        const host = document.getElementById("job-progress");
        if (host)
          renderJob(host, job, meetingId);
      }
      if (![
          "queued",
          "running"
        ].includes(job.status)) {
        state.polling.delete(key);
        if (onDone)
          await onDone(job);
        else if (state.route[1] === meetingId)
          await renderRoute();
        if (job.status === "completed" && !onDone)
          toast(`会议运行已结束。${ readinessLabel(job.delivery?.readiness || "pending") }，请查看结果。`);
        break;
      }
    } catch (e) {
      failures++;
      if (failures >= 3) {
        state.polling.delete(key);
        toast("暂时无法获取进度，请刷新页面查看。", true);
        break;
      }
    }
    await new Promise(resolve => setTimeout(resolve, 1600));
  }
}
function renderProposal(host, {meeting, run, proposal, result, delivery, cite}) {
  if (!proposal && result.review_packet) {
    renderReviewPacket(host, { meeting, run, packet: result.review_packet, cite });
    return;
  }
  const actions = list(proposal?.actions || result.draft?.actions);
  if (!actions.length) {
    const noActions = (list(delivery?.phase_results).find(p => p.phase === "actions")?.readiness || delivery?.readiness) === "no_actions";
    host.append(el("div", { class: "panel" }, empty(noActions ? "已核对，无需创建行动" : run ? "暂无可确认的行动" : "整理后在这里核对行动", noActions ? "本次原文扫描与审核已完成，未形成需要创建的行动。" : run ? "会议可能尚未明确待办，或当前证据不足。可以在会议问答中进一步核对。" : "AI 提取的行动会先成为提案，由你核对负责人、期限和原文依据。", null, "task")));
    return;
  }
  const editable = !!proposal && ([
    "awaiting_approval",
    "needs_review"
  ].includes(proposal.status) || result.can_edit_proposal === true);
  const canApprove = !!proposal && (result.can_request_approval === undefined ? proposal.status === "awaiting_approval" : result.can_request_approval === true);
  const selected = new Set(proposal?.selected_item_ids || actions.map(a => a.item_id));
  const controls = new Map();
  let dirty = false;
  const errors = el("div");
  const approve = button("确认并创建所选任务", () => {
  }, "primary", "check");
  const save = button("保存修改", () => {
  }, "soft");
  const dirtyHint = el("p", { class: "status-summary" }, "核对后明确确认，任务才会创建。");
  function markDirty() {
    dirty = true;
    approve.disabled = true;
    save.disabled = false;
    dirtyHint.textContent = "有尚未保存的修改。先保存新版本，再确认创建任务。";
  }
  host.append(el("div", { class: "flow-steps" }, el("span", { class: "complete" }, "01 整理会议"), el("i"), el("span", { class: "current" }, "02 核对与修改"), el("i"), el("span", {}, "03 确认创建任务")), el("div", { class: "review-toolbar" }, el("h2", {}, "会议行动"), badge(`${ actions.length } 项`, "purple"), proposal && badge(`版本 ${ proposal.revision || 1 }`), el("span", { class: "spacer" }), el("span", { class: "small muted" }, "点击引用核对原文")));
  const issues = list(proposal?.review_issues || result.validation_errors);
  if (issues.length)
    host.append(el("div", { class: "alert" }, el("strong", {}, "这些内容需要你补充或确认"), el("ul", { style: "margin:5px 0 0;padding-left:18px" }, issues.map(i => el("li", {}, typeof i === "string" ? i : i.code === "owner_missing_requires_clarification" ? `请补充「${ actions.find(a => a.item_id === i.item_id)?.title || "所选行动" }」的负责人。` : textOf(i))))));
  const cards = el("div", { class: "stack" });
  for (const action of actions) {
    const check = input("", {
      type: "checkbox",
      checked: selected.has(action.item_id),
      disabled: !editable,
      "aria-label": `选择行动：${ action.title }`
    });
    const title = input(action.title, {
      class: "title-input",
      maxLength: 200,
      disabled: !editable,
      "aria-label": "行动标题"
    });
    const owner = input(action.owner, {
      placeholder: "请补充负责人",
      maxLength: 100,
      disabled: !editable,
      "aria-label": "负责人"
    });
    const date = input(action.due_date, {
      placeholder: "未定期限，可保留为空",
      maxLength: 100,
      disabled: !editable,
      "aria-label": "截止日期"
    });
    const condition = select([
      [
        "unknown",
        "尚未确认"
      ],
      [
        "unmet",
        "尚未满足"
      ],
      [
        "fulfilled",
        "已确认满足"
      ],
      [
        "waived_by_human",
        "人工豁免"
      ]
    ], action.condition_status || "unknown", {
      disabled: !editable,
      "aria-label": "条件状态"
    });
    const card = el("article", { class: `action-card ${ check.checked ? "" : "unselected" }` }, el("div", { class: "action-top" }, check, el("div", { class: "grow" }, title, el("div", {
      class: "row wrap",
      style: "margin-top:6px;gap:5px"
    }, badge({
      confirmed: "会议已确认",
      proposed: "会议中提出",
      conditional: "附带条件",
      conflicted: "存在冲突",
      cancelled: "已撤销",
      superseded: "已替代"
    }[action.semantic_status] || "会议行动", action.semantic_status === "conditional" ? "amber" : "green"), Object.values(action.field_support || {}).some(f => f.origin === "human_override" || f.origin === "human_added") && badge("含人工确认", "purple")))), el("div", { class: "action-fields" }, field("负责人", owner, !action.owner ? "缺少负责人，请补充后保存。" : null), field("截止日期", date, action.due_date_ambiguous ? "原文日期不明确，请核对。" : null)), action.condition && el("div", {
      class: "stack",
      style: "margin-top:13px;gap:8px"
    }, el("p", { class: "small subtle" }, `前置条件：${ action.condition }`), field("条件确认", condition)), el("div", { class: "action-evidence" }, list(action.citations).map(cite)));
    check.onchange = () => {
      check.checked ? selected.add(action.item_id) : selected.delete(action.item_id);
      card.classList.toggle("unselected", !check.checked);
      markDirty();
    };
    [
      title,
      owner,
      date,
      condition
    ].forEach(c => c.addEventListener("input", markDirty));
    controls.set(action.item_id, {
      title,
      owner,
      date,
      condition,
      original: action
    });
    cards.append(card);
  }
  host.append(cards);
  if (!proposal) {
    host.append(el("div", { class: "alert" }, "这次运行尚未形成可编辑的完整提案。以上内容仅供核对；完成整理后才能批准。"));
    return;
  }
  if (!editable) {
    host.append(el("div", { class: "alert success" }, [
      "executed",
      "completed",
      "approved"
    ].includes(proposal.status) ? "这版提案已确认。后续负责人、期限与状态更新在行动跟进中进行。" : "这版提案已关闭，无法继续修改。", button("查看任务", () => {
      state.taskFilter = meeting.meeting_id;
      navigate("tasks");
    }, "compact soft")));
  } else {
    const reason = el("textarea", {
      rows: 2,
      maxLength: 2000,
      placeholder: "填写修改理由，例如：会后已与负责人确认排期。",
      "aria-label": "修改理由"
    });
    save.disabled = true;
    approve.disabled = !canApprove || selected.size === 0;
    save.onclick = () => saveRevision();
    approve.onclick = () => approveCurrent();
    const footer = el("div", { class: "approval-bar" }, field("修改说明", reason, "人工补充会保留独立记录，不会被标记为原会议内容。"), errors, el("div", { class: "row wrap spread" }, el("div", {}, dirtyHint, !canApprove && el("p", {}, "完成待确认问题后，保存新版本再批准。")), el("div", { class: "row wrap" }, save, approve)));
    host.append(footer);
    async function saveRevision() {
      if (!dirty)
        return;
      await guarded(save, async () => {
        if (!reason.value.trim())
          throw new Error("请填写修改理由，让后续查看者了解变更来源。");
        const patches = {};
        for (const [id, c] of controls) {
          const patch = {};
          for (const [key, value] of Object.entries({
              title: c.title.value.trim(),
              owner: c.owner.value.trim() || null,
              due_date: c.date.value.trim() || null,
              condition_status: c.condition.value
            })) {
            if ((c.original[key] ?? null) !== value)
              patch[key] = value;
          }
          if (Object.keys(patch).length)
            patches[id] = patch;
        }
        await api(`/v1/runs/${ run.run_id }/proposal/revisions`, {
          method: "POST",
          body: {
            base_revision: proposal.revision,
            base_hash: proposal.proposal_hash,
            patches,
            selected_item_ids: [...selected],
            reason: reason.value.trim(),
            idempotency_key: uid()
          }
        });
        toast(`已保存新版本（原版本 ${ proposal.revision }），请再次核对后确认。`);
        await renderRoute();
      }, errors);
    }
    async function approveCurrent() {
      if (dirty || !canApprove)
        return;
      const body = el("div", { class: "stack" }, el("p", { class: "small subtle" }, `将根据你正在查看的版本 ${ proposal.revision || 1 }，为以下 ${ selected.size } 项行动创建本地任务。`), el("div", { class: "check-list" }, actions.filter(a => selected.has(a.item_id)).map(a => el("div", { class: "check-item" }, icon("check", 15), el("div", {}, el("strong", {}, a.title), el("p", { class: "small muted" }, `${ a.owner || "负责人未定" } · ${ a.due_date || "期限未定" }`))))));
      const approvalErrors = el("div");
      const confirm = button("确认创建任务", e => guarded(e.currentTarget, async () => {
        const done = await api(`/v1/runs/${ run.run_id }/approval`, {
          method: "POST",
          body: {
            proposal_hash: proposal.proposal_hash,
            revision: proposal.revision,
            decision: "approve"
          }
        });
        modal.close();
        await renderRoute();
        toast(done.status === "completed" ? "提案已处理，请在行动跟进中查看创建结果。" : "批准已记录，请查看运行结果。");
      }, approvalErrors), "primary", "check");
      body.append(approvalErrors, el("div", { class: "form-footer" }, button("返回核对", () => modal.close()), confirm));
      openModal("确认当前版本的行动", body);
    }
  }
  const changes = list(proposal.human_changes);
  if (changes.length)
    host.append(el("details", { class: "history-toggle" }, el("summary", {}, `查看人工修改记录 · ${ changes.length } 次`), changes.map(change => el("div", { class: "history-item" }, `版本 ${ change.revision } · ${ change.reason || "人工修改" }`, el("small", {}, `${ change.actor_id || "工作区成员" } · ${ when(change.created_at) }`), list(change.changes).map(c => el("p", {}, `${ c.field || "字段" }：${ c.old_value ?? c.before ?? "未设置" } → ${ c.new_value ?? c.after ?? "未设置" }`))))));
}
function reviewIssueText(issue) {
  const descriptions = {
    SCAN_INCOMPLETE: "原文扫描尚未完成，需要继续整理后才能提交复核。",
    source_scan_incomplete: "原文扫描尚未完成，需要继续整理后才能提交复核。",
    no_resolvable_candidates: "当前没有可提交的完整候选，请先完成整理并检查依据。",
    REVIEW_INCOMPLETE: "自动复核尚未完成，请结合原文逐项确认。",
    semantic_review_incomplete: "自动复核仍有争议，请对照原文逐项确认任务边界与字段。",
    owner_missing_requires_clarification: "请补充负责人的确认信息。",
    duplicate_action_requires_resolution: "候选可能重复，请明确合并或确认为独立行动。",
    condition_unresolved: "前置条件尚未确认。"
  };
  if (typeof issue === "string") {
    if (descriptions[issue])
      return descriptions[issue];
    const fieldIssue = issue.match(/^actions\[(\d+)\]\.(.*)$/);
    if (fieldIssue) {
      const detail = fieldIssue[2];
      const field = /owner/.test(detail) ? "负责人" : /due_|date/.test(detail) ? "日期" : /condition/.test(detail) ? "业务条件" : /citation|source/.test(detail) ? "原文依据" : "行动内容";
      return `第 ${ Number(fieldIssue[1]) + 1 } 项的${ field }仍需核对，请确认原文支持或明确记录人工修订。`;
    }
    if (issue.startsWith("reconciliation."))
      return "候选归并依据需要人工核对，请确认每项的保留、排除或合并结果。";
    return "该结果仍有待核对的问题，请对照原文逐项确认后再提交。";
  }
  return issue?.detail || issue?.message || descriptions[issue?.code] || issue?.code || textOf(issue);
}
function renderReviewPacket(host, { meeting, run, packet, cite }) {
  const actions = list(packet.actions);
  const editable = packet.status === "pending" && packet.can_resolve === true;
  const controls = new Map();
  const errors = el("div");
  host.append(el("div", { class: "flow-steps" }, el("span", { class: "complete" }, "01 整理会议"), el("i"), el("span", { class: "current" }, "02 人工复核草稿"), el("i"), el("span", {}, "03 核对新提案并批准")),
    el("div", { class: "review-toolbar" }, el("h2", {}, "人工复核草稿"), badge("待复核，不能执行", "amber"), badge(`${ actions.length } 个候选`)),
    el("div", { class: "alert info" }, "自动审核未形成完整提案。请对照右侧会议原文，记录每个候选的保留、排除或合并结果。保存复核后会生成新提案，再单独核对和批准。"));
  if (list(packet.issues).length)
    host.append(el("div", { class: "alert" }, el("strong", {}, "待处理的问题"), el("ul", { class: "producer-criteria" }, packet.issues.map(issue => el("li", {}, reviewIssueText(issue))))));
  if (packet.blocked_reason)
    host.append(el("div", { class: "result-warning" }, reviewIssueText(packet.blocked_reason)));
  if (list(packet.evidence).length)
    host.append(el("details", { class: "panel" }, el("summary", { class: "producer-heading" }, "查看本次复核的原文片段"), el("div", { class: "producer-body" }, packet.evidence.map(chunk => el("div", { class: "review-source" },
      el("small", { class: "muted" }, `原文第 ${ chunk.line_start || "?" }–${ chunk.line_end || "?" } 行`),
      el("p", { class: "small preserve-lines" }, chunk.text),
      cite({ chunk_id: chunk.chunk_id, quote: chunk.text, char_start: chunk.char_start, char_end: chunk.char_end }))))));
  const cards = el("div", { class: "stack" });
  for (const action of actions) {
    const disposition = select([
      ["retain", "保留为行动"],
      ["exclude", "排除该候选"],
      ...actions.filter(a => a.item_id !== action.item_id).map(a => [`merge:${ a.item_id }`, `合并到：${ a.title }`])
    ], "retain", { disabled: !editable, "aria-label": `候选处理方式：${ action.title }` });
    const title = input(action.title, { maxLength: 200, disabled: !editable, "aria-label": "复核行动标题" });
    const owner = input(action.owner, { maxLength: 100, placeholder: "负责人待确认", disabled: !editable, "aria-label": "复核负责人" });
    const date = input(action.due_date, { maxLength: 100, placeholder: "可保留为空", disabled: !editable, "aria-label": "复核截止日期" });
    const condition = el("textarea", { value: action.condition || "", rows: 2, maxLength: 1000, disabled: !editable, "aria-label": "复核前置条件" });
    const semantic = select([["confirmed", "已确认行动"], ["conditional", "附带前置条件"], ["proposed", "仅为建议"], ["cancelled", "已撤销"], ["superseded", "已被替代"], ["conflicted", "存在冲突"]], action.semantic_status || "confirmed", { disabled: !editable, "aria-label": "复核行动性质" });
    const conditionStatus = select([["unknown", "尚未确认"], ["unmet", "尚未满足"], ["fulfilled", "已确认满足"], ["waived_by_human", "人工豁免"]], action.condition_status || "unknown", { disabled: !editable, "aria-label": "复核条件状态" });
    const distinct = input("", { type: "checkbox", checked: action.duplicate_resolution === "confirmed_distinct", disabled: !editable, "aria-label": `确认独立行动：${ action.title }` });
    const fields = el("div", { class: "stack review-edit-fields" }, field("行动标题", title), el("div", { class: "action-fields" }, field("负责人", owner), field("截止日期", date)), el("div", { class: "action-fields" }, field("行动性质", semantic), field("条件状态", conditionStatus)), field("前置条件", condition, "只填写实际业务条件；负责人或日期待定不属于前置条件。"), el("label", { class: "review-confirm" }, distinct, el("span", {}, "已核对任务边界，确认为独立行动（与其他候选分开保留）")));
    const card = el("article", { class: "action-card review-card" }, el("div", { class: "row spread wrap" }, badge(`候选 ${ controls.size + 1 }`, "purple"), field("处理方式", disposition)), fields,
      action.source_action_quote && el("blockquote", { class: "review-quote" }, action.source_action_quote),
      el("div", { class: "action-evidence" }, list(action.citations).map(cite)));
    disposition.onchange = () => {
      const retained = disposition.value === "retain";
      card.classList.toggle("unselected", !retained);
      for (const control of [title, owner, date, condition, semantic, conditionStatus, distinct])
        control.disabled = !editable || !retained;
    };
    controls.set(action.item_id, { disposition, title, owner, date, condition, semantic, conditionStatus, distinct, original: action });
    cards.append(card);
  }
  host.append(cards);
  if (!editable) {
    host.append(el("div", { class: "alert" }, packet.status === "resolved" ? "这份草稿已完成人工复核。请刷新后查看对应的新提案。" : "当前复核范围尚不完整，暂不能生成提案。请先完成整理或恢复中断的运行。"));
    return;
  }
  const sourceReviewed = input("", { type: "checkbox", "aria-label": "已对照原文逐项核对候选" });
  const reason = el("textarea", { rows: 3, maxLength: 2000, placeholder: "说明字段修改、候选排除、合并或分开保留的原因。", "aria-label": "人工复核理由" });
  const submit = button("保存人工复核，生成新提案", () => {}, "primary", "check");
  submit.onclick = () => guarded(submit, async () => {
    if (!sourceReviewed.checked)
      throw new Error("请先对照会议原文核对候选，再勾选确认。");
    if (!reason.value.trim())
      throw new Error("请填写人工复核理由。");
    const selected = [...controls].filter(([, c]) => c.disposition.value === "retain").map(([id]) => id);
    const patches = {};
    const mergedInto = {};
    for (const [id, control] of controls) {
      if (control.disposition.value.startsWith("merge:")) {
        const target = control.disposition.value.slice(6);
        if (!selected.includes(target))
          throw new Error("合并目标必须保留为行动，请检查候选的处理方式。");
        mergedInto[id] = target;
      }
      if (!selected.includes(id))
        continue;
      const patch = {};
      for (const [key, value] of Object.entries({ title: control.title.value.trim(), owner: control.owner.value.trim() || null, due_date: control.date.value.trim() || null, condition: control.condition.value.trim() || null, semantic_status: control.semantic.value, condition_status: control.conditionStatus.value }))
        if ((control.original[key] ?? null) !== value)
          patch[key] = value;
      if (!control.title.value.trim())
        throw new Error("保留行动的标题不能为空。");
      if (control.distinct.checked && control.original.duplicate_resolution !== "confirmed_distinct")
        patch.duplicate_resolution = "confirmed_distinct";
      if (Object.keys(patch).length)
        patches[id] = patch;
    }
    await api(`/v1/runs/${ run.run_id }/review-packet/resolutions`, { method: "POST", body: {
      packet_hash: packet.packet_hash, selected_item_ids: selected, patches, merged_into: mergedInto,
      source_reviewed: true, reason: reason.value.trim(), idempotency_key: uid()
    } });
    await renderRoute();
    toast("人工复核已保存，请核对新提案后单独批准。");
  }, errors);
  host.append(el("div", { class: "approval-bar" }, field("人工复核理由", reason, "人工判断会保留来源记录，生成提案时仍会校验证据与执行条件。"), el("label", { class: "review-confirm" }, sourceReviewed, el("span", {}, "我已对照原文逐项核对保留、排除与合并结果。")), errors, el("div", { class: "row spread wrap" }, el("p", {}, "此操作只生成新提案。"), submit)));
}
function renderQuestions(host, meeting, cite, previousRuns = []) {
  const question = input("", {
    required: true,
    maxLength: 2000,
    placeholder: "例如：为什么推迟飞书集成？",
    "aria-label": "关于本场会议的问题"
  });
  const resultHost = el("div", { class: "stack" }), errors = el("div");
  const form = el("form", { class: "question-form" }, field("向这场会议提问", question));
  const submit = button("提问", () => {
  }, "primary", "send");
  submit.type = "submit";
  form.append(submit);
  host.append(panel("查找会议中的答案", el("div", { class: "stack" }, el("p", { class: "small muted" }, "回答会附上原文依据。缺少依据时，会明确说明。"), form, errors)), resultHost);
  const previous = list(previousRuns).find(r => r.mode === "qa" && !r.idempotency_key?.endsWith(":summary") && r.result);
  if (previous) {
    const draft = previous.result.draft || {};
    resultHost.append(el("div", { class: "question-result" }, el("h3", { style: "margin-bottom:8px" }, previous.question || "最近一次问答"), list(draft.answer).map(a => el("div", { class: "claim" }, el("p", {}, a.text), list(a.citations).map(cite))), !list(draft.answer).length && el("p", { class: "small muted" }, previous.result.response?.clarification_question || "会议中没有足够的依据回答这个问题。")));
  }
  form.onsubmit = e => {
    e.preventDefault();
    guarded(submit, async () => {
      const job = await api(`/meetings/${ meeting.meeting_id }/questions`, {
        method: "POST",
        body: {
          question: question.value.trim(),
          idempotency_key: uid()
        }
      });
      resultHost.replaceChildren(el("div", { class: "progress" }, el("span", { class: "spinner" }), "正在查找会议依据…"));
      pollJob(`question-${ meeting.meeting_id }`, job.job_id, async done => {
        if (!resultHost.isConnected)
          return;
        const result = done.run?.result || {};
        if (done.status !== "completed") {
          resultHost.replaceChildren(el("div", { class: "alert" }, "问答未完成，请稍后重试。"));
          return;
        }
        const draft = result.draft || {};
        resultHost.replaceChildren(el("div", { class: "question-result" }, list(draft.answer).length ? list(draft.answer).map(a => el("div", { class: "claim" }, el("p", {}, a.text), list(a.citations).map(cite))) : el("p", { class: "small subtle" }, result.response?.clarification_question || "当前会议中没有足够的依据回答这个问题。"), list(draft.uncertainties).map(u => el("p", {
          class: "small muted",
          style: "margin-top:9px"
        }, u))));
      });
    }, errors);
  };
}
function tasksPage(main) {
  main.append(heading("行动跟进", "从会议中确认的行动，在这里持续推进。", button("飞书任务", () => navigate("integrations"), "", "link")));
  const board = el("div", { class: "board" });
  const search = input("", {
    placeholder: "搜索任务或负责人…",
    "aria-label": "搜索任务或负责人"
  });
  const project = select([
    [
      "",
      "全部项目"
    ],
    ...state.projects.map(p => [
      p.project_id,
      p.name
    ])
  ], state.projectFilter, {
    class: "control",
    "aria-label": "筛选项目"
  });
  const meeting = select([
    [
      "",
      "全部会议"
    ],
    ...state.meetings.map(m => [
      m.meeting_id,
      m.title
    ])
  ], state.taskFilter, {
    class: "control",
    "aria-label": "筛选会议"
  });
  const cancelled = input("", {
    type: "checkbox",
    "aria-label": "显示已取消任务"
  });
  const draw = () => {
    const tasks = state.tasks.filter(t => (!project.value || t.project_id === project.value) && (!meeting.value || t.meeting_id === meeting.value) && (!search.value || `${ t.title } ${ t.owner }`.toLowerCase().includes(search.value.toLowerCase())));
    board.replaceChildren(...[
      [
        "open",
        "待开始",
        ""
      ],
      [
        "in_progress",
        "进行中",
        "progress"
      ],
      [
        "blocked",
        "已阻塞",
        "blocked"
      ],
      [
        "completed",
        cancelled.checked ? "已完成 / 已取消" : "已完成",
        "done"
      ]
    ].map(([status, label, color]) => {
      const rows = tasks.filter(t => status === "open" ? [
        "open",
        "pending",
        undefined,
        null
      ].includes(t.status) : status === "blocked" ? [
        "blocked",
        "blocked_condition"
      ].includes(t.status) : status === "completed" ? (cancelled.checked ? [
        "completed",
        "done",
        "cancelled"
      ] : [
        "completed",
        "done"
      ]).includes(t.status) : t.status === status);
      return el("section", { class: "board-column" }, el("h2", { class: "board-heading" }, el("span", { class: `status-dot ${ color }` }), label, el("span", { class: "board-count" }, rows.length)), rows.length ? rows.map(taskCard) : el("div", { class: "board-empty" }, "暂无任务"));
    }));
  };
  [
    search,
    project,
    meeting,
    cancelled
  ].forEach(n => n.addEventListener(n === search ? "input" : "change", draw));
  main.append(el("div", { class: "toolbar" }, el("div", { class: "search-wrap" }, icon("search", 15), search), project, meeting, el("span", { class: "spacer" }), el("label", {
    class: "row small muted",
    style: "gap:6px"
  }, cancelled, "显示已取消")), board);
  if (!state.tasks.length)
    main.append(el("div", { class: "hint-card" }, icon("info", 20), el("div", {}, el("h3", {}, "确认行动后，任务会出现在这里"), el("p", {}, "打开一场会议，完成行动核对并确认，即可开始跟进负责人、进度和截止日期。"))));
  draw();
}
function taskCard(t) {
  const overdue = t.due_date && /^\d{4}-\d{2}-\d{2}$/.test(t.due_date) && t.due_date < new Date().toLocaleDateString("en-CA") && ![
    "completed",
    "cancelled"
  ].includes(t.status);
  return el("button", {
    class: "task-card",
    onclick: () => taskDetail(t.task_id)
  }, el("div", { class: "task-origin" }, icon("meeting", 11), el("span", { class: "truncate" }, meetingName(t.meeting_id))), el("h3", {}, t.title), t.status === "blocked_condition" && badge("前置条件待满足", "amber"), el("footer", {}, el("span", {
    class: "row",
    style: "gap:6px"
  }, el("span", { class: "avatar" }, Array.from(t.owner || "?")[0]), el("span", { class: "truncate" }, t.owner || "负责人待定")), el("span", { class: overdue ? "overdue" : "" }, t.due_date || "未定期限")));
}
function assignProject(meeting, currentId) {
  const project = select([
      [
        "",
        "选择项目"
      ],
      ...state.projects.map(p => [
        p.project_id,
        p.name
      ])
    ], currentId || "", { required: true }), errors = el("div");
  const form = el("form", { class: "stack" }, el("p", { class: "small muted" }, "归入项目后，会议行动会进入项目的连续跟进记录。"), field("所属项目", project), errors);
  const save = button("保存", () => {
  }, "primary");
  save.type = "submit";
  form.append(el("div", { class: "form-footer" }, button("新建项目", newProject, "soft", "plus"), save));
  form.onsubmit = e => {
    e.preventDefault();
    guarded(save, async () => {
      await api(`/projects/${ project.value }/meetings/${ meeting.meeting_id }`, { method: "PUT" });
      modal.close();
      await renderRoute();
      toast("会议已归入项目。");
    }, errors);
  };
  openModal("归入项目", form);
}
async function taskDetail(id) {
  openModal("任务详情", el("div", {
    class: "loading-page",
    style: "padding:40px"
  }, el("span", { class: "spinner" }), "加载任务…"));
  try {
    const t = await api(`/tasks/${ id }`);
    const title = input(t.title, {
        required: true,
        maxLength: 200
      }), owner = input(t.owner, {
        maxLength: 100,
        required: true
      }), due = input(t.due_date, {
        maxLength: 100,
        placeholder: "YYYY-MM-DD，可留空"
      }), status = select([
        [
          "open",
          "待开始"
        ],
        [
          "in_progress",
          "进行中"
        ],
        [
          "blocked",
          "已阻塞"
        ],
        [
          "completed",
          "已完成"
        ],
        [
          "cancelled",
          "已取消"
        ],
        ...t.status === "blocked_condition" ? [[
            "blocked_condition",
            "前置条件待满足"
          ]] : []
      ], t.status || "open"), reason = el("textarea", {
        rows: 2,
        maxLength: 2000,
        placeholder: "例如：已完成初版联调，进入验收。"
      }), blocked = input(t.blocked_reason || "", {
        maxLength: 2000,
        placeholder: "说明阻塞原因"
      }), resolution = select([
        [
          "",
          "保留当前前置条件"
        ],
        [
          "fulfilled",
          "我已确认前置条件满足"
        ],
        [
          "waived_by_human",
          "人工豁免前置条件"
        ]
      ], ""), errors = el("div");
    const form = el("form", { class: "stack" }, el("div", { class: "row wrap" }, badge(taskStatus(t.status), tone(t.status)), badge(`版本 ${ t.version || 1 }`), button("来源会议", () => navigate(`meetings/${ t.meeting_id }`), "compact soft", "quote")), field("任务名称", title), el("div", { class: "field-grid" }, field("负责人", owner), field("截止日期", due)), field("任务状态", status), field("阻塞原因", blocked));
    if (t.condition || t.condition_unresolved || t.status === "blocked_condition")
      form.append(el("div", { class: "alert" }, `前置条件：${ t.condition || t.approved?.condition || "请核对会议中约定的前置条件" }`), field("前置条件处理", resolution, "恢复推进前请明确确认条件已满足，或记录人工豁免理由。"));
    form.append(field("变更说明", reason, "修改会保留历史记录，原始批准内容保持可追溯。"), errors);
    const save = button("保存任务更新", () => {
    }, "primary", "check");
    save.type = "submit";
    form.append(el("div", { class: "form-footer" }, button("交付到飞书", () => deliveryPreview(t), "", "send"), save));
    form.onsubmit = e => {
      e.preventDefault();
      guarded(save, async () => {
        if (!reason.value.trim())
          throw new Error("请填写本次变更说明。");
        const patch = {};
        const values = {
          title: title.value.trim(),
          owner: owner.value.trim() || null,
          due_date: due.value.trim() || null,
          status: status.value,
          blocked_reason: blocked.value.trim() || null
        };
        for (const [k, v] of Object.entries(values))
          if ((t[k] ?? null) !== v)
            patch[k] = v;
        if (resolution.value)
          patch.condition_resolution = resolution.value;
        if (!Object.keys(patch).length)
          throw new Error("任务内容没有变化。");
        if (patch.due_date && !/^\d{4}-\d{2}-\d{2}$/.test(patch.due_date))
          throw new Error("截止日期请使用 YYYY-MM-DD 格式，或留空。");
        if (status.value === "blocked" && !blocked.value.trim())
          throw new Error("请说明任务被阻塞的原因。");
        await api(`/tasks/${ id }`, {
          method: "PATCH",
          body: {
            base_version: t.version || 1,
            patch,
            reason: reason.value.trim(),
            idempotency_key: uid()
          }
        });
        toast("任务已更新，变更记录已保存。");
        modal.close();
        await renderRoute();
      }, errors);
    };
    if (t.project_id)
      form.append(button("关联其他任务", () => linkTask(t), "soft", "link"));
    if (t.approved)
      form.append(el("details", { class: "history-toggle" }, el("summary", {}, "查看原始批准内容"), el("div", { class: "history-item" }, t.approved.title || t.title, el("small", {}, `${ t.approved.owner || "负责人待定" } · ${ t.approved.due_date || "未定期限" }`))));
    if (list(t.history).length)
      form.append(el("div", { class: "divider" }), el("h3", {}, "变更记录"), el("div", {}, [...t.history].reverse().map(h => el("div", { class: "history-item" }, h.reason || "任务创建", el("small", {}, `${ when(h.created_at) } · ${ h.actor_id || "工作区成员" } · 版本 ${ h.version || h.to_version || "—" }`), h.patch?.status && badge(taskStatus(h.patch.status), tone(h.patch.status))))));
    openModal("任务详情", form);
  } catch (e) {
    openModal("任务暂时无法加载", el("div", { class: "form-error" }, e.message));
  }
}
function linkTask(task) {
  const targets = state.tasks.filter(t => t.project_id === task.project_id && t.task_id !== task.task_id);
  const target = select([
      [
        "",
        "选择关联任务"
      ],
      ...targets.map(t => [
        t.task_id,
        t.title
      ])
    ], "", { required: true }), relation = select([
      [
        "followup",
        "后续行动"
      ],
      [
        "duplicate",
        "重复任务"
      ]
    ]), reason = el("textarea", {
      rows: 2,
      required: true,
      maxLength: 2000,
      placeholder: "说明这两项任务的关系"
    }), errors = el("div");
  const form = el("form", { class: "stack" }, el("p", { class: "small muted" }, "关联记录用于连续会议跟进；不会自动合并、删除或关闭任一任务。"), field("关联任务", target), field("关系", relation), field("说明", reason), errors);
  const save = button("保存关联", () => {
  }, "primary");
  save.type = "submit";
  form.append(el("div", { class: "form-footer" }, save));
  form.onsubmit = e => {
    e.preventDefault();
    guarded(save, async () => {
      await api(`/projects/${ task.project_id }/task-links`, {
        method: "POST",
        body: {
          task_id: task.task_id,
          related_task_id: target.value,
          relation: relation.value,
          reason: reason.value.trim()
        }
      });
      toast("任务关系已记录。");
      await taskDetail(task.task_id);
    }, errors);
  };
  openModal("关联任务", form);
}
async function integrationsPage(main) {
  const status = await api("/integrations/feishu/status");
  main.append(heading("飞书任务", "将确认过的行动，交付到团队日常使用的任务空间。"));
  const left = el("div", { class: "stack" });
  left.append(el("section", { class: "panel padded stack" }, el("div", { class: "integration-header" }, el("span", { class: "integration-icon" }, icon("send", 27)), el("div", { class: "grow" }, el("h2", {}, "飞书任务"), el("p", {
    class: "small muted",
    style: "margin-top:4px"
  }, "预览任务内容，确认后交付")), badge(status.configured ? "已配置" : "等待配置", status.configured ? "green" : "amber")), el("div", { class: `alert ${ status.configured ? "success" : "" }` }, status.configured ? "服务端已配置飞书连接。交付前会核对负责人映射、日期和最新任务内容。" : "请由管理员在服务器配置飞书应用后，刷新此页。密钥保存在服务端。"), !status.configured && el("div", {}, el("p", {
    class: "field-label",
    style: "margin-bottom:8px"
  }, "需要完成的配置"), el("pre", { class: "inline-code" }, list(status.missing).length ? status.missing.join("\n") : "FEISHU_APP_ID\nFEISHU_APP_SECRET\nFEISHU_TASKLIST_GUID")), el("p", { class: "small muted" }, "在飞书开放平台为应用授予任务写入权限，并确保应用可访问目标任务清单。项目成员的飞书 Open ID 用于分配负责人。"), button("刷新连接状态", renderRoute, "", "refresh")));
  const tasks = state.tasks.filter(t => !["cancelled"].includes(t.status));
  left.append(panel("选择要交付的任务", tasks.length ? el("div", {}, tasks.map(t => el("div", { class: "delivery-row" }, el("div", { class: "grow" }, el("p", {}, t.title), el("small", { class: "muted" }, `${ t.owner || "负责人待定" } · ${ t.due_date || "期限未定" }`)), badge(taskStatus(t.status), tone(t.status)), button("查看交付", () => deliveryPreview(t), "compact soft", "send")))) : el("p", { class: "small muted" }, "确认会议行动后，可在这里选择要交付的任务。")));
  const right = el("div", { class: "stack" }, panel("交付流程", el("div", {}, [
    [
      "预览",
      "核对任务名称、负责人、期限与目标清单。"
    ],
    [
      "明确确认",
      "仅发送你确认的当前任务版本。"
    ],
    [
      "查看结果",
      "成功后打开飞书任务；失败后按状态处理。"
    ]
  ].map(([title, detail]) => el("div", { class: "connection-check" }, icon("check", 15), el("div", {}, el("h3", { style: "font-size:12px" }, title), el("p", {
    class: "small muted",
    style: "margin-top:4px"
  }, detail)))))), el("div", {
    class: "hint-card",
    style: "margin-top:0"
  }, icon("info", 18), el("div", {}, el("h3", {}, "当前为单次创建交付"), el("p", {}, "本地与飞书后续修改暂不双向同步。已成功交付的任务可直接打开，重复点击不会创建第二份。"))));
  main.append(el("div", { class: "integration-layout" }, left, right));
}
async function deliveryPreview(task) {
  openModal("飞书交付", el("div", {
    class: "loading-page",
    style: "padding:40px"
  }, el("span", { class: "spinner" }), "正在核对交付内容…"));
  const errors = el("div");
  try {
    const [receipt, config] = await Promise.all([
      api(`/tasks/${ task.task_id }/delivery`),
      api("/integrations/feishu/status")
    ]);
    if (receipt && (receipt.status || receipt.delivery?.status)) {
      const saved = receipt.delivery || receipt;
      if ([
          "succeeded",
          "delivered",
          "completed"
        ].includes(saved.status) || saved.remote_task_guid) {
        renderDeliveryReceipt(task, saved);
        return;
      }
      if (saved.needs_reconciliation || [
          "unknown",
          "outcome_unknown",
          "sending"
        ].includes(saved.status)) {
        renderDeliveryReceipt(task, saved);
        return;
      }
    }
    if (!config.configured) {
      openModal("飞书尚未配置", el("div", { class: "stack" }, el("div", { class: "alert" }, "需要先完成服务端飞书应用配置，才能预览并交付任务。"), button("查看连接设置", () => navigate("integrations"), "primary", "settings")));
      return;
    }
    const preview = await api(`/tasks/${ task.task_id }/delivery/preview`, { method: "POST" });
    const payload = preview.payload || {};
    const listIds = list(payload.tasklists).map(t => t.tasklist_guid || t.guid || t.name).filter(Boolean);
    const body = el("div", { class: "stack" }, el("div", { class: "alert info" }, "请确认以下内容。发送会在飞书中创建任务，并记录交付结果。"), el("div", { class: "panel padded stack" }, field("任务名称", input(payload.summary || task.title, { readOnly: true })), el("div", { class: "field-grid" }, field("负责人", input(preview.owner || task.owner || "未分配", { readOnly: true })), field("截止日期", input(preview.due_date || "未设置", { readOnly: true }))), field("目标清单", input(preview.destination?.name || listIds.join("、") || "应用默认任务清单", { readOnly: true })), payload.description && el("details", { class: "history-toggle" }, el("summary", {}, "查看任务说明与会议来源"), el("p", {
      class: "small subtle",
      style: "white-space:pre-wrap;margin-top:8px"
    }, payload.description))), badge(`任务版本 ${ preview.task_version }`, "purple"), el("p", { class: "small muted" }, "当前仅创建任务。后续在本地和飞书的更新需分别维护。"), preview.supersedes_delivery_id && el("div", { class: "alert" }, "上次交付已明确失败。本次确认将使用修正后的内容重新交付，旧回执会保留。"), errors);
    const send = button("确认交付到飞书", e => guarded(e.currentTarget, async () => {
      const result = await api(`/tasks/${ task.task_id }/delivery`, {
        method: "POST",
        body: {
          expected_version: preview.task_version,
          expected_payload_hash: preview.payload_hash
        }
      });
      renderDeliveryReceipt(task, result.delivery || result);
    }, errors), "primary", "send");
    body.append(el("div", { class: "form-footer" }, button("取消", () => modal.close()), send));
    openModal("预览飞书任务", body);
  } catch (e) {
    openModal("暂时无法交付", el("div", { class: "stack" }, el("div", { class: "form-error" }, e.data?.message || e.data?.error_message || e.message), el("p", { class: "small muted" }, "请检查负责人是否已映射飞书成员、日期是否明确，以及应用是否有目标清单的访问权限。"), button("查看飞书配置", () => navigate("integrations"), "soft", "settings")));
  }
}
function renderDeliveryReceipt(task, receipt) {
  const success = [
    "succeeded",
    "delivered",
    "completed"
  ].includes(receipt.status) || !!receipt.remote_task_guid;
  const unknown = receipt.needs_reconciliation || [
    "unknown",
    "outcome_unknown",
    "sending"
  ].includes(receipt.status);
  const body = el("div", { class: "stack" }, el("div", { class: `alert ${ success ? "success" : "" }` }, success ? "任务已成功交付到飞书。" : unknown ? "这次请求的远端结果尚不明确。请先在飞书中查找对应任务，避免重复创建。" : receipt.error_message || "交付未完成，请检查配置或任务内容。"), receipt.remote_url && safeLink(receipt.remote_url, "打开飞书任务"), el("p", { class: "small muted" }, "本地任务与飞书任务后续修改暂不自动同步。"));
  const errors = el("div");
  if (unknown) {
    const guid = input("", {
      placeholder: "在飞书中找到的任务 GUID",
      "aria-label": "飞书任务 GUID"
    });
    body.append(field("关联已经创建的飞书任务", guid, "确认是同一任务后，填写任务 GUID 完成关联。"), button("核对并关联", e => guarded(e.currentTarget, async () => {
      if (!guid.value.trim())
        throw new Error("请输入已核对的飞书任务 GUID。");
      const result = await api(`/tasks/${ task.task_id }/delivery/reconcile`, {
        method: "POST",
        body: { task_guid: guid.value.trim() }
      });
      renderDeliveryReceipt(task, result.delivery || result);
    }, errors), "primary", "link"));
  } else if (!success && receipt.can_retry)
    body.append(button("重新预览并重试", () => deliveryPreview(task), "primary", "refresh"));
  body.append(errors, el("div", { class: "form-footer" }, button("关闭", () => modal.close())));
  openModal(success ? "交付成功" : unknown ? "需要核对交付结果" : "交付未完成", body);
}
async function sharedPage(token) {
  app.replaceChildren(el("main", {
    class: "content",
    style: "max-width:1000px"
  }, el("div", { class: "loading-page" }, el("span", { class: "spinner" }), "加载共享项目…")));
  try {
    const data = await api(`/v1/shared/${ encodeURIComponent(token) }`);
    const project = data.project;
    const tasks = list(data.tasks);
    const main = el("main", {
      class: "content",
      style: "max-width:1000px"
    }, el("div", {
      class: "row spread",
      style: "margin-bottom:35px"
    }, el("span", { class: "eyebrow" }, "DECISIONOPS · 项目共享"), badge("只读视图", "purple")), heading(project.name, project.description || "项目进展与已确认行动"), el("div", { class: "stats" }, stat("项目会议", list(data.meetings).length, "连续会议的共同记录", "meeting"), stat("待跟进", tasks.filter(t => ![
      "completed",
      "cancelled"
    ].includes(t.status)).length, "已确认的项目行动", "task"), stat("已完成", tasks.filter(t => t.status === "completed").length, "持续积累的工作进展", "check")));
    const agenda = list(data.agenda?.suggested_topics || data.agenda?.suggested_agenda || data.agenda?.agenda);
    if (agenda.length)
      main.append(panel("下次会议议题", el("div", {}, agenda.map((t, i) => el("div", { class: "agenda-item" }, el("span", { class: "agenda-number" }, i + 1), textOf(t))))));
    main.append(el("div", { style: "height:22px" }), panel("项目行动", tasks.length ? el("div", {}, tasks.map(t => el("div", { class: "delivery-row" }, el("div", { class: "grow" }, el("p", {}, t.title), el("small", { class: "muted" }, `${ t.owner || "负责人待定" } · ${ t.due_date || "期限未定" }`)), badge(taskStatus(t.status), tone(t.status))))) : el("p", { class: "small muted" }, "尚无已确认行动。")));
    if (list(data.decisions).length)
      main.append(el("div", { style: "height:22px" }), panel("项目决定", el("div", {}, data.decisions.map(d => el("div", { class: "claim" }, el("strong", {}, d.title), el("p", { class: "small subtle" }, d.detail))))));
    main.append(el("div", { class: "footer-note" }, icon("link", 12), "只读共享包括项目进展与已确认任务的引用片段，不包含转写全文、待审批草稿、成员映射或连接密钥。"));
    app.replaceChildren(main);
  } catch (e) {
    app.replaceChildren(el("main", { class: "content" }, empty("共享链接暂不可用", "链接可能已过期或被撤销，请联系项目负责人获取新链接。", null, "info")));
  }
}
window.addEventListener("hashchange", renderRoute);
const shareMatch = location.pathname.match(/\/share\/([^/]+)\/?$/);
if (shareMatch)
  sharedPage(shareMatch[1]);
else
  renderRoute();
