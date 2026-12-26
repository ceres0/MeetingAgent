import {
  S,
  $,
  h,
  div,
  span,
  icon,
  sub,
  ib,
  btn,
  group,
  row,
  primary,
  closeModal,
  modal,
  buttons,
  badge,
  hint,
  showError,
  errors,
  api,
  path,
  version,
  uid,
  toast,
  stamp,
  avatar,
  paint,
  gotoTab,
  select,
  day,
  copy,
  empty,
  spacer,
} from "./ui.js";
import { settings } from "./intake.js";

const operation = { minutes: "模型精读", ask: "会议问答", verify: "纪要核对" };
const inFlight = new Set();
let latestPreview = 0;
function changeModel(value) {
  S.model = value;
}
export function modelPicker() {
  const models = S.gateway.models;
  return select(
    models.map((m) => [m, m]),
    models.includes(S.model) ? S.model : models[0],
    { "aria-label": "选择模型", onchange: (e) => changeModel(e.target.value) },
  );
}
export async function cloud(tool, extra = {}) {
  if (!S.gateway.available) return settings();
  const doc = S.doc;
  const requestNo = ++latestPreview;
  const revision = doc.revision;
  const packet = {
    ...version(),
    tool,
    ...extra,
    model: S.model || S.gateway.models[0],
  };
  const base = path("/assist");
  const plan = await api(base + "/preview", packet);
  if (
    doc !== S.doc ||
    S.page !== "meetings" ||
    requestNo !== latestPreview ||
    doc.revision !== revision
  )
    return;
  const request_key = uid();
  const confirm = async () => {
    if (
      requestNo !== latestPreview ||
      S.doc !== doc ||
      doc.revision !== revision
    )
      throw Error("预览已变化，请重新发起。");
    const job = await api(base, {
      ...packet,
      preview_hash: plan.preview_hash,
      allow_cloud: true,
      request_key,
    });
    closeModal();
    if (S.doc !== doc) return;
    if (tool === "ask" && S.unsent?.trim() === packet.question) S.unsent = "";
    S.activeJob = job;
    paint();
    watch(job, doc);
  };
  const selector = modelPicker();
  selector.onchange = () => {
    changeModel(selector.value);
    closeModal();
    cloud(tool, extra).catch(showError);
  };
  const detail =
    tool === "verify"
      ? "以及待核对的纪要"
      : tool === "ask"
        ? "以及本次问题"
        : "";
  modal(
    "确认使用 " + plan.provider,
    group(h("h3", {}, operation[tool]), sub(doc.title), selector),
    div(
      "setting-box",
      row(
        icon("file"),
        h("strong", {}, plan.turns + " / " + plan.total_turns + " 段发言"),
        badge(plan.characters.toLocaleString() + " 字"),
      ),
      sub(
        "将发送发言人、校正后的文字、会议日期与时区" +
          detail +
          "。不含音视频、个人笔记、任务历史或工作区密钥。",
      ),
      h(
        "details",
        "details",
        h("summary", {}, "查看将发送的会议内容"),
        h(
          "pre",
          "preview",
          [
            doc.meeting_date || "未提供日期",
            doc.meeting_timezone || "未提供时区",
            ...plan.refs.map((id) => {
              const t = S.byId.get(id);
              return id + " · " + (t.speaker || "未标注") + "　" + t.text;
            }),
            packet.question,
            packet.draft,
          ]
            .filter(Boolean)
            .join("\n"),
        ),
      ),
      plan.turns < plan.total_turns &&
        hint("长会议仅发送相关片段及相邻上下文，本次未覆盖全文。", "alert"),
      sub(
        "接收方为 " +
          new URL(plan.endpoint).hostname +
          "，本次最多 " +
          plan.max_requests +
          " 次模型请求，可能消耗额度。",
      ),
    ),
    hint("只有确认后才会调用模型。归纳结果仍需核对，不会自动执行任务。"),
    buttons(
      btn("取消", closeModal),
      primary("确认发送并分析", confirm, "spark"),
    ),
  );
}

function remember(msg) {
  if (!S.messages.some((m) => msg.id && msg.id === m.id)) S.messages.push(msg);
}
export function restoreJobs(doc) {
  const key = doc.meeting_id + ":" + doc.content_revision;
  if (!S.questions.has(key)) S.questions.set(key, []);
  S.messages = S.questions.get(key);
  S.activeJob = null;
  for (const job of [...doc.recent_jobs].reverse()) {
    if (job.status === "completed" && job.tool === "ask")
      remember({
        id: job.job_id,
        question: job.result.question,
        answer: job.result,
      });
    if (["queued", "running"].includes(job.status)) {
      S.activeJob = job;
      watch(job, doc);
    }
  }
}
async function watch(job, doc) {
  const token = job.job_id + ":" + S.loading;
  if (inFlight.has(token)) return;
  inFlight.add(token);
  try {
    while (["queued", "running"].includes(job.status)) {
      await new Promise((resolve) => setTimeout(resolve, 850));
      if (S.doc !== doc) return;
      job = await api("/jobs/" + encodeURIComponent(job.job_id));
      if (S.doc !== doc) return;
      S.activeJob = job;
      const n = $(".job-progress");
      if (n) n.textContent = statusText(job);
    }
    if (S.doc !== doc) return;
    if (job.status !== "completed") {
      S.activeJob = job;
      paint();
      toast(errors[job.error] || "模型任务失败，已保留本地结果。", true);
      return;
    }
    const fresh = await api(path("", doc));
    if (S.doc !== doc) return;
    if (fresh.content_revision !== job.content_revision) {
      S.activeJob = null;
      toast("发言已修订。旧版结果已保留，不覆盖当前会议。", true);
      paint();
      return;
    }
    S.activeJob = null;
    doc.recent_jobs = fresh.recent_jobs;
    if (job.tool === "minutes") {
      doc.ai_minutes = job.result;
      S.mode = "ai";
      S.tab = "minutes";
    } else if (job.tool === "ask") {
      remember({
        id: job.job_id,
        question: job.result.question,
        answer: job.result,
      });
      S.rail = "ask";
      S.assistant = true;
    } else {
      const id = doc.meeting_id;
      if (!S.drafts.has(id) || S.drafts.get(id) === job.result.draft) {
        S.drafts.set(id, job.result.draft);
        S.localChecks.set(id, {
          ...job.result,
          accepted: new Set(),
          ignored: new Set(),
        });
        S.tab = "verify";
      } else toast("收到的是上一版草稿的核对结果，请重新核对当前草稿。", true);
    }
    paint();
    toast(operation[job.tool] + "完成");
  } catch (err) {
    if (S.doc === doc) showError(err);
  } finally {
    inFlight.delete(token);
  }
}
const statusText = (job) =>
  operation[job.tool] +
  (job.status === "queued"
    ? "已排队"
    : "中 · 第 " +
      Math.max(1, job.part) +
      " / " +
      job.max_requests +
      " 次请求");
export function jobBanner() {
  const job = S.activeJob;
  if (!job) return null;
  const failed = ["failed", "interrupted"].includes(job.status);
  return div(
    "job-banner " + (failed ? "failed" : ""),
    failed ? icon("alert", 16) : span("spinner"),
    span(
      "job-progress",
      failed
        ? errors[job.error] || "未能生成结果，请继续使用本地工具。"
        : statusText(job),
    ),
    spacer(),
    failed &&
      ib("close", "收起错误", () => {
        S.activeJob = null;
        paint();
      }),
  );
}
export function evidence(ref) {
  S.focus = ref;
  S.assistant = true;
  S.rail = "evidence";
  paint();
  S.seek?.(ref);
}
export function citations(refs, dense = false) {
  return refs.map((ref) => {
    const t = S.byId.get(ref);
    if (!t) return null;
    const text = t.start == null && !t.clock ? ref.slice(1) : stamp(t);
    return btn(
      [!dense && icon("sound", 13), text],
      () => evidence(ref),
      "cite" + (dense ? " compact" : ""),
      null,
      {
        title: (t.speaker || "发言") + " · " + t.text.slice(0, 100),
        "aria-label": "查看依据 " + stamp(t),
      },
    );
  });
}
function evidencePane() {
  const turns = S.doc.turns;
  const i = Math.max(
    0,
    turns.findIndex((t) => t.id === S.focus),
  );
  const t = turns[i];
  if (!t) return empty("暂无发言", "导入转写后可以定位原文。");
  return div(
    "rail-evidence",
    row(
      btn(
        "返回问答",
        () => {
          S.rail = "ask";
          paint();
        },
        "plain link sm",
        "back",
      ),
      spacer(),
      span("muted", i + 1 + " / " + turns.length),
    ),
    div(
      "quote-context",
      turns.slice(Math.max(0, i - 1), i + 2).map((v) =>
        div(
          "quote-turn " + (v === t ? "selected" : ""),
          row(
            avatar(v.speaker, "small"),
            h("strong", {}, v.speaker || "未标注"),
            spacer(),
            btn(stamp(v), () => evidence(v.id), "plain link code"),
          ),
          h("p", "flow-text", v.text),
          v.edited &&
            h(
              "details",
              "details",
              h("summary", {}, "已校正 · 查看原话"),
              sub(v.quote),
            ),
        ),
      ),
    ),
    div(
      "row wrap",
      btn("查看逐字稿", () => gotoTab("transcript", t.id), "btn sm", "align"),
      btn("复制发言", () => copy(t.text), "btn sm", "copy"),
    ),
    div(
      "row split",
      btn("上一段", () => evidence(turns[i - 1].id), "plain link sm", "back", {
        disabled: i === 0,
      }),
      btn(
        ["下一段", icon("next", 14)],
        () => evidence(turns[i + 1].id),
        "plain link sm",
        null,
        { disabled: i === turns.length - 1 },
      ),
    ),
  );
}

function recent() {
  const rows = S.doc.recent_jobs;
  modal(
    "模型调用记录",
    sub("显示本版转写最近 12 个任务。修改发言后，旧结果不再用于当前纪要。"),
    rows.length
      ? rows.map((j) =>
          div(
            "small-card",
            row(
              h("strong", {}, operation[j.tool]),
              badge(
                {
                  completed: "已完成",
                  queued: "排队中",
                  running: "处理中",
                  failed: "未采用",
                  interrupted: "已中断",
                }[j.status],
              ),
              spacer(),
              span("muted", day(j.created_at)),
            ),
            sub(
              j.model +
                " · " +
                (j.result?.tokens ? j.result.tokens + " tokens" : "用量未知"),
            ),
            j.error && sub(errors[j.error] || "请求失败"),
            j.result &&
              btn(
                "查看结果",
                () => {
                  closeModal();
                  if (j.tool === "ask") {
                    S.rail = "ask";
                    S.assistant = true;
                    paint();
                    $("#ans-" + j.job_id)?.scrollIntoView({ block: "center" });
                  }
                  if (j.tool === "minutes") {
                    S.doc.ai_minutes = j.result;
                    S.mode = "ai";
                    gotoTab("minutes");
                  }
                  if (j.tool === "verify") {
                    S.drafts.set(S.doc.meeting_id, j.result.draft);
                    S.localChecks.set(S.doc.meeting_id, {
                      ...j.result,
                      accepted: new Set(),
                      ignored: new Set(),
                    });
                    gotoTab("verify");
                  }
                },
                "plain link sm",
              ),
          ),
        )
      : empty(
          "还没有模型记录",
          "本地摘录和本地问答不会调用外部模型。",
          null,
          "history",
        ),
  );
}

function modeHint(mode) {
  if (mode === "semantic")
    return S.semantic_engine === "local_cross"
      ? "本机 MiniLM 问答排序 · 不发送会议内容"
      : "本机 E5 排序 · 不发送会议内容";
  return mode === "model"
    ? "确认发送前会展示使用范围"
    : "仅检索本场会议 · 请核对关键结论";
}
function chat() {
  const doc = S.doc;
  const content = div("messages");
  const chapter = doc.chapters?.find((c) => c.first === S.chapterStart);
  const prompt = h("textarea", {
    placeholder: chapter
      ? "仅询问第 " + chapter.number + " 节…"
      : "询问这场会议的内容…",
    rows: 2,
    maxlength: 1500,
    "aria-label": "输入会议问题",
    value: S.unsent || "",
    oninput: (e) => {
      S.unsent = e.target.value;
    },
  });
  const mode = select(
    [
      ["local", "本地问答"],
      ...(S.semantic_available ? [["semantic", "本地语义增强"]] : []),
      ...(S.gateway.available && !chapter ? [["model", "模型问答"]] : []),
    ],
    chapter && S.askMode === "model" ? "local" : S.askMode || "local",
    {
      "aria-label": "问答方式",
      onchange: (e) => {
        S.askMode = e.target.value;
        const note = $(".assist-disclaimer");
        if (note && !chapter) note.textContent = modeHint(S.askMode);
      },
    },
  );
  const send = btn(icon("up", 18), () => ask(prompt.value), "send", null, {
    "aria-label": "发送问题",
    title: "发送问题",
  });
  async function ask(question) {
    if (!question.trim()) return prompt.focus();
    if (S.activeJob && ["queued", "running"].includes(S.activeJob.status))
      return toast("正在处理上一项模型请求。");
    if (mode.value === "model") {
      return cloud("ask", { question: question.trim() });
    }
    if (send.disabled) return;
    send.disabled = true;
    const revision = doc.revision;
    try {
      const answer = await api(path("/ask", doc), {
        ...version(doc),
        question: question.trim(),
        semantic: mode.value === "semantic",
        chapter_start: chapter?.first,
      });
      if (S.doc !== doc || revision !== doc.revision) return;
      remember({ question, answer });
      if (S.unsent === question) S.unsent = "";
      paint();
      $("#question-form textarea")?.focus({ preventScroll: true });
    } finally {
      send.disabled = false;
    }
  }
  prompt.onkeydown = (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      send.click();
    }
  };
  if (!S.messages.length) {
    const prompts = [
      ["flag", "这次会议做了哪些决定？", "这次会议做了哪些决定？"],
      ["checked", "谁负责哪些行动？", "谁负责哪些行动？"],
      ["alert", "有哪些风险？", "有哪些风险？"],
      ["chat", "还有什么待确认？", "还有什么待确认？"],
    ];
    content.append(
      div(
        "ask-intro",
        div(
          "assistant-orb",
          h("span", "orbit one"),
          h("span", "orbit two"),
          h("span", "orbit three"),
          icon("spark", 26, true),
        ),
        h(
          "h2",
          {},
          chapter
            ? "想了解第 " + chapter.number + " 节的哪些内容？"
            : "想了解这场会议的哪一部分？",
        ),
        sub("从发言中寻找答案，点击出处即可回看上下文。"),
        div(
          "quick-prompts",
          prompts.map(([sym, text, q]) =>
            btn(
              [icon(sym, 16), text, spacer(), icon("leave", 14)],
              () => ask(q),
              "quick-prompt",
            ),
          ),
        ),
      ),
    );
  } else {
    for (const [i, m] of S.messages.entries()) {
      const result = m.answer;
      content.append(
        h(
          "div",
          { class: "exchange", id: "ans-" + (m.id || i) },
          div("question", m.question),
          result.chapter &&
            btn(
              "仅第 " + result.chapter.number + " 节 · 回看范围",
              () => gotoTab("transcript", result.chapter.first),
              "plain sm link",
              "align",
            ),
          row(
            span("spark-mini", icon("spark", 16, true)),
            h(
              "strong",
              {},
              result.engine === "local"
                ? ["local_e5", "local_cross"].includes(result.retrieval)
                  ? "本地语义增强"
                  : "原文检索"
                : result.model,
            ),
          ),
          result.semantic_fallback &&
            sub("本机语义模型暂不可用，本次使用关键词检索。"),
          result.insufficient
            ? group(
                sub("没有定位到足够的依据。试试具体的人名或议题关键词。"),
                result.related?.length > 0 &&
                  h(
                    "details",
                    "details",
                    h("summary", {}, "查看弱相关线索（证据不足）"),
                    result.related.map((t) =>
                      div(
                        "small-card",
                        sub(t.text),
                        row(citations(t.refs, true)),
                      ),
                    ),
                  ),
              )
            : result.intent === "clarify"
              ? group(
                  h("strong", {}, "有几项可能相关，你指的是哪一项？"),
                  result.items.map((item) =>
                    btn(
                      [item.text, spacer(), icon("right", 15)],
                      () => ask(item.text + "什么时候交？"),
                      "quick-prompt",
                    ),
                  ),
                )
              : result.items.map((item) =>
                  h(
                    "p",
                    "answer-text",
                    item.text,
                    " ",
                    citations(item.refs, true),
                  ),
                ),
          row(
            span(
              "muted tiny",
              result.total_turns > result.scanned_turns
                ? "选读 " +
                    result.scanned_turns +
                    " / " +
                    result.total_turns +
                    " 段，未覆盖全文"
                : "已查阅 " + result.scanned_turns + " 段发言",
            ),
            result.total > 8 && span("muted tiny", "仅展示前 8 条"),
            spacer(),
            !result.insufficient &&
              ib(
                "copy",
                "复制回答",
                () => copy(result.items.map((it) => it.text).join("\n")),
                "",
                15,
              ),
          ),
        ),
      );
    }
    requestAnimationFrame(() => {
      content.scrollTop = content.scrollHeight;
    });
  }
  return [
    content,
    div(
      "ask-footer",
      chapter &&
        div(
          "chapter-scope",
          row(
            h("strong", {}, "仅第 " + chapter.number + " 节 · 本机检索"),
            spacer(),
            btn(
              "查整场",
              () => {
                S.chapterStart = null;
                paint();
              },
              "plain sm link",
              "close",
            ),
          ),
          span("tiny", "其他章节可能有更正。本节不调用云端模型。"),
        ),
      h(
        "div",
        { id: "question-form", class: "composer" },
        prompt,
        row(
          icon(S.askMode === "model" ? "spark" : "shield", 14),
          mode,
          spacer(),
          send,
        ),
      ),
      h(
        "small",
        "assist-disclaimer",
        chapter
          ? chapter.title || chapter.excerpt.slice(0, 38)
          : modeHint(S.askMode),
      ),
    ),
  ];
}

export function assistant() {
  const focus = S.rail === "evidence";
  return h(
    "aside",
    {
      class: "assistant " + (S.assistant ? "shown" : ""),
      "aria-label": "会议助手",
    },
    div(
      "assistant-header",
      span("spark-mini", icon(focus ? "sound" : "spark", 20, true)),
      h("h3", {}, focus ? "原文依据" : "会议助手"),
      spacer(),
      ib("history", "模型调用记录", recent, "", 17),
      ib(
        "close",
        "收起助手",
        () => {
          S.assistant = false;
          paint();
        },
        "",
        17,
      ),
    ),
    focus ? evidencePane() : chat(),
  );
}
