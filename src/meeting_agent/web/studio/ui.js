import { icon } from "./icons.js";
export { icon };

export const $ = (selector, root = document) => root.querySelector(selector);
export const dialog = $("#dialog");
export const app = $("#app");
export const S = {
  meetings: [],
  projects: [],
  tasks: [],
  gateway: { models: [] },
  doc: null,
  page: "",
  id: "",
  key: "",
  model: "",
  tab: "minutes",
  mode: "local",
  rail: "ask",
  focus: null,
  messages: [],
  assistant: innerWidth >= 1090,
  collapsed: false,
  mobile: false,
  loading: 0,
  activeJob: null,
  questions: new Map(),
  notes: new Map(),
  drafts: new Map(),
  localChecks: new Map(),
};
try {
  S.key = sessionStorage.getItem("meeting-agent-api-key") || "";
} catch {}
export function key(value) {
  S.key = value;
  try {
    sessionStorage.setItem("meeting-agent-api-key", value);
  } catch {}
}
export const uid = () => crypto.randomUUID();
export const active = (t) => !["completed", "cancelled"].includes(t.status);
export const today = () => {
  const t = new Date();
  return new Date(t - t.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
};
export const overdue = (t) =>
  active(t) && /^\d{4}-\d{2}-\d{2}$/.test(t.due_date) && t.due_date < today();
export const statuses = {
  open: "待开始",
  in_progress: "进行中",
  blocked: "已阻塞",
  completed: "已完成",
  cancelled: "已取消",
};
export const projectName = (id) =>
  S.projects.find((p) => p.project_id === id)?.name;
export const meetingName = (id) =>
  S.meetings.find((m) => m.meeting_id === id)?.title;
export const version = (doc = S.doc) => ({
  source_revision: doc.source_revision,
  base_revision: doc.revision,
});
export const path = (suffix = "", doc = S.doc) =>
  "/meetings/" + encodeURIComponent(doc.meeting_id) + suffix;
export const current = () =>
  S.mode === "ai" && S.doc.ai_minutes ? S.doc.ai_minutes : S.doc.minutes;
export const isSample = () => S.doc?.meeting_id === "sample";
export const time = (s) => {
  s = Math.floor(s);
  return [
    s >= 3600 ? Math.floor(s / 3600) : null,
    Math.floor(s / 60) % 60,
    s % 60,
  ]
    .filter((n) => n !== null)
    .map((n) => String(n).padStart(2, "0"))
    .join(":");
};
export const pageRange = (t) =>
  t.page === t.last_page ? String(t.page) : t.page + "–" + t.last_page;
export const wordPlace = (loc) =>
  loc.paragraph
    ? "Word 第 " + loc.paragraph + " 段"
    : "表 " +
      loc.table +
      " · 第 " +
      loc.row +
      " 行" +
      (loc.cell ? " · 第 " + loc.cell + " 格" : "");
export const stamp = (t) =>
  t.source_line
    ? "第 " + t.source_line + " 行"
    : t.word
      ? (t.start != null ? time(t.start) + " · " : "") + wordPlace(t.word)
      : t.page
        ? "第 " + pageRange(t) + " 页"
        : t.start != null
          ? time(t.start)
          : t.clock || "第 " + t.id.slice(1) + " 段";
export const date = (s) =>
  s
    ? s
        .split("-")
        .map(Number)
        .map((n, i) => n + "年月日"[i])
        .join("")
    : "日期未提供";
export const day = (s) =>
  s
    ? new Date(s).toLocaleString("zh-CN", {
        month: "short",
        day: "numeric",
        hour: "2-digit",
        minute: "2-digit",
      })
    : "";
export const colors = ["violet", "sea", "gold", "blue", "rose", "sage"];
export const hue = (name, names = Object.keys(S.doc?.speakers || {})) =>
  colors[Math.max(0, names.indexOf(name)) % colors.length];
export function avatar(name, cls = "", color = hue(name)) {
  return h(
    "span",
    { class: "avatar " + color + " " + cls, title: name || "未标注" },
    Array.from(name || "·")[0].toUpperCase(),
  );
}
export function h(tag, props, ...children) {
  const node = document.createElement(tag);
  if (typeof props === "string") props = { class: props };
  if (props?.class === "preview" || props?.class === "source-block")
    node.tabIndex = 0;
  for (const [k, v] of Object.entries(props || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k.startsWith("on") && typeof v === "function")
      node.addEventListener(k.slice(2), v);
    else if (
      [
        "value",
        "checked",
        "selected",
        "disabled",
        "hidden",
        "readOnly",
        "autofocus",
        "required",
        "multiple",
      ].includes(k)
    )
      node[k] = v;
    else node.setAttribute(k, v);
  }
  for (const child of children.flat(Infinity)) {
    if (child != null && child !== false && child !== true)
      node.append(
        child instanceof Node ? child : document.createTextNode(String(child)),
      );
  }
  return node;
}
export const div = (c, ...kids) => h("div", c, ...kids);
export const span = (c, ...kids) => h("span", c, ...kids);
export const row = (...kids) => div("row", ...kids);
export const group = (...kids) => div("stack", ...kids);
export const sub = (text) => h("p", "muted", text);
export const label = (name, ctrl, help) =>
  h(
    "label",
    "field",
    span("label", name),
    ctrl,
    help && h("small", "muted", help),
  );
export const badge = (text, tone = "") => span("badge " + tone, text);
export const input = (value = "", attrs = {}) =>
  h("input", { type: "text", value, ...attrs });
export function select(items, value, attrs = {}) {
  const node = h(
    "select",
    attrs,
    items.map(([id, name]) => h("option", { value: id }, name)),
  );
  node.value = value ?? "";
  return node;
}
export function btn(text, fn, cls = "btn", symbol, props = {}) {
  const b = h(
    "button",
    { type: "button", class: cls, ...props },
    symbol && icon(symbol, cls.includes("sm") ? 15 : 17),
    text,
  );
  b.onclick = async (event) => {
    if (b.disabled || b.hasAttribute("aria-busy")) return;
    try {
      const result = fn?.(b, event);
      if (result?.then) {
        b.setAttribute("aria-busy", "true");
        await result;
      }
    } catch (err) {
      showError(err);
    } finally {
      b.removeAttribute("aria-busy");
    }
  };
  return b;
}
export const ib = (name, title, fn, cls = "", size = 18) =>
  btn(icon(name, size), fn, "icon-btn " + cls, null, {
    title,
    "aria-label": title,
  });
export const primary = (text, fn, sym) => btn(text, fn, "btn primary", sym);
export const link = (text, href, cls = "plain link") =>
  h("a", { class: cls, href }, text);
export const empty = (title, copy, action, sym = "inbox") =>
  div(
    "empty",
    span("empty-mark", icon(sym, 25)),
    h("strong", {}, title),
    sub(copy),
    action,
  );
export const spinner = (msg = "加载中…") =>
  div("loading", span("spinner"), msg);
export const titleRow = (name, extra, sym) =>
  div("title-row", h("h3", "section-title", sym && icon(sym, 18), name), extra);
export const buttons = (...kids) => div("form-actions", ...kids);
export const spacer = () => div("spacer");
export const hint = (text, sym = "shield") =>
  div("hint", icon(sym, 16), span("", text));
export function fieldError(msg) {
  const node = $(".form-error", dialog);
  if (dialog.open && node) {
    node.hidden = false;
    node.textContent = msg;
    node.scrollIntoView({ block: "nearest" });
  } else toast(msg, true);
}
export function showError(err) {
  fieldError(err.message || "操作失败，请稍后重试。");
}
export function modal(title, ...children) {
  const body = div("dialog-body", children);
  if (dialog.open) dialog.close();
  dialog.className = "";
  dialog.replaceChildren(
    div(
      "dialog-head",
      h("h2", { id: "dialog-title" }, title),
      ib("close", "关闭", closeModal),
    ),
    body,
    h("div", { class: "form-error", role: "alert", hidden: true }),
  );
  dialog.showModal();
  const first = $("[autofocus]", body);
  if (first) first.focus();
  return body;
}
export const closeModal = () => dialog.close();
dialog.addEventListener("input", () => {
  const error = $(".form-error", dialog);
  if (error) error.hidden = true;
});
dialog.addEventListener("click", (event) => {
  if (event.target.classList.contains("form-error")) event.target.hidden = true;
});
let timer;
export function toast(text, error = false) {
  const n = $("#toast");
  n.replaceChildren(icon(error ? "alert" : "done", 18), text);
  n.hidden = false;
  clearTimeout(timer);
  timer = setTimeout(() => (n.hidden = true), 3600);
}
export async function copy(text) {
  try {
    await navigator.clipboard.writeText(text);
    toast("已复制到剪贴板");
  } catch {
    const box = h("textarea", { value: text, readOnly: true, rows: 6 });
    modal("选择文字并复制", box);
    box.select();
  }
}
export function saveFile(name, content, type = "text/plain") {
  const a = h("a", {
    download: name.replace(/[\\/:*?"<>|\x00-\x1f]/g, "_").slice(0, 240),
  });
  a.href = URL.createObjectURL(
    new Blob([content], { type: type + ";charset=utf-8" }),
  );
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 3000);
}
export function navigate(path) {
  closeModal();
  S.mobile = false;
  const hash = "#/" + path;
  if (location.hash === hash) reload();
  else location.hash = hash;
}
export const reload = () =>
  window.dispatchEvent(new CustomEvent("studio-load"));
export function paint(keep = true) {
  const pos = $("#main")?.scrollTop || 0;
  S.render();
  if (keep && $("#main")) $("#main").scrollTop = pos;
}
export function gotoTab(tab, ref = null) {
  S.tab = tab;
  S.focus = ref;
  if (ref && tab === "transcript") {
    S.speaker = "";
    S.bookmarks = false;
    S.transcriptFilter = "";
  }
  if (innerWidth < 1090) S.assistant = false;
  paint(false);
  if (ref) scrollToTurn(ref);
}
export function scrollToTurn(id) {
  requestAnimationFrame(() =>
    document
      .getElementById("turn-" + id)
      ?.scrollIntoView({ behavior: "smooth", block: "center" }),
  );
}
export const errors = {
  different_meeting:
    "问题指定的会议日期与当前记录不一致。请核对日期，或先用本地问答查找场次。",
  stale_chapter: "分段已变化，请重新打开会议后选择章节。",
  stale_preview: "预览内容已改变，请重新预览后再确认。",
  stale_followup: "原任务或发言已经变化，请刷新后再次核对。",
  term_length: "合并后的单段内容超过 2,000 字。请减少选择或缩短替换词。",
  term_group_changed: "所选发言已另行修改或还原，不能直接撤销。请重新核对。",
  speaker_group_changed: "所选发言已有标注或已另行修改，请刷新逐条核对。",
  stale_document: "会议已被修订。刷新页面后，请重新核对发言。",
  stale_task_version: "任务已被修改，请刷新后再试。",
  source_revision_conflict: "底稿已变化，请用新的版本重新导入。",
  separate_review_required:
    "同名分工有变化，请重新预览并分别核对登记编号与负责人。",
  possible_duplicate: "有同名任务可能重复。请先在行动跟进中检查。",
  task_already_created: "这段发言已有任务。请在行动跟进中修改原任务。",
  duplicate_selection: "同一段发言被重复选择。请区分具体任务。",
  invalid_anchor: "这段原话过短或无法唯一定位，请选取至少四个字的发言。",
  condition_unresolved: "请先确认任务的前提条件。",
  too_many_turns: "该文件超过 10,000 段发言，请按会议拆分。",
  empty_cue: "字幕条目是空的，请补充文字。",
  segment_text_mismatch: "全文与分段内容不一致，未导入。请先核对原始转写。",
  invalid_turns: "JSON 应包含转写正文或非空的 turns 数组。",
  invalid_cue: "字幕块格式有误。请检查时间行与空行。",
  invalid_timing: "字幕开始或结束时间不合法，请核对时序。",
  invalid_html:
    "只支持带有会议正文标记的 Scribe HTML。其他网页请复制逐字稿或导出文字版。",
  invalid_json: "请检查 JSON 中的发言、日期、说话人和时间。",
  invalid_turn: "JSON 中有空发言或错误字段。",
  collection_cuts: "请检查分隔行号，最多 120 段。",
  collection_empty: "分隔处出现空白会议，请调整起始行。",
  collection_size: "整份汇编最多 4 万行、800 KB、50 万字。",
  collection_choices: "选中范围有变化，请重新预览。",
  speech_disabled: "本机服务尚未启用录音转写。",
  speech_type: "请使用本机转写入口处理录音。",
  speech_mode: "当前服务不支持所选语言，请刷新工作台。",
  speech_busy: "上一段声音仍在本机处理，请稍后点击继续。",
  speech_timeout: "本段转写超时，已停止。可以继续或改用较小模型。",
  speech_budget: "本机内存不足或识别进程停止，请关闭其他应用或使用较小模型。",
  speech_invalid: "本机转写未完成，请核对文件和模型版本。",
  speech_pcm: "音频格式异常，请导出单声道 16 kHz PCM16 WAV 后再试。",
  speech_unavailable: "请检查本机语音模型与 speech 可选依赖。",
  invalid_speech_draft: "转写草稿含空句、重叠或无效时间，请核对 JSON。",
  word_type: "请选择 .docx 文件。",
  word_invalid:
    "无法读取此 Word 文件。请检查文件是否完整，或另存为无密码的 DOCX。",
  word_macro: "不读取含宏文档。请另存为无宏 DOCX 或纯文本。",
  word_layout:
    "文档有复杂或嵌套表格，不能可靠定位。请先简化表格，或另存为纯文本。",
  word_budget: "文档结构过于复杂。请拆分 Word 文档后再试。",
  word_size: "请将每份 Word 文档控制在 8 MB 内。",
  word_timeout: "Word 读取超时，已停止。请拆分文档后重试。",
  word_no_text: "没有提取到 Word 正文。图片或扫描件请先转为文字。",
  word_busy: "其他 Word 文档正在读取，请稍后再试。",
  invalid_word_text: "正文顺序或表格信息不完整，请重新选择 DOCX 文件。",
  word_headings:
    "未找到至少两处按时间排列且有正文的姓名和时间。请核对原件，或取消按时间识别。",
  pdf_type: "请选择 PDF 文件。",
  pdf_locked: "文件有密码或加密保护。请使用你有权读取的无密码文字版。",
  pdf_invalid: "无法读取该 PDF。请检查文件是否完整，或改用纯文本。",
  pdf_budget: "PDF 解析超出资源限制。请拆分或导出文字版。",
  pdf_timeout: "PDF 读取时间过长，已停止。请拆分后再试。",
  pdf_pages: "PDF 超过 120 页，请先选取会议相关页面另存。",
  pdf_no_text: "没有提取到正文。扫描件可先用本地文字识别，再导入文本。",
  pdf_empty_page: "该页缺少正文。点“核对文字”补录或明确允许跳过空页。",
  invalid_pdf_text: "请检查分页文字内容或重新选取原文件。",
  pdf_busy: "其他 PDF 正在解析，请稍后重试。",
  invalid_speaker_md:
    "没有识别到至少两个独立的三级发言标题与正文。请核对“### 姓名：”的写法，或改用普通文本。",
  invalid_text: "文件为空或含有无法读取的内容。",
  source_too_long: "每场最多 50 万字符、1 万段发言，文件合计上限 850 KB。",
  invalid_meeting: "请检查标题、日期、时区或转写范围。",
  metadata_conflict: "分段日期或时区不一致，请手动指定。",
  no_speech: "只有发言人和时间，没有可整理的发言。",
  no_subtitles: "没有读到有效字幕。",
  multiple_voices_in_cue: "请将同一条字幕中的多位发言人拆成独立条目。",
  import_conflict: "同一来源版本已导入过不同的内容，请核对后再处理。",
  gateway_unavailable: "当前未连接模型。仍可使用本地整理、问答与核对。",
  rewrite_unavailable: "未启用本机压缩。原话仍可查看。",
  rewrite_busy: "本机模型正在使用中，请稍后再试。",
  rewrite_failed: "本机压缩未完成。未向外部模型发送内容。",
  rewrite_long: "这段发言超出本机压缩上限，已保留原话。",
  rewrite_input: "这段内容无法单独压缩，已保留原话。",
  gateway_auth: "模型凭据无效或已过期，请检查服务器配置。",
  gateway_busy: "模型当前繁忙，请稍后再试。",
  gateway_timeout: "模型请求超时，未自动重发。",
  gateway_quota: "当前模型额度不足。",
  gateway_rejected: "网关没有接受这次请求，请尝试其他已配置模型。",
  gateway_error: "无法连接模型网关。",
  unverified_number: "回答中的数字与所引发言不符，已拦截。请先查看本地原文。",
  excerpt_scope:
    "仅适用于简短的多轮讨论。请试问“结合这几轮发言，各方分别做了什么？”，或切回本地问答。",
  unverified_relation:
    "引文中的数值与事项或变化方向对不上，已拦截。请查看原话。",
  unverified_quantity: "未能在引文中核对相同数值和单位，已拦截。请查看原话。",
  unverified_date: "回答中的日期或时间无法在所引发言中核对，已拦截。",
  invalid_citation: "模型给出的引用无法核对，结果未采用。",
  invalid_response: "模型没有按约定返回可核对的内容。",
  review_extra_sources:
    "单条引用超过 5 段，未采用回答。可回看原话或缩小提问范围。",
  incomplete_response: "模型返回的内容不完整。",
  incomplete_review: "模型漏掉了待核对的行，请减少行数后重试。",
  document_too_long: "超出当前模型处理范围，请使用本地工具或缩短转写。",
  no_relevant_evidence: "未找到与提问相关的发言，未发起请求。",
  reconcile_too_long: "需要交叉核对的原文过多，本次保留本地摘录。",
  interrupted: "服务重启中断了上次请求，没有自动重发。",
  queue_full: "当前整理任务较多，请稍后再试。",
  invalid_draft: "每行一条陈述，最多 60 行，每行不超过 800 字。",
  incomplete_timing: "所选内容缺少完整起止时间，请改用 TXT 或 JSON。",
  review_turn_too_long: "这段发言超过 1,000 字，请选择短一些的原话。",
  no_calendar_dates: "没有带明确日期的未完成任务。",
  meeting_project_conflict: "这场会议已关联其他项目。",
};
export async function api(
  url,
  body = null,
  method = body == null ? "GET" : "POST",
  signal,
) {
  const headers = S.key ? { "X-API-Key": S.key } : {};
  const endpoint = url.startsWith("/v1/") ? url : "/v1/studio" + url;
  const pdf = url === "/imports/pdf" && body instanceof Blob;
  const word = url === "/imports/word" && body instanceof Blob;
  const audio = url.startsWith("/imports/audio?") && body instanceof Blob;
  if (body != null)
    headers["Content-Type"] = audio
      ? "application/vnd.meetingstudio.pcm16"
      : pdf
        ? "application/pdf"
        : word
          ? "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
          : "application/json";
  let r;
  try {
    r = await fetch(endpoint, {
      headers,
      method,
      body:
        audio || pdf || word
          ? body
          : body != null
            ? JSON.stringify(body)
            : undefined,
      signal,
    });
  } catch (err) {
    if (err.name === "AbortError") throw err;
    throw Error("无法连接本地服务，请检查是否正在运行。");
  }
  const data = await r.json().catch(() => ({}));
  if (!r.ok) {
    const messages = {
      401: "请输入有效的工作区密钥。",
      403: "当前操作未获授权。",
      404: "没有找到这条记录，可能已不在当前工作区。",
      409: "内容有变动，请刷新后重试。",
      413: "请求过大，请缩短文件或拆分导入。",
      422: "请检查必填项和内容格式。",
    };
    const err = new Error(
      (data.part
        ? "文件 " +
          data.part +
          (data.cue
            ? " · 第 " +
              data.cue +
              (data.code === "pdf_empty_page" ? " 页" : " 条")
            : "") +
          "　"
        : "") +
        (errors[data.code] || messages[r.status] || "服务异常，请稍后重试。"),
    );
    err.status = r.status;
    err.code = data.code;
    throw err;
  }
  return data;
}
export const product = (url, ...args) => api("/v1/product" + url, ...args);
export function choice(text, yes = false, handler) {
  const node = input("", { type: "checkbox", checked: yes, onchange: handler });
  return { node, view: h("label", "choice", node, text) };
}
export function setBusy(node, busy) {
  node.disabled = busy;
  if (busy) node.setAttribute("aria-busy", "true");
  else node.removeAttribute("aria-busy");
}

export function paginate(items, name, size = 20) {
  S.pages ||= {};
  const key = S.mode + "-" + name;
  const pages = Math.ceil(items.length / size);
  const i = Math.min(S.pages[key] || 0, Math.max(0, pages - 1));
  const offset = i * size;
  function selectPage(index) {
    S.pages[key] = index;
    paint();
    document.getElementById(key)?.scrollIntoView({ block: "start" });
  }
  const nav =
    pages < 2
      ? null
      : div(
          "pagination",
          btn("上一页", () => selectPage(i - 1), "btn sm", null, {
            disabled: i === 0,
          }),
          span("muted", i + 1 + " / " + pages),
          btn("下一页", () => selectPage(i + 1), "btn sm", null, {
            disabled: i + 1 === pages,
          }),
        );
  return { items: items.slice(offset, offset + size), offset, key, nav };
}
