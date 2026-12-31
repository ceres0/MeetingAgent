import {
  partialNotice,
  reviewAnswer,
  rejectedDraft,
  reviewOmission,
} from "./review-answer.js";
import { proofLinks, sentenceDialog } from "./review-sentence.js";
import { compareTurns } from "./review-pair.js";
import {
  localRewrite,
  compareQuote,
  isSourceExcerpt,
  strictEvidenceOption,
} from "./rewriting.js";
import { fieldContext, fieldLabel, gapReason } from "./outcomes.js";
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
  label,
  choice,
  row,
  primary,
  closeModal,
  dialog,
  navigate,
  date,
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
import { sourcePage } from "./pages.js";
import { sourceWord, hasWord } from "./word.js";
import { sourceLines } from "./source-lines.js";
import { listening } from "./timeline.js";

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
export async function cloud(
  tool,
  extra = {},
  privacy = { mask: true, words: "" },
) {
  if (!S.gateway.available) return settings();
  const doc = S.doc;
  const requestNo = ++latestPreview;
  const revision = doc.revision;
  const packet = {
    ...version(),
    tool,
    ...extra,
    mask_sensitive: privacy.mask,
    private_terms: privacy.mask
      ? privacy.words
          .split(/\r?\n/)
          .map((t) => t.trim())
          .filter(Boolean)
      : [],
    model: S.model || S.gateway.models[0],
  };
  const base = path("/assist");
  const plan = await api(base + "/preview", packet);
  if (
    doc !== S.doc ||
    S.page !== "meetings" ||
    (privacy.origin && (!dialog.open || !privacy.origin.isConnected)) ||
    requestNo !== latestPreview ||
    doc.revision !== revision
  )
    return;
  const localOnly = plan.indexed_evidence === true && plan.max_requests === 0;
  const request_key = uid();
  let dirty = false;
  const confirm = async () => {
    if (
      dirty ||
      requestNo !== latestPreview ||
      S.doc !== doc ||
      doc.revision !== revision
    )
      throw Error("预览已变化，请重新发起。");
    const job = await api(base, {
      ...packet,
      preview_hash: plan.preview_hash,
      allow_cloud: !localOnly,
      request_key,
    });
    closeModal();
    if (S.doc !== doc) return;
    if (tool === "ask" && S.unsent?.trim() === packet.question) S.unsent = "";
    S.activeJob = job;
    paint();
    watch(job, doc, tool === "ask" ? packet.question : null);
  };
  const selector = modelPicker();
  const masked = choice(
    "替换发言人，遮盖常见联系方式、链接和 @账号",
    privacy.mask,
  );
  const concise =
    tool === "ask" && choice("压缩改写本次回答（试用）", plan.condense);
  const strict =
    tool === "ask" &&
    strictEvidenceOption(tool, plan.strict_evidence, plan.balanced_evidence);
  const extracts =
    tool === "ask" &&
    typeof plan.source_sentences === "boolean" &&
    choice("按发言人选取原句（多轮问答）", plan.source_sentences);
  const indexed =
    extracts &&
    plan.indexed_available === true &&
    choice("按编号选句并补全上下文", plan.indexed_evidence);
  const sourceSelection = () =>
    extracts &&
    !concise.node.checked &&
    !strict.node.checked &&
    !strict.balanced.checked
      ? extracts.node.checked
      : null;
  const syncIndexed = () => {
    if (indexed) indexed.node.disabled = !sourceSelection();
  };
  syncIndexed();
  const words = h("textarea", {
    placeholder: "可填项目代号、机构名称等，每行一个",
    maxlength: 2100,
    rows: 2,
    value: privacy.words,
    "aria-label": "额外遮盖词",
  });
  const extraBox = label(
    "额外遮盖词（可选）",
    words,
    "最多 24 行，每项 2 至 80 字。只在此次预览使用。",
  );
  extraBox.hidden = !privacy.mask;
  const wire = plan.disclosure;
  const disposition = div(
    "setting-box",
    div(
      "row wrap",
      icon("file"),
      h("strong", {}, plan.turns + " / " + plan.total_turns + " 段发言"),
      badge(plan.characters.toLocaleString() + " 字"),
    ),
  );
  const action = primary(
    localOnly ? "仅在本机选句" : "确认发送并分析",
    confirm,
    localOnly ? "shield" : "spark",
  );
  const renew = primary(
    localOnly ? "更新处理预览" : "更新发送预览",
    async () => {
      const entries = words.value
        .split(/\r?\n/)
        .map((t) => t.trim())
        .filter(Boolean);
      if (
        masked.node.checked &&
        (entries.length > 24 ||
          entries.some(
            (t) => Array.from(t).length < 2 || Array.from(t).length > 80,
          ))
      )
        throw Error("请填写最多 24 个遮盖词，每行 2 至 80 个字符。");
      changeModel(selector.value);
      const source = sourceSelection();
      const next = concise
        ? {
            ...extra,
            source_sentences: source,
            indexed_evidence: source && indexed ? indexed.node.checked : null,
            condense: concise.node.checked,
            strict_evidence: strict.node.checked,
            balanced_evidence: strict.balanced.checked,
          }
        : extra;
      return cloud(tool, next, {
        mask: masked.node.checked,
        words: words.value,
        origin: renew,
      });
    },
    "history",
  );
  renew.hidden = true;
  const stale = hint("选项已改变，请更新预览后核对处理方式和范围。", "alert");
  stale.hidden = true;
  const invalidate = () => {
    dirty = true;
    syncIndexed();
    action.disabled = action.hidden = disposition.hidden = true;
    stale.hidden = renew.hidden = false;
    extraBox.hidden = !masked.node.checked;
    if (renew.hasAttribute("aria-busy")) ++latestPreview;
  };
  masked.node.addEventListener("change", invalidate);
  if (extracts) extracts.node.addEventListener("change", invalidate);
  if (indexed) indexed.node.addEventListener("change", invalidate);
  if (concise) concise.node.addEventListener("change", invalidate);
  if (strict) {
    strict.node.addEventListener("change", invalidate);
    strict.balanced.addEventListener("change", invalidate);
  }
  words.addEventListener("input", invalidate);
  selector.addEventListener("change", invalidate);
  const detail =
    tool === "verify"
      ? "以及待核对的纪要"
      : tool === "ask"
        ? "以及本次问题"
        : "";
  if (plan.source_sentences) {
    const method = localOnly
      ? "本机仅从下方发言中选取原句"
      : "带【数字】的句子是候选原话。模型只返回编号，本机按编号摘取原话";
    disposition.append(
      sub(
        (plan.indexed_evidence
          ? method +
            "，按需补入相邻的限定条件。按预览文字计，最多 3 段，共不超过 320 字。"
          : "模型分别查找执行者、动作和依据。每段展示一句原话，最多两段。") +
          "署名只表示发言人，实际执行人请核对原话。开启压缩、严格或平衡复核将切回改写。",
      ),
    );
  }
  if (plan.condense)
    disposition.append(
      sub(
        "本次将要求模型保留主体、条件和语气，尽量缩短回答。改写可能有偏差，返回后请对照原话。",
      ),
    );
  if (localOnly)
    disposition.append(hint("本次仅在本机处理，不向模型发送内容，不收费。"));
  else
    disposition.append(
      sub(
        "接收方为 " +
          new URL(plan.endpoint).hostname +
          "，本次最多 " +
          plan.max_requests +
          " 次模型请求，可能消耗额度。",
      ),
      sub(
        "将发送" +
          (plan.mask_sensitive
            ? "代称与遮盖后的发言"
            : "发言人和当前发言文本") +
          "、会议日期与时区" +
          detail +
          "。不含媒体、会后笔记和任务历史。",
      ),
    );
  disposition.append(
    h(
      "details",
      { class: "details", open: !!privacy.words && privacy.mask },
      h("summary", {}, localOnly ? "查看本机处理范围" : "查看将发送的会议内容"),
      h(
        "pre",
        "preview",
        [
          wire.meeting_date || "未提供日期",
          wire.timezone || "未提供时区",
          ...wire.turns.map(
            ([id, name, body]) => id + " · " + (name || "未标注") + "　" + body,
          ),
          wire.question && "问题　" + wire.question,
          ...wire.claims.map(([id, body]) => id + " · " + body),
        ]
          .filter(Boolean)
          .join("\n"),
      ),
    ),
  );
  if (plan.turns < plan.total_turns)
    disposition.append(
      hint(
        (localOnly ? "本机只处理" : "只发送") +
          "相关片段及邻近上下文，未覆盖全文。",
        "alert",
      ),
    );
  modal(
    localOnly ? "确认本机处理范围" : "确认使用 " + plan.provider,
    div(
      "title-row",
      group(h("h3", {}, operation[tool]), sub(doc.title)),
      !localOnly && selector,
    ),
    group(
      extracts && extracts.view,
      indexed && indexed.view,
      concise && concise.view,
      strict && strict.view,
      masked.view,
      extraBox,
    ),
    !localOnly &&
      hint(
        "仅确认后才调用模型。独立标题也可能含姓名，单字标签不会在全文替换。请检查下方内容并补充遮盖词。",
      ),
    stale,
    disposition,
    buttons(
      btn("取消", () => {
        ++latestPreview;
        closeModal();
      }),
      renew,
      action,
    ),
  );
  dialog.className = "wide disclosure-dialog";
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
// The original question is local to this page. The model response, the
// masked prompt and credentials never enter the recovery state.
const retryInput = new WeakMap();
async function watch(job, doc, question = null) {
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
      if (
        question &&
        job.tool === "ask" &&
        job.meeting_id === doc.meeting_id &&
        job.content_revision === doc.content_revision &&
        job.source_revision === doc.source_revision
      ) {
        retryInput.set(job, { doc, question });
      }
      if (
        (job.error === "review_extra_sources" ||
          (valueRejections.has(job.error) && job.review_refs?.length)) &&
        job.source_revision === doc.source_revision &&
        job.content_revision === doc.content_revision
      ) {
        doc.recent_jobs = [
          job,
          ...doc.recent_jobs.filter((j) => j.job_id !== job.job_id),
        ].slice(0, 12);
      }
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
  job.max_requests === 0
    ? "正在本机选句…"
    : operation[job.tool] +
      (job.status === "queued"
        ? "已排队"
        : "中 · 第 " +
          Math.max(1, job.part) +
          " / " +
          job.max_requests +
          " 次请求");
const valueRejections = new Set([
  "unverified_number",
  "unverified_quantity",
  "unverified_date",
  "unverified_relation",
]);
// A rejected payload may supply navigation IDs. A person must reselect
// evidence from scratch and supply their own wording for a fresh check.
function manualReview(ids, valid) {
  const options = ids.map((id) => {
    const turn = S.byId.get(id);
    const ok = Array.from(turn.text).length <= 1000;
    return {
      turn,
      pick: ok ? choice("选第 " + id.slice(1) + " 段", false, refresh) : null,
    };
  });
  function marked() {
    return options.filter((o) => o.pick?.node.checked).map((o) => o.turn);
  }
  const tally = h("span", {
    role: "status",
    class: "tiny muted",
    "aria-live": "polite",
  });
  const start = btn(
    "用所选原话核对一句",
    () => {
      const chosen = marked();
      if (
        !valid() ||
        !dialog.open ||
        !tally.isConnected ||
        !chosen.length ||
        chosen.length > 5 ||
        !chosen.every(
          (t) => S.byId.get(t.id) === t && t.part === chosen[0].part,
        )
      ) {
        closeModal();
        toast("原话有变化，请重新打开。");
        return;
      }
      sentenceDialog(
        chosen[0],
        chosen.map((t) => t.id),
        "",
        true,
      );
    },
    "btn sm primary",
  );
  function refresh() {
    const chosen = marked();
    for (const { turn, pick } of options) {
      if (pick)
        pick.node.disabled =
          !pick.node.checked &&
          (chosen.length >= 5 ||
            (chosen.length > 0 && turn.part !== chosen[0].part));
    }
    start.disabled = !chosen.length;
    tally.textContent = "已选 " + chosen.length + " / 5 段";
  }
  refresh();
  return {
    picks: options.map(
      (o) => o.pick?.view || sub("此段超过 1,000 字，仅供查看。"),
    ),
    tools: options.some((o) => o.pick) && [tally, start],
  };
}

// These IDs are a navigation aid, never citations for an accepted answer.
function rejectedSources(job) {
  const doc = S.doc;
  const ids = job.review_refs;
  const numeric = valueRejections.has(job.error);
  if (
    (!numeric && job.error !== "review_extra_sources") ||
    job.status !== "failed" ||
    job.tool !== "ask" ||
    !doc ||
    job.meeting_id !== doc.meeting_id ||
    job.content_revision !== doc.content_revision ||
    job.source_revision !== doc.source_revision ||
    !Array.isArray(ids) ||
    ids.length < (numeric ? 1 : 6) ||
    ids.length > (numeric ? 40 : 8) ||
    new Set(ids).size !== ids.length ||
    !ids.every((id) => S.byId.has(id))
  )
    return null;
  return btn(
    "回看 " + ids.length + " 段原话",
    () => {
      if (
        S.doc !== doc ||
        job.source_revision !== doc.source_revision ||
        job.content_revision !== doc.content_revision
      )
        return;
      const manual = manualReview(
        ids,
        () =>
          S.doc === doc &&
          job.source_revision === doc.source_revision &&
          job.content_revision === doc.content_revision,
      );
      const sourceOnly = rejectedDraft(doc, ids);
      const back = btn(
        "清空摘录并返回列表",
        () => {
          if (sourceOnly?.open) {
            sourceOnly.open = false;
            sourceOnly.querySelector("summary")?.focus();
          }
        },
        "btn sm",
      );
      back.hidden = true;
      const listing = div(
        "stack-tight",
        manual.tools &&
          sub(
            "可从同一文件选 1 到 5 段原话，自己写一句纪要核对。勾选不会提交内容，也不调用模型。",
          ),
        ids.map((id, i) => {
          const t = S.byId.get(id);
          return div(
            "small-card",
            row(
              span("muted tiny", i + 1 + " / " + ids.length),
              h("strong", {}, t.speaker || "未标注"),
              span("muted tiny", stamp(t)),
            ),
            h("p", "flow-text", t.text),
            manual.picks[i],
            btn(
              "定位原话",
              () => {
                if (
                  S.doc !== doc ||
                  job.source_revision !== doc.source_revision ||
                  job.content_revision !== doc.content_revision
                )
                  return;
                closeModal();
                evidence(id);
              },
              "plain sm link",
              "right",
              { "aria-label": "定位第 " + (i + 1) + " 段原话" },
            ),
          );
        }),
      );
      // A single sentence can have up to five sources. The separate
      // quote tray has one row per turn, with no shared selection.
      sourceOnly?.addEventListener("toggle", () => {
        listing.hidden = sourceOnly.open;
        back.hidden = !sourceOnly.open;
        if (manual.tools)
          for (const node of manual.tools) node.hidden = sourceOnly.open;
      });
      modal(
        "回看未采用回答的来源",
        hint(
          numeric
            ? "数值、单位或日期未通过核验，整份回答未采用。以下是本次回答涉及的原话，请对照对象和时间核实。没有保留模型改述或自动重试。"
            : "单条回答最多引用 5 段。以下发言来自本次发送的内容，尚未核实与问题的关系。模型改述未保存，也没有自动重试。",
          "alert",
        ),
        sourceOnly,
        listing,
        buttons(btn("关闭", closeModal, "btn"), back, manual.tools),
      );
    },
    "btn sm",
  );
}

function useQuestion(doc, question, revision, job = null) {
  if (
    typeof question !== "string" ||
    !question.trim() ||
    S.doc !== doc ||
    revision !== doc.content_revision
  )
    return null;
  const source = doc.source_revision;
  return btn(
    "带回本地问答",
    () => {
      if (
        S.doc !== doc ||
        doc.source_revision !== source ||
        doc.content_revision !== revision ||
        (job && (S.activeJob !== job || !retryInput.has(job)))
      ) {
        toast("会议或任务已变化，请重新输入问题。", true);
        return;
      }
      if (S.unsent?.trim() && S.unsent.trim() !== question.trim()) {
        toast("输入框里还有其他草稿，已为你保留。清空后可带回原问题。", true);
        return;
      }
      if (job) {
        retryInput.delete(job);
        S.activeJob = null;
      }
      S.assistant = true;
      S.rail = "ask";
      S.askMode = "local";
      S.chapterStart = null;
      S.unsent = question;
      paint();
      $("#question-form textarea")?.focus();
      toast(
        "已填入原问题，范围为本场会议。编辑后可用本地问答查找，不调用模型。",
      );
    },
    "btn sm",
    null,
    { title: "填回本场会议的输入框，不自动查询" },
  );
}

export function jobBanner() {
  const job = S.activeJob;
  if (!job) return null;
  const failed = ["failed", "interrupted"].includes(job.status);
  const original = failed && retryInput.get(job);
  return div(
    "job-banner " + (failed ? "failed" : ""),
    failed ? icon("alert", 16) : span("spinner"),
    span(
      "job-progress",
      failed
        ? errors[job.error] || "未能生成结果，请继续使用本地工具。"
        : statusText(job),
    ),
    failed && rejectedSources(job),
    original &&
      useQuestion(original.doc, original.question, job.content_revision, job),
    spacer(),
    failed &&
      ib("close", "收起错误", () => {
        retryInput.delete(job);
        S.activeJob = null;
        paint();
      }),
  );
}
export function evidence(ref, location = null, refs = [], groups = null) {
  S.answerRefs = {
    meeting: S.doc.meeting_id,
    revision: S.doc.content_revision,
    refs,
    groups,
  };
  const messages = $(".messages");
  if (messages)
    S.answerReturn = {
      doc: S.doc,
      position: messages.scrollTop,
      count: S.messages.length,
    };
  S.focus = ref;
  S.literalFocus = location
    ? {
        location,
        meeting: S.doc.meeting_id,
        revision: S.doc.content_revision,
      }
    : null;
  S.assistant = true;
  S.rail = "evidence";
  paint();
  S.seek?.(ref);
  if (location) {
    requestAnimationFrame(() =>
      $(".quote-turn.selected mark")?.scrollIntoView({ block: "nearest" }),
    );
  }
}
export function citations(refs, dense = false) {
  return refs.map((ref) => {
    const t = S.byId.get(ref);
    if (!t) return null;
    const text =
      t.start == null && !t.clock && !t.page && !t.word && !t.source_line
        ? ref.slice(1)
        : stamp(t);
    return btn(
      [
        !dense &&
          icon(t.word || t.page || t.source_line ? "file" : "sound", 13),
        text,
      ],
      (button) => {
        const parent = button.closest(".exchange");
        // Navigate across the whole answer, but keep the active sentence's
        // citations separate. In particular the same turn can support two items.
        const current = button.closest(".answer-text");
        const pick = (node) => [
          ...new Set(
            Array.from(
              node.querySelectorAll(".cite[data-ref]"),
              (b) => b.dataset.ref,
            ),
          ),
        ];
        const entries = parent
          ? [...parent.querySelectorAll(".answer-text")]
          : [];
        const nav = entries.map(pick);
        const groups = current ? [pick(current), ...nav] : [[ref], ...nav];
        evidence(ref, null, [...new Set(nav.flat())], groups);
      },
      "cite" + (dense ? " compact" : ""),
      null,
      {
        title: (t.speaker || "发言") + " · " + t.text.slice(0, 100),
        "aria-label": "查看依据 " + stamp(t),
        "data-ref": ref,
      },
    );
  });
}
function markedEvidence(t) {
  const focus = S.literalFocus;
  if (
    !focus ||
    focus.meeting !== S.doc.meeting_id ||
    focus.revision !== S.doc.content_revision ||
    focus.location.ref !== t.id
  )
    return t.text;
  const { start, end } = focus.location;
  const points = Array.from(t.text);
  if (
    !Number.isInteger(start) ||
    !Number.isInteger(end) ||
    start < 0 ||
    end <= start ||
    end > points.length
  )
    return t.text;
  return [
    points.slice(0, start).join(""),
    h("mark", {}, points.slice(start, end).join("")),
    points.slice(end).join(""),
  ];
}
function evidencePane() {
  const turns = S.doc.turns;
  const i = Math.max(
    0,
    turns.findIndex((t) => t.id === S.focus),
  );
  const t = turns[i];
  if (!t) return empty("暂无发言", "导入转写后可以定位原文。");
  const currentRefs = S.answerRefs;
  const refs =
    currentRefs?.meeting === S.doc.meeting_id &&
    currentRefs.revision === S.doc.content_revision
      ? currentRefs.refs.filter((ref) => S.byId.has(ref))
      : [];
  const groups =
    currentRefs?.meeting === S.doc.meeting_id &&
    currentRefs.revision === S.doc.content_revision
      ? currentRefs.groups
      : null;
  const cited = groups?.find((g) => g.includes(t.id)) || (groups ? [] : refs);
  const at = refs.indexOf(t.id);
  const nearby = turns
    .slice(Math.max(0, i - 1), i + 2)
    .filter(
      (v) =>
        v.part === t.part &&
        (t.start == null ||
          t.end == null ||
          v.start == null ||
          v.end == null ||
          (v.start <= t.end + 4 && v.end >= t.start - 4)),
    );
  return div(
    "rail-evidence",
    row(
      btn(
        "返回问答",
        () => {
          S.rail = "ask";
          S.answerRefs = null;
          paint();
        },
        "plain link sm",
        "back",
      ),
      spacer(),
      span("muted", i + 1 + " / " + turns.length),
    ),
    refs.length > 1 &&
      at >= 0 &&
      div(
        "answer-sources",
        btn(
          "上一处",
          () => evidence(refs[at - 1], null, refs, groups),
          "plain sm link",
          "back",
          { disabled: at === 0, "aria-label": "上一处回答依据" },
        ),
        span("muted tiny", "回答依据 " + (at + 1) + " / " + refs.length),
        btn(
          ["下一处", icon("next", 14)],
          () => evidence(refs[at + 1], null, refs, groups),
          "plain sm link",
          null,
          { disabled: at === refs.length - 1, "aria-label": "下一处回答依据" },
        ),
      ),
    div(
      "quote-context",
      nearby.map((v) =>
        div(
          "quote-turn " + (v === t ? "selected" : ""),
          row(
            avatar(v.speaker, "small"),
            h("strong", {}, v.speaker || "未标注"),
            spacer(),
            btn(
              stamp(v),
              () =>
                v.source_line
                  ? sourceLines(v)
                  : v.word
                    ? sourceWord(v)
                    : v.page
                      ? sourcePage(v)
                      : evidence(v.id, null, refs, groups),
              "plain link code",
            ),
          ),
          h("p", "flow-text", v === t ? markedEvidence(v) : v.text),
          v === t && listening(t, true),
          v === t &&
            turns.length >= 2 &&
            btn(
              "对照多轮发言",
              () => sentenceDialog(t, cited),
              "plain sm link",
              "search",
            ),
          v === t && localRewrite(t, claimNotice, copyAnswer),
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
      t.word &&
        btn(
          t.word.table ? "查看整行" : "查看原段落",
          () => sourceWord(t),
          "btn sm",
          "file",
        ),
      t.source_line &&
        btn("核对原文行", () => sourceLines(t), "btn sm", "file"),
      t.page && btn("查看来源页", () => sourcePage(t), "btn sm", "file"),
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
              j.max_requests === 0
                ? (j.result?.model || "本机选句") + " · 未调用模型"
                : j.model +
                    " · " +
                    (j.result?.tokens
                      ? j.result.tokens + " tokens"
                      : "用量未知"),
            ),
            j.error && sub(errors[j.error] || "请求失败"),
            rejectedSources(j),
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
  if (mode === "excerpts")
    return "本机选取多轮原话 · 试问“结合这几轮发言，各方分别做了什么？”";
  if (mode === "strict") return "本机核对前五处依据，最多检查 12 个词或数值";
  if (mode === "semantic")
    return S.semantic_engine === "local_cross"
      ? "本机 MiniLM 问答排序 · 不发送会议内容"
      : "本机 E5 排序 · 不发送会议内容";
  return mode === "model"
    ? "确认发送前会展示使用范围"
    : "仅检索本场会议 · 请核对关键结论";
}
function meetingMismatch(period, question) {
  const matches = S.meetings
    .filter((m) => !m.archived && m.meeting_date?.startsWith(period.requested))
    .sort(
      (a, b) =>
        Number(b.project_id === S.doc.project_id) -
        Number(a.project_id === S.doc.project_id),
    );
  return group(
    hint(
      "当前会议日期为" +
        date(period.current) +
        "。问题指定的是 " +
        period.requested +
        "，未用本场内容作答。",
      "calendar",
    ),
    matches.length > 0 &&
      sub(
        "按日期找到 " +
          matches.length +
          " 场。选择后问题会带到新场次，不会自动提交。",
      ),
    matches.slice(0, 4).map((m) =>
      btn(
        [span("flow-text", m.title), spacer(), icon("right", 16)],
        () => {
          S.carryQuestion = { id: m.meeting_id, question };
          navigate("meetings/" + m.meeting_id);
        },
        "quick-prompt",
      ),
    ),
    (!matches.length || matches.length > 4) &&
      btn("查看会议库", () => navigate("library"), "plain sm link", "library"),
  );
}

function sourceLabel(result, item) {
  if (!isSourceExcerpt(result)) return "";
  const cited = S.byId.get(item.refs[0]);
  const speaker =
    S.doc?.content_revision === result.content_revision &&
    cited?.text.includes(item.text) &&
    cited.speaker;
  return speaker ? speaker + "的原话" : "原话摘录";
}

function dialogueAnswer(result) {
  return group(
    ...result.items.map((item) =>
      div(
        "exchange-reply",
        row(
          span("muted tiny", "原提问"),
          citations(item.prompt_refs || [item.prompt_ref], true),
          spacer(),
          item.word_section
            ? badge("按已选段落", "violet")
            : item.word_row
              ? badge("同一行答复", "sea")
              : item.later_change
                ? badge("后文更正", "gold")
                : item.turn_order
                  ? badge("按发言顺序定位", "gold")
                  : badge("可能的答复"),
        ),
        item.turn_order &&
          sub(
            "这位发言人也接续过多位提问者。这里按相邻次序展示，请回看原话确认。",
          ),
        h("p", "answer-text", item.text, " ", citations(item.refs, true)),
        (item.word_row || item.word_section) &&
          div(
            "row wrap",
            item.partial_row && sub("只显示了部分答复。"),
            btn(
              item.word_section ? "从答复原段查看" : "展开问答原行",
              () => sourceWord(S.byId.get(item.refs[0])),
              "plain link sm",
              "file",
            ),
          ),
      ),
    ),
  );
}
function numberWarning(result) {
  const messages = [];
  if (result.unseen_numbers?.length)
    messages.push(
      "以下摘录未逐字出现「" +
        result.unseen_numbers.join("」「") +
        "」。请核对数字或编号的出处。",
    );
  if (result.unchecked_numbers > 0)
    messages.push(
      "另有 " + result.unchecked_numbers + " 项未核对，请拆开提问。",
    );
  return messages.join("");
}
function copyAnswer(result) {
  const lines = [];
  if (result.partial_validation) lines.push(partialNotice(result));
  else if (result.withheld?.some((n) => n.section === "items"))
    lines.push("仅含部分回答，另有内容已撤下，请核实原话。");
  if (result.condense) lines.push("模型压缩稿，请核对引文。");
  for (const note of result.claim_advice || []) {
    if (note.section === "items")
      lines.push("第 " + note.position + " 条待核对。" + note.reason);
  }
  if (numberWarning(result)) lines.push(numberWarning(result));
  if (result.switched) lines.push("已保留首条，其余为按时间分散选择的原文。");
  if (result.items.some((t) => t.turn_order))
    lines.push("含按连续发言顺序定位的内容，请回看原话。");
  if (result.unfinished_quote) lines.push("未说完的原话，尚未定位到答复。");
  if (result.question_parts?.length)
    lines.push("本次为多个问题的相关摘录，请逐项核对。");
  if (result.unmatched?.length && result.cautious)
    lines.push("以下摘录中未核到「" + result.unmatched.join("」「") + "」。");
  if (result.background_unverified) lines.push("提问中的背景信息未确认。");
  if (result.low_coverage || result.focused_lead || result.partial_excerpt)
    lines.push("仅作相关摘录，请核对原话。");
  if (result.literal_checks?.some((v) => v.locations.length))
    lines.push("字面匹配，数值对应的事项仍需核对。");
  for (const item of result.items) {
    const refs = (item.refs || [])
      .map((ref) => S.byId.get(ref))
      .filter(Boolean)
      .map(
        (t) =>
          (t.page || t.word || t.source_line || t.start != null || t.clock
            ? (S.doc.parts.length > 1 ? "文件 " + (t.part + 1) + " · " : "") +
              stamp(t) +
              " · "
            : "") +
          "第 " +
          t.id.slice(1) +
          " 段",
      );
    const source = sourceLabel(result, item);
    lines.push(
      (source ? "【" + source + "】" : "") +
        item.text +
        (refs.length ? " [" + refs.join("、") + "]" : ""),
    );
  }
  return copy(lines.join("\n"));
}
function questionParts(result, prompt) {
  const parts = result.question_parts;
  if (!parts?.length) return null;
  const matched = parts.filter((p) => p.refs.length).length;
  function fillQuestion(text) {
    if (prompt.value.trim() && prompt.value.trim() !== text.trim()) {
      return toast("输入框里还有草稿，请先保留或清空。");
    }
    prompt.value = text;
    S.unsent = text;
    prompt.focus();
    prompt.setSelectionRange(text.length, text.length);
    toast("已放入输入框，可编辑后再发送。");
  }
  return h(
    "details",
    { class: "question-parts", open: !!result.mixed_scope },
    h(
      "summary",
      {},
      parts.length +
        " 个小问 · " +
        (matched ? matched + " 个找到相关用词" : "可拆开查找"),
    ),
    sub("只对照本次列出的原话。点击小问放入输入框，不会自动发送。"),
    parts.map((p, i) =>
      div(
        "part-entry",
        btn(
          [span("part-no", String(i + 1)), span("part-text", p.question)],
          () => fillQuestion(p.question),
          "part-query",
          null,
          { "aria-label": "编辑第 " + (i + 1) + " 个小问" },
        ),
        div(
          "row wrap part-links",
          p.refs.length
            ? [span("muted tiny", "相关原话"), citations(p.refs, true)]
            : span("muted tiny", "没有单独定位"),
        ),
      ),
    ),
    result.omitted_parts > 0 &&
      sub("另有 " + result.omitted_parts + " 问未展开，请分批编辑。"),
  );
}
function literalMatches(result) {
  if (!result.cautious) return null;
  const rows =
    result.literal_checks?.filter((item) => item.locations.length) || [];
  return [
    rows.length > 0 &&
      h(
        "section",
        { class: "literal-checks", "aria-label": "查证词出处" },
        h(
          "strong",
          {},
          result.insufficient ? "线索中出现的词" : "原文中的匹配",
        ),
        rows.map(({ term, locations }) =>
          div(
            "literal-row",
            span("literal-term", term),
            div(
              "row wrap",
              locations.map((loc) => {
                const turn = S.byId.get(loc.ref);
                if (!turn) return null;
                const place = stamp(turn);
                return btn(
                  place,
                  () => evidence(loc.ref, loc),
                  "cite compact",
                  null,
                  {
                    "aria-label": "查看「" + term + "」出现的位置 · " + place,
                    title: (turn.speaker || "发言") + " · " + place,
                  },
                );
              }),
            ),
          ),
        ),
        sub("只核对了字面。请点开出处，确认数值对应的事项和后续更正。"),
      ),
    result.unchecked_count > 0 &&
      hint(
        "另有 " +
          result.unchecked_count +
          " 个词超出单次查证上限，请拆开提问。",
        "alert",
      ),
    result.background_unverified &&
      sub("只找到与问题相关的回应，提问背景里的部分信息仍待核实。"),
    result.joint_refs?.length > 0 &&
      !result.insufficient &&
      div(
        "small-card",
        sub("线索分散在同一人的连续发言中，请连起来看。"),
        div("row wrap", citations(result.joint_refs, true)),
      ),
  ];
}
const semanticLocation = new Map([
  ["semantic_subject", "主体"],
  ["semantic_scope", "范围"],
  ["semantic_cause", "因果关系"],
]);
function reviewSource(note) {
  const refs = Array.isArray(note.refs) ? note.refs : [];
  const range = note.source_span;
  if (refs.length !== 1 || !Array.isArray(range) || range.length !== 2)
    return citations(refs, true);
  const [ref] = refs;
  const turn = S.byId.get(ref);
  const points = Array.from(turn?.text || "");
  const [start, end] = range;
  if (
    !Number.isInteger(start) ||
    !Number.isInteger(end) ||
    start < 0 ||
    end <= start ||
    end > points.length
  )
    return citations(refs, true);
  // Keep long evidence off the button without truncating its actual highlight.
  const relation = semanticLocation.get(note.issue);
  const label = relation
    ? "核对原话中的" + relation
    : end - start > 12
      ? "查看相关原话"
      : "查看原话中的“" + points.slice(start, end).join("") + "”";
  const doc = S.doc;
  const revision = doc.content_revision;
  return btn(
    label,
    () => {
      if (S.doc !== doc || S.doc.content_revision !== revision) return;
      evidence(ref, { ref, start, end }, note.refs || []);
    },
    "btn sm",
    "right",
    { title: "定位到" + stamp(turn) + "的相关原话", "data-ref": ref },
  );
}
function reviewExplanation(note, result) {
  const detail = note.route?.detail;
  return [
    sub(note.reason),
    detail && detail !== note.reason && sub(detail),
    div("row wrap", reviewSource(note)),
    compareTurns(result, note, evidence),
    ...proofLinks(note, evidence),
  ];
}
export function claimNotice(result) {
  const checks = result.claim_checks;
  const notes = result.withheld || [];
  const retained = result.claim_advice || [];
  const singleDraft = result.state === "draft" && retained.length === 1;
  const automatic = (rows) => rows.every((note) => note.route?.mode === "auto");
  const sections = {
    items: "回答",
    lines: "稿件",
    summary: "摘要",
    actions: "行动",
    decisions: "决定",
  };
  const mode = checks?.failed ? "本地语义模型暂不可用。" : "";
  const skipped = checks?.not_scored;
  if (
    !notes.length &&
    !retained.length &&
    !skipped &&
    !checks?.local_model &&
    !checks?.long_uncertain
  )
    return null;
  return div(
    "stack-tight",
    result.partial_validation &&
      div(
        "partial-validation",
        badge("部分保留", "gold"),
        sub(partialNotice(result)),
      ),
    notes.length > 0 &&
      div(
        "small-card",
        h(
          "strong",
          {},
          automatic(notes)
            ? "自动复核 · 已撤下 " + notes.length + " 条"
            : "已撤下 " + notes.length + " 条待核对的说法",
        ),
        notes.map((note, index) =>
          div(
            "stack-tight",
            note.original_position &&
              span("muted tiny", "原回答第 " + note.original_position + " 条"),
            reviewExplanation(note, result),
            reviewOmission(result, note, index + 1),
          ),
        ),
        result.state !== "source_only" &&
          sub("撤下的内容不会进入任务或导出稿。"),
      ),
    skipped > 0 &&
      hint(
        mode +
          "有 " +
          skipped +
          " 条未完成额外的模型核验，仍保留本地规则检查。请核对引用。",
        "alert",
      ),
    retained.length > 0 &&
      h(
        "details",
        {
          class: "details claim-cautions",
          open: retained.some(
            (note) =>
              note.route ||
              note.source_span ||
              /^(qualifier|measure|route|semantic)_/.test(note.issue),
          ),
        },
        h(
          "summary",
          {},
          automatic(retained)
            ? "自动复核 · 保留并提醒"
            : singleDraft
              ? "核对保留的改写"
              : "保留了 " + retained.length + " 条待核对的说法，查看依据",
        ),
        retained.map((note) =>
          div(
            "stack-tight",
            !singleDraft &&
              h(
                "strong",
                {},
                (sections[note.section] || "内容") +
                  " · 第 " +
                  note.position +
                  " 条",
              ),
            reviewExplanation(note, result),
          ),
        ),
        sub(
          singleDraft
            ? "复制附带提醒，关闭后不保存。"
            : "保留表示没有足够证据判定错误，请核对后再使用。",
        ),
      ),
    !retained.length &&
      checks?.long_uncertain > 0 &&
      hint(
        "另有 " +
          checks.long_uncertain +
          " 条长引文或跨段说法无法充分确认，已保留内容，请结合上下文核对。",
        "alert",
      ),
    !retained.length &&
      checks?.weak_match > 0 &&
      hint(
        "有 " +
          checks.weak_match +
          " 条改述的用词与来源有关，但模型未能确认原意。已保留内容，请结合原话核对。",
        "alert",
      ),
    checks?.local_model &&
      !skipped &&
      !checks?.weak_match &&
      sub("已启用本机语义核验，结果仍需结合原话确认。"),
  );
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
  const excerptsAvailable =
    !chapter &&
    doc.turns.length >= 4 &&
    doc.turns.length <= 12 &&
    doc.turns.reduce((n, t) => n + Array.from(t.text).length, 0) <= 2400;
  const mode = select(
    [
      ["local", "本地问答"],
      ...(excerptsAvailable ? [["excerpts", "本机多轮摘录"]] : []),
      ["strict", "谨慎查证"],
      ...(S.semantic_available ? [["semantic", "本地语义增强"]] : []),
      ...(S.gateway.available && !chapter ? [["model", "模型问答"]] : []),
    ],
    (chapter && S.askMode === "model") ||
      (!excerptsAvailable && S.askMode === "excerpts")
      ? "local"
      : S.askMode || "local",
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
  async function ask(question, recheck = false) {
    if (!question.trim()) return prompt.focus();
    if (S.activeJob && ["queued", "running"].includes(S.activeJob.status))
      return toast("正在处理上一项模型请求。");
    if (!recheck && mode.value === "model") {
      return cloud("ask", { question: question.trim() });
    }
    if (send.disabled) return;
    send.disabled = true;
    const revision = doc.revision;
    try {
      const answer = await api(path("/ask", doc), {
        ...version(doc),
        question: question.trim(),
        ...(!recheck && mode.value === "excerpts"
          ? { local_excerpts: true }
          : {}),
        semantic: !recheck && mode.value === "semantic",
        strict: recheck || mode.value === "strict",
        chapter_start: chapter?.first,
      });
      if (S.doc !== doc || revision !== doc.revision) return;
      remember({ question, answer });
      if (!recheck && S.unsent === question) S.unsent = "";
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
      const result =
        m.showTimes && m.answer.other_times
          ? { ...m.answer, items: m.answer.other_times, switched: true }
          : m.answer;
      const localExcerpt =
        result.generation === "indexed-excerpts-1" && result.requests === 0;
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
                ? result.cautious
                  ? "谨慎查证"
                  : ["local_e5", "local_cross"].includes(result.retrieval)
                    ? "本地语义增强"
                    : "原文检索"
                : result.model,
            ),
          ),
          result.focused_lead &&
            !result.insufficient &&
            sub("只有一段发言与问题中的多个关键词集中匹配，请结合上下文核对。"),
          result.unfinished_quote &&
            hint(
              "找到同一句未说完的话，暂时不能判断后面是否有人作答。",
              "alert",
            ),
          result.partial_excerpt &&
            !result.insufficient &&
            sub("只找到部分相关原话，仍有内容需要核实。"),
          result.other_times?.length > 0 &&
            div(
              "time-switch",
              btn(
                m.showTimes ? "恢复原顺序" : "看看其他时间点",
                () => {
                  S.answerReturn = {
                    doc,
                    position: content.scrollTop,
                    count: S.messages.length,
                  };
                  m.showTimes = !m.showTimes;
                  paint();
                  requestAnimationFrame(() =>
                    document
                      .getElementById("ans-" + (m.id || i))
                      ?.querySelector(".time-switch button")
                      ?.focus({ preventScroll: true }),
                  );
                },
                "btn sm",
                "history",
                { "aria-pressed": String(!!m.showTimes) },
              ),
              sub(
                m.showTimes
                  ? "已保留首条。其余引用参考前后 20 秒的讨论，可能替换原先的依据。"
                  : "原文有多处相关讨论，可以保留首条，换一组引用。",
              ),
            ),
          claimNotice(result),
          fieldContext(result),
          questionParts(result, prompt),
          literalMatches(result),
          numberWarning(result) &&
            div(
              "number-warning",
              hint(numberWarning(result), "alert"),
              (result.chapter?.first ?? null) === (chapter?.first ?? null) &&
                btn(
                  "用原问题谨慎查证",
                  () => ask(m.question, true),
                  "plain sm link",
                  "search",
                ),
            ),
          result.unmatched?.length > 0 &&
            result.checked_refs?.length > 0 &&
            hint(
              "已查的 " +
                result.checked_refs.length +
                " 处依据中，未逐字找到「" +
                result.unmatched.join("」「") +
                "」。请核对原话或尝试其他写法。",
              "alert",
            ),
          result.low_coverage &&
            !result.joint_refs?.length &&
            sub("单段原话覆盖的关键词较少，可能遗漏问题的限定条件。"),
          localExcerpt
            ? badge("未调用模型", "sea")
            : result.mask_sensitive && badge("已遮盖后发送", "sea"),
          result.strict_evidence && badge("本次严格复核", "violet"),
          result.balanced_evidence && badge("本次平衡复核（试验）", "violet"),
          result.condense && badge("模型压缩稿 · 请核对原意", "sea"),
          result.semantic_fallback &&
            sub("本机语义模型暂不可用，本次使用关键词检索。"),
          result.intent === "different_meeting"
            ? meetingMismatch(result.period, m.question)
            : result.insufficient && result.withheld?.length
              ? sub("这次没有可直接采用的回答。")
              : result.insufficient
                ? group(
                    sub(
                      (result.word_gap === "no_quote"
                        ? "找不到这段完整的提问引文。请核对数字和用词，或打开纪要搜索问答正文。"
                        : result.word_gap === "repeated"
                          ? "文档有 " +
                            result.matched_rows +
                            " 处相同的问题，请按原文位置核对。"
                          : result.word_gap === "blank"
                            ? "找到了这条问题，答复为空或待补。"
                            : null) ||
                        gapReason(result) ||
                        (result.clarification_requested
                          ? "对方可能没有听清，请查看重述请求和上下文。"
                          : result.mixed_scope
                            ? "这些问题涉及不同日期的会议，请分别查找。"
                            : result.intent === "dialogue"
                              ? "找到了原提问，未定位到可信的接续回答。请查看上下文。"
                              : "没有定位到足够的依据。试试具体的人名或议题关键词。"),
                    ),
                    result.related?.length > 0 &&
                      h(
                        "details",
                        "details",
                        h(
                          "summary",
                          {},
                          result.word_gap
                            ? "查看对应的原文位置"
                            : "查看弱相关线索（证据不足）",
                        ),
                        result.related.map((t) =>
                          div(
                            "small-card",
                            sub(t.text),
                            row(citations(t.refs, true)),
                          ),
                        ),
                      ),
                  )
                : result.intent === "dialogue"
                  ? dialogueAnswer(result)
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
                    : result.items.map((item, index) => [
                        sourceLabel(result, item) &&
                          span("muted tiny", sourceLabel(result, item)),
                        h(
                          "p",
                          "answer-text",
                          result.claim_advice?.some(
                            (note) =>
                              note.section === "items" &&
                              note.position === index + 1,
                          ) && badge("待核对", "gold"),
                          fieldLabel(item),
                          item.field && " ",
                          item.text,
                          " ",
                          citations(item.refs, true),
                        ),
                        compareQuote(result, item),
                      ]),
          result.model &&
            result.insufficient &&
            !result.items?.length &&
            useQuestion(doc, m.question, result.content_revision),
          reviewAnswer(result),
          row(
            span(
              "muted tiny",
              result.intent === "different_meeting"
                ? "已核对会议日期"
                : result.total_turns > result.scanned_turns
                  ? "选读 " +
                    result.scanned_turns +
                    " / " +
                    result.total_turns +
                    " 段，未覆盖全文"
                  : "已查阅 " +
                    result.scanned_turns +
                    (hasWord(doc) ? " 段内容" : " 段发言"),
            ),
            result.total > 8 && span("muted tiny", "仅展示前 8 条"),
            spacer(),
            !result.insufficient &&
              ib("copy", "复制回答", () => copyAnswer(result), "", 15),
          ),
        ),
      );
    }
    requestAnimationFrame(() => {
      if (!content.isConnected) return;
      const saved = S.answerReturn;
      S.answerReturn = null;
      if (saved?.doc === doc && saved.count === S.messages.length) {
        content.scrollTop = saved.position;
        return;
      }
      const last = content.lastElementChild;
      if (last)
        content.scrollTop +=
          last.getBoundingClientRect().top -
          content.getBoundingClientRect().top -
          12;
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
          : modeHint(mode.value),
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
