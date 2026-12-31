/** Offline UI preflight against an in-process fake. No model credentials or external traffic. */
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdir, mkdtemp, writeFile } from "node:fs/promises";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright";
import { AxeBuilder } from "@axe-core/playwright";
import {
  wordingChanges,
  phraseMatches,
} from "../src/meeting_agent/web/studio/wording.js";

import { searchOtherTurns } from "../src/meeting_agent/web/studio/quote-search.js";
import {
  findSpeech,
  resultPage,
  sourcePreview,
} from "../src/meeting_agent/web/studio/speaker-search.js";
{
  const batch = Array.from({ length: 47 }, (_, i) => ({
    id: "t" + (i + 1),
    part: i === 23 ? 2 : 1,
    speaker: i % 2 ? "南桥" : "南桥二组",
    text: "南桥提交的纪要第" + i + "处",
  }));
  const found = findSpeech(batch, 1, "南桥", true);
  assert.equal(found.length, 22);
  assert.equal(findSpeech(batch, 1, "南桥").length, 46);
  assert.equal(findSpeech(batch, 2, "南桥", true).length, 1);
  assert.equal(findSpeech(batch, 2, "南", true).length, 0);
  assert.equal(findSpeech(batch, 1, "  ").length, 0);
  assert.equal(findSpeech(batch, 1, "南桥二组", true).length, 24);
  assert.deepEqual(
    [0, 1, 2, 3].flatMap((k) => resultPage(found, k).items),
    found,
  );
  assert.equal(resultPage(found, 1000).cursor, 3);
  assert.equal(resultPage(found, -1).cursor, 0);
  assert.deepEqual(resultPage([]).items, []);
  for (const shift of [0, 1, 2, 13, 14, 15, 16, 36, 89]) {
    const row = {
      text: "🔸".repeat(shift) + "研发组原话" + "🧩".repeat(50),
      speaker: "徐工",
      part: 1,
    };
    const label = sourcePreview(findSpeech([row], 1, "研发组")[0]);
    assert(label.includes("研发组原话"));
    assert.equal(
      Array.from(label).filter(
        (c) => c.length === 1 && /[\uD800-\uDFFF]/.test(c),
      ).length,
      0,
    );
  }
}
const roster = [
  { id: "t1", part: 0, text: "北区已完成首轮验收。" },
  { id: "t2", part: 1, text: "🔐设备须在周五前调试完成。" },
  { id: "t3", part: 0, text: "🌿设备须在周五前调试完成，联系工程部。" },
  { id: "t4", part: 0, text: "北区已完成首轮验收。" },
  { id: "t5", part: 0, text: "设备须在，周五前调。" },
  { id: "t6", part: 0, text: "超".repeat(1001) },
];
const query = "北区已完成首轮验收，设备须在周五前调试完成。";
const phraseResult = await searchOtherTurns(
  query,
  roster.slice(0, 1),
  roster,
  () => true,
  async () => {},
  false,
);
assert.equal(phraseResult.total, 1);
assert.equal(phraseResult.skipped, 1);
assert.equal(phraseResult.matches[0].start, 1);
assert.equal(phraseResult.matches[0].turn.id, "t3");
const transient = { live: true };
const transcript = [
  ...roster,
  ...Array.from({ length: 30 }, (_, i) => ({
    id: "long" + i,
    part: 0,
    text: "试".repeat(900),
  })),
];
assert.equal(
  await searchOtherTurns(
    query,
    [roster[0]],
    transcript,
    () => transient.live,
    async () => {
      transient.live = false;
    },
  ),
  null,
);
assert.equal(
  await searchOtherTurns(
    query,
    roster.slice(0, 2),
    roster,
    () => true,
    async () => {},
  ),
  null,
);
assert.equal(
  (
    await searchOtherTurns(
      "1200000",
      roster.slice(0, 1),
      roster,
      () => true,
      async () => {},
    )
  ).total,
  0,
);

const prompts = [
  { id: "q", part: 0, speaker: "梁", text: "巡检需要几个人，班次如何安排？" },
  { id: "a", part: 0, speaker: "徐", text: "小组自行协调。" },
  {
    id: "b",
    part: 0,
    speaker: "徐",
    text: "巡检、排班、协调还有安排留到下周。",
  },
  { id: "c", part: 1, speaker: "梁", text: "巡检排班由小组自行协调。" },
  { id: "d", part: 0, speaker: "董事", text: "第一波巡检排班由小组决定。" },
];
const inspect = async (lines, precise) =>
  searchOtherTurns(
    "巡检排班由小组自行协调，安排另议。",
    [lines[1]],
    lines,
    () => true,
    async () => {},
    !precise,
  );
const ranked = await inspect(prompts);
assert.equal((await inspect(prompts, true)).total, 1);
assert.equal(ranked.total, 3);
assert.deepEqual(
  ranked.matches.map((m) => m.turn.id),
  ["d", "b", "q"],
);
assert.deepEqual(ranked.matches[1].pieces, ["巡检", "排班", "安排"]);
assert.equal(ranked.matches[1].kind, "同名发言");
assert.equal(ranked.matches[2].kind, "上一问");
assert.equal(
  (await inspect(prompts.map((t) => ({ ...t, speaker: "" })))).total,
  1,
);
assert.equal(
  (
    await inspect(
      prompts.map((t) => (t.id === "q" ? { ...t, text: "巡检和巡检？" } : t)),
    )
  ).total,
  2,
);
const words = [
  "🌧原料价格上涨导致二期项目延期。",
  "设备组负责与供应商确认到货时间。",
];
const phrases = phraseMatches(
  "原料价格上涨，设备组负责与供应商确认到货时间。",
  words,
);
assert.deepEqual(phrases[0].hits, [
  { start: 1, end: 7, excerpt: "原料价格上涨" },
  null,
]);
assert.equal(phrases[1].hits[1].excerpt, "设备组负责与供应商确认到货时间");
assert.equal(
  phraseMatches("发言人A提出，2026年计划。", [
    "发言人A改了。",
    "2026名客户。",
  ])[0].hits[0],
  null,
);
assert.equal(phraseMatches("新项目5,312吨，三天后上线。", words).length, 2);
assert.deepEqual(phraseMatches("第一项复议，第二项完成。", ["单段"]), []);
assert.deepEqual(
  phraseMatches("无效行，超出范围。", ["长".repeat(1001), "第二段"]),
  [],
);
assert.deepEqual(phraseMatches("超出片段，".repeat(13), words), []);

const beforeText = "🌱新仓可能延期，尚未批复。";
const afterText = "🌱新仓将延期，已经批复。";
const alignment = wordingChanges(beforeText, afterText);
const changed = (rows) => rows.filter((x) => x.mark).map((x) => x.text);
assert.deepEqual(changed(alignment.original), ["可能", "尚未"]);
assert.deepEqual(changed(alignment.revised), ["将", "已经"]);
assert.equal(alignment.original.map((x) => x.text).join(""), beforeText);
assert.equal(alignment.revised.map((x) => x.text).join(""), afterText);
assert.equal(wordingChanges("试行 AB，１２天。", "试行ab 12天!"), null);
assert.deepEqual(changed(wordingChanges("实时 +5%", "实时 -5%").revised), [
  "-",
]);
assert.equal(wordingChanges("长".repeat(601), "短"), null);

const root = fileURLToPath(new URL("../", import.meta.url));
const temp = await mkdtemp(join(tmpdir(), "studio-privacy-"));
const out = resolve(
  process.env.STUDIO_REPORTS || join(root, "reports", "ci", "browser"),
);
await mkdir(out, { recursive: true });
const sock = createServer();
sock.listen(0, "127.0.0.1");
await once(sock, "listening");
const { port } = sock.address();
await new Promise((done) => sock.close(done));
const url = "http://127.0.0.1:" + port;
const py = process.env.STUDIO_PYTHON || join(root, ".venv", "bin", "python");
const forceRecovery = process.argv.includes("--recovery-experiment");
const wholeOnly = process.argv.includes("--whole-response");
assert(!(forceRecovery && wholeOnly));
// The shipping branch is checked without passing either override to Python.
const defaultRecovery = false;
const expectPartial = forceRecovery || (!wholeOnly && defaultRecovery);
const server = spawn(
  py,
  [
    join(root, "tests/studio/disclosure_server.py"),
    String(port),
    ...(forceRecovery ? ["--recovery-experiment"] : []),
    ...(wholeOnly ? ["--whole-response"] : []),
  ],
  {
    cwd: temp,
    env: {
      PATH: process.env.PATH,
      HOME: temp,
      PYTHONPATH: join(root, "src"),
      PYTHONUTF8: "1",
    },
    stdio: ["ignore", "ignore", "inherit"],
  },
);
let browser;
const summary = {
  transport: "in-process",
  external: 0,
  preview: 0,
  confirmed: 0,
  violations: [],
};
try {
  for (let i = 0; i < 120; i++) {
    if (server.exitCode !== null) throw Error("fixture stopped");
    try {
      const status = await (await fetch(url + "/health")).json();
      summary.version = status.version;
      break;
    } catch {
      await delay(180);
    }
  }
  assert(summary.version);
  browser = await chromium.launch({
    executablePath: process.env.PW_EXECUTABLE_PATH || undefined,
    headless: true,
  });
  const context = await browser.newContext({
    viewport: { width: 1360, height: 875 },
    locale: "zh-CN",
  });
  const page = await context.newPage();
  page.setDefaultTimeout(8000);
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.route("**/*", (route) => {
    const u = new URL(route.request().url());
    if (u.protocol.startsWith("http") && u.origin !== url) {
      summary.external++;
      return route.abort();
    }
    if (u.pathname.endsWith("/assist/preview")) summary.preview++;
    if (u.pathname.endsWith("/assist")) summary.confirmed++;
    return route.continue();
  });
  const button = (name) => page.getByRole("button", { name, exact: true });
  const dialog = page.locator("dialog[open]");
  const preview = dialog.locator("pre.preview");
  const mask = dialog.getByRole("checkbox", { name: /替换发言人/ });
  await page.goto(url);
  await button("模型精读").click();
  assert(await mask.isChecked());
  const compact = dialog.getByRole("checkbox", { name: /压缩改写/ });
  const strict = dialog.getByRole("checkbox", { name: "本次严格复核" });
  const indexed = dialog.getByRole("checkbox", {
    name: "按编号选句并补全上下文",
    exact: true,
  });
  assert.equal(await compact.count(), 0);
  assert.equal(await strict.count(), 0);
  assert.equal(await indexed.count(), 0);
  await mask.uncheck();
  assert(!(await button("确认发送并分析").isVisible()));
  await button("更新发送预览").click();
  await button("确认发送并分析").waitFor();
  await dialog.locator("summary").click();
  assert((await preview.innerText()).includes("林悦"));
  await button("取消").click();
  assert.equal(summary.confirmed, 0);
  await page.getByLabel("问答方式").selectOption("model");
  await page
    .getByLabel("输入会议问题")
    .fill("林悦如何介绍拾光项目甲？test@example.test 13800123456");
  await button("发送问题").click();
  assert(await mask.isChecked());
  assert(!(await compact.isChecked()));
  await compact.check();
  assert(!(await button("确认发送并分析").isVisible()));
  await dialog.getByLabel("额外遮盖词").fill("拾光\n项目甲");
  assert(!(await button("确认发送并分析").isVisible()));
  await button("更新发送预览").click();
  await preview.waitFor();
  const actual = await preview.innerText();
  assert.doesNotMatch(actual, /林悦|周航|拾光|项目甲|example.test|13800123456/);
  assert.match(actual, /〔成员/);
  assert.match(actual, /〔已遮盖〕/);
  assert(!(await strict.isChecked()));
  await dialog.getByText(/自动撤下或提醒，仍可能漏检/).waitFor();
  const balanced = dialog.getByRole("checkbox", {
    name: "本次平衡复核（试验）",
  });
  assert(!(await balanced.isChecked()));
  await balanced.check();
  await dialog.getByText(/加一道本机评分/).waitFor();
  assert(!(await button("确认发送并分析").isVisible()));
  const updated = page.waitForResponse((r) =>
    r.url().endsWith("/assist/preview"),
  );
  await button("更新发送预览").click();
  const balanceReply = await updated;
  assert.equal(balanceReply.request().postDataJSON().balanced_evidence, true);
  assert.equal((await balanceReply.json()).balanced_evidence, true);
  await preview.waitFor();
  assert.equal(await preview.innerText(), actual);
  assert(await balanced.isChecked());
  assert(!(await strict.isChecked()));
  await strict.check();
  assert(!(await balanced.isChecked()));
  assert(!(await button("确认发送并分析").isVisible()));
  assert(!(await preview.isVisible()));
  await dialog.getByText(/可能误拦正确内容/).waitFor();
  const refreshed = page.waitForResponse((r) =>
    r.url().endsWith("/assist/preview"),
  );
  await button("更新发送预览").click();
  const wire = await refreshed;
  assert.equal(wire.request().postDataJSON().strict_evidence, true);
  assert.equal(wire.request().postDataJSON().balanced_evidence, false);
  assert.equal(wire.request().postDataJSON().indexed_evidence, null);
  assert.equal((await wire.json()).strict_evidence, true);
  await preview.waitFor();
  assert.equal(await preview.innerText(), actual);
  await dialog.getByLabel("选择模型").selectOption("alternate");
  assert(!(await button("确认发送并分析").isVisible()));
  await button("更新发送预览").click();
  await preview.waitFor();
  assert.equal(await preview.innerText(), actual);
  assert(await compact.isChecked());
  assert(await strict.isChecked());
  assert.match(await dialog.innerText(), /尽量缩短回答/);
  assert.equal(summary.confirmed, 0);
  const audit = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  summary.violations = audit.violations.map((x) => [
    x.id,
    x.nodes.map((v) => v.target),
  ]);
  await preview.focus();
  assert(
    await preview.evaluate(
      (n) => n === document.activeElement && n.tabIndex === 0,
    ),
  );
  await page.screenshot({ path: join(out, "disclosure.png") });
  await page.setViewportSize({ width: 360, height: 790 });
  assert(
    await dialog.evaluate((node) => node.scrollWidth <= node.clientWidth + 1),
  );
  const sent = page.waitForRequest((r) => r.url().endsWith("/assist"));
  await button("确认发送并分析").click();
  assert.equal((await sent).postDataJSON().strict_evidence, true);
  await page.setViewportSize({ width: 1360, height: 875 });
  await page.locator(".answer-text").first().waitFor();
  assert.match(await page.locator(".answer-text").first().innerText(), /林悦/);
  assert(await page.getByText("已遮盖后发送", { exact: true }).isVisible());
  await page.getByText("模型压缩稿 · 请核对原意", { exact: true }).waitFor();
  await page
    .locator(".messages")
    .getByText("本次严格复核", { exact: true })
    .waitFor();
  const original = page.locator(".answer-source");
  await original.locator("summary").first().click();
  if (!(await original.locator("blockquote").first().isVisible()))
    await original.locator("summary").first().click();
  assert.match(await original.innerText(), /林悦/);
  assert.doesNotMatch(await original.innerText(), /〔成员[A-Z]/);
  await page.setViewportSize({ width: 360, height: 790 });
  assert(
    await original.evaluate((node) => node.scrollWidth <= node.clientWidth + 1),
  );
  await page.setViewportSize({ width: 1360, height: 875 });
  summary.condense = true;
  assert.equal(summary.confirmed, 1);

  // Re-open a legacy text import, including the original heading spellings.
  const packet = {
    title: "标题示例",
    parts: [
      {
        name: "legacy.md",
        format: "text",
        content:
          "# 发布会议\n### 临风甲：\n临风甲负责流程复查。\n### Sail Unit:\nSail Unit will review it.\n### 我：\n我想问明细。",
      },
    ],
  };
  const ingest = async (path, body) => {
    const res = await fetch(url + "/v1/studio/imports" + path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    assert(res.ok);
    return res.json();
  };
  const plan = await ingest("/preview", packet);
  const receipt = await ingest("", {
    ...packet,
    preview_hash: plan.preview_hash,
    idempotency_key: "heading-disclosure",
  });
  await page.goto(url + "/#/meetings/" + receipt.meeting_id);
  await page
    .getByRole("heading", { level: 1, name: packet.title, exact: true })
    .waitFor();
  await button("模型精读").click();
  assert(await mask.isChecked());
  await dialog.locator("summary").click();
  const safe = await preview.innerText();
  assert.doesNotMatch(safe, /临风甲|sail unit|### 我/i);
  assert.match(safe, /我想问明细/);
  assert.match(safe, /〔已遮盖〕/);
  await button("取消").click();
  assert.equal(summary.confirmed, 1);
  summary.headingPreview = true;

  const estimate = "公司本月计提存货跌价准备约2亿元，完整说明请参阅后续材料。";
  const tentative = "公司计提存货跌价准备2亿元。";
  // A supplementary character distinguishes code point and UTF-16 offsets.
  const earnings = "🧱公司去年归母净利润为8亿元，完整说明请参阅正式报告。";
  const rejected = "公司去年净利润8亿元。";
  const gate = {
    title: "上线复核演练",
    parts: [
      {
        content: [
          "李宁：评审结论是不批准上线，继续内部测试。",
          "叶秋：采购价格下降。",
          "陈晨：项目组选择年度订购。",
          "苏桐：" + estimate,
          "徐文：" + earnings,
        ].join("\n"),
      },
    ],
  };
  const gatePlan = await ingest("/preview", gate);
  const stored = await ingest("", {
    ...gate,
    preview_hash: gatePlan.preview_hash,
    idempotency_key: "claim-check-probe",
  });
  await page.goto(url + "/#/meetings/" + stored.meeting_id);
  await page
    .getByRole("heading", { level: 1, name: gate.title, exact: true })
    .waitFor();
  await page.getByLabel("问答方式").selectOption("model");
  await page.getByLabel("输入会议问题").fill("评审是否同意上线？");
  await button("发送问题").click();
  assert(!(await compact.isChecked()));
  assert(!(await strict.isChecked()));
  await button("确认发送并分析").click();
  await page.getByText("已撤下 2 条待核对的说法", { exact: true }).waitFor();
  await page.getByText(/两项陈述分别出现/).waitFor();
  assert.equal(
    await page.getByRole("button", { name: /原因线索 ·/ }).count(),
    1,
  );
  assert.match(
    await page.locator(".answer-text").first().innerText(),
    /继续内部测试/,
  );
  assert.doesNotMatch(
    await page.locator(".messages").innerText(),
    /评审批准上线/,
  );
  assert.equal(summary.confirmed, 2);
  const advice = page.locator(".claim-cautions");
  await advice.locator("summary").click();
  assert.match(await advice.innerText(), /因果关系/);
  assert.match(await advice.innerText(), /第 2 条/);
  assert.equal(await advice.getByRole("button").count(), 3);
  const wholePair = advice.getByRole("button", {
    name: "同屏对照 2 段发言",
    exact: true,
  });
  await wholePair.click();
  await dialog.getByText("按发言顺序对照", { exact: true }).waitFor();
  assert.equal(await dialog.locator(".contrast-card").count(), 2);
  assert.equal(await dialog.locator(".between-switch").count(), 0);
  assert.equal(await dialog.locator(".contrast-card mark").count(), 0);
  await dialog.getByRole("button", { name: "返回", exact: true }).click();
  assert.equal(await original.count(), 2);
  await original.last().locator(":scope > summary").click();
  assert.equal(await original.last().locator("blockquote").count(), 2);
  assert.match(await original.last().innerText(), /采购价格下降/);
  assert.match(await original.last().innerText(), /项目组选择年度订购/);
  assert.doesNotMatch(await original.last().innerText(), /评审|导致/);
  assert.equal(summary.confirmed, 2);
  assert.match(
    await page.locator(".answer-text").last().innerText(),
    /项目组选择年度订购/,
  );
  assert.equal(
    await page.locator(".answer-text").first().getByText("待核对").count(),
    0,
  );
  assert.equal(
    await page.locator(".answer-text").last().getByText("待核对").count(),
    1,
  );
  await page.evaluate(() =>
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: {
        writeText: async (v) => {
          document.documentElement.dataset.copied = v;
        },
      },
    }),
  );
  await button("复制回答").click();
  const copied = await page.evaluate(
    () => document.documentElement.dataset.copied,
  );
  assert.match(copied, /第 2 条待核对/);
  assert.match(copied, /因果关系/);
  assert.doesNotMatch(copied, /评审批准上线|采购价格下降导致|李宁|叶秋|陈晨/);
  summary.meaning = true;
  await page.screenshot({ path: join(out, "claim-check.png") });

  const batch = page.locator(".answer-checks");
  const batchSummary = batch.locator(":scope > summary");
  const opened = [];
  const trackBatch = (q) => {
    if (q.url().endsWith("/review-sentence")) opened.push(q.postDataJSON());
  };
  page.on("request", trackBatch);
  await batchSummary.click();
  assert.match(await batch.innerText(), /当前工作台，不调用模型/);
  assert.equal(opened.length, 0);
  await button("开始逐条核对").click();
  await batch.getByText(/已核对 2 \/ 2/).waitFor();
  assert.deepEqual(
    opened.map((q) => [q.text, q.refs, q.strict_evidence]),
    [
      ["继续内部测试。", ["t1"], true],
      ["价格导致项目组选择年度订购。", ["t2", "t3"], true],
    ],
  );
  assert.equal(summary.confirmed, 2);
  const checked = batch.locator(".checked-item");
  assert.equal(await checked.count(), 2);
  assert.doesNotMatch(await batch.innerText(), /评审批准上线/);
  await page.setViewportSize({ width: 360, height: 804 });
  if (!((await checked.last().getAttribute("open")) === ""))
    await checked.last().locator("summary").click();
  assert(await batch.evaluate((el) => el.scrollWidth <= el.clientWidth + 1));
  await batch.scrollIntoViewIfNeeded();
  await page.screenshot({ path: join(out, "strict-review-360.png") });
  await button("单独核对第 2 条").click();
  assert.equal(
    await dialog.getByLabel("待核对的纪要").inputValue(),
    "价格导致项目组选择年度订购。",
  );
  assert(
    await dialog.getByRole("checkbox", { name: "扩大检查范围" }).isChecked(),
  );
  assert.equal(await dialog.locator(".evidence-pick:has(:checked)").count(), 2);
  await button("关闭并清空").click();
  await page.setViewportSize({ width: 1360, height: 875 });
  assert.equal(opened.length, 2);
  await button("清空复核结果").click();
  assert.equal(await checked.count(), 0);
  // A delayed check cannot overwrite a cancelled batch or submit another item.
  let releaseFirst;
  const stalled = new Promise((resolve) => {
    releaseFirst = resolve;
  });
  await page.route(
    "**/review-sentence",
    async (r) => {
      await stalled;
      await r.abort().catch(() => {});
    },
    { times: 1 },
  );
  const observedBatch = page.waitForRequest((req) =>
    req.url().endsWith("/review-sentence"),
  );
  await button("开始逐条核对").click();
  await observedBatch;
  await button("停止并清空").click();
  releaseFirst();
  await page.waitForFunction(
    () => !document.querySelector(".answer-checks [aria-busy]"),
  );
  assert.equal(opened.length, 3);
  assert.equal(await checked.count(), 0);
  // A conflict on the second request invalidates this entire read-only view.
  let responseCount = 0;
  await page.route(
    "**/review-sentence",
    async (r) => {
      if (++responseCount === 1) return r.continue();
      await r.fulfill({ status: 409, json: { code: "conflict" } });
    },
    { times: 2 },
  );
  await button("开始逐条核对").click();
  await batch.getByText(/未完成核对/).waitFor();
  assert.equal(await checked.count(), 0);
  assert.equal(opened.length, 5);
  await batchSummary.click();
  page.off("request", trackBatch);
  assert.equal(summary.confirmed, 2);
  summary.batchReview = true;

  const opening = [];
  const trackStart = (req) => {
    if (req.url().endsWith("/review-sentence"))
      opening.push(req.postDataJSON().refs);
  };
  page.on("request", trackStart);
  const checkedTurns = () =>
    dialog.locator(".evidence-pick:has(:checked) strong").allTextContents();
  await original.last().getByRole("button", { name: "带入本句核对" }).click();
  const kept = dialog.getByLabel("待核对的纪要");
  assert.equal(await kept.inputValue(), "价格导致项目组选择年度订购。");
  assert.deepEqual(await checkedTurns(), ["叶秋", "陈晨"]);
  await kept.fill("只改当前草稿。");
  await button("关闭并清空").click();
  assert(
    !(await page.locator(".messages").innerText()).includes("只改当前草稿"),
  );
  assert.match(
    await page.locator(".answer-text").last().innerText(),
    /价格导致项目组选择年度订购/,
  );
  await page.getByRole("button", { name: /原因线索 ·/ }).click();
  assert.equal(
    await page.locator(".quote-turn.selected mark").innerText(),
    "采购价格下降",
  );
  await button("返回问答").click();
  await page.locator(".answer-text .cite").first().click();
  const verifyText = button("对照多轮发言");
  await verifyText.click();
  assert.deepEqual(await checkedTurns(), ["李宁"]);
  assert.equal(await kept.inputValue(), "");
  await button("关闭并清空").click();
  await button("下一处回答依据").click();
  await verifyText.click();
  assert.deepEqual(await checkedTurns(), ["叶秋", "陈晨"]);
  await button("关闭并清空").click();
  await button("上一处回答依据").click();
  page.off("request", trackStart);
  assert.deepEqual(opening, []);
  summary.itemCitations = true;
  await verifyText.click();
  const paste = dialog.getByLabel("待核对的纪要");
  const inspect = button("核对这一句");
  const evidencePicks = dialog.locator(".evidence-pick input");
  assert.equal(await inspect.isDisabled(), true);
  assert((await evidencePicks.count()) >= 3);
  await evidencePicks.nth(0).uncheck();
  await evidencePicks.nth(1).check();
  await evidencePicks.nth(2).check();
  await paste.fill("采购价格下降导致项目组选择年度订购。");
  const review = page.waitForResponse((r) =>
    r.url().endsWith("/review-sentence"),
  );
  await inspect.click();
  const actualCheck = await review;
  assert.equal(actualCheck.ok(), true);
  const inspected = await actualCheck.json();
  assert.equal(inspected.issue, "exchange_join");
  assert.deepEqual(inspected.refs, ["t2", "t3"]);
  assert.equal(inspected.requests, 0);
  assert(!JSON.stringify(inspected).includes("采购价格下降导致"));
  await dialog.getByText("建议回看原话").waitFor();
  assert.deepEqual(
    await dialog.locator(".sentence-proof mark").allTextContents(),
    ["采购价格下降", "项目组选择年度订购"],
  );
  const report = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  assert.deepEqual(
    report.violations.map((v) => [v.id, v.nodes[0]?.failureSummary]),
    [],
  );
  await page.screenshot({ path: join(out, "multi-turn-check.png") });
  await page.setViewportSize({ width: 360, height: 800 });
  assert(await dialog.evaluate((el) => el.scrollWidth <= el.clientWidth + 1));
  await dialog.locator(".sentence-outcome").scrollIntoViewIfNeeded();
  await page.screenshot({ path: join(out, "multi-turn-mobile.png") });
  await paste.fill("采购价格下降，项目组选择年度订购。");
  assert.equal(await dialog.locator(".sentence-proof").count(), 0);
  await inspect.click();
  await dialog.getByText("未见明确冲突", { exact: true }).waitFor();
  await dialog.locator(".sentence-sources > summary").click();
  await evidencePicks.nth(2).uncheck();
  await inspect.click();
  await dialog.getByText("未引用", { exact: true }).first().waitFor();
  const compare = button("加入本次核对");
  await compare.waitFor();
  assert.equal(await evidencePicks.nth(2).isChecked(), false);
  const requests = [];
  const track = (r) => {
    if (r.url().endsWith("/review-sentence"))
      requests.push(r.postDataJSON().refs);
  };
  page.on("request", track);
  await compare.first().click();
  assert.equal(await evidencePicks.nth(2).isChecked(), true);
  assert.equal(
    await evidencePicks
      .nth(2)
      .evaluate((node) => node === document.activeElement),
    true,
  );
  assert.equal(await paste.inputValue(), "采购价格下降，项目组选择年度订购。");
  await dialog.getByText(/请重新核对/).waitFor();
  assert.deepEqual(requests, []);
  await page.screenshot({ path: join(out, "multi-turn-add.png") });
  await inspect.click();
  await dialog.getByText("未见明确冲突", { exact: true }).waitFor();
  page.off("request", track);
  assert.deepEqual(requests, [["t2", "t3"]]);
  await button("关闭并清空").click();
  await verifyText.click();
  assert.equal(await paste.inputValue(), "");
  await button("关闭并清空").click();
  assert.equal(summary.confirmed, 2);
  await page.setViewportSize({ width: 1280, height: 900 });
  const rewrite = button("本机压缩这段");
  const local = page.locator(".rewrite-result");
  const before = summary.preview;
  assert.equal(await rewrite.count(), 1);
  const onWire = page.waitForRequest((r) => r.url().endsWith("/rewrite"));
  await rewrite.click();
  const selected = (await onWire).postDataJSON();
  assert.deepEqual(Object.keys(selected).sort(), [
    "base_revision",
    "ref",
    "source_revision",
  ]);
  assert.equal(selected.ref, "t1");
  await button("复制草稿").waitFor();
  assert.match(await local.innerText(), /继续内部测试/);
  await button("复制草稿").click();
  assert.match(
    await page.evaluate(() => document.documentElement.dataset.copied),
    /模型压缩稿.*\n不批准上线，继续内部测试/,
  );
  await page.setViewportSize({ width: 360, height: 790 });
  assert(
    await local.evaluate((node) => node.scrollWidth <= node.clientWidth + 1),
  );
  await page.screenshot({ path: join(out, "rewrite-mobile.png") });
  await local.locator(".wording-compare summary").click();
  const sourceWords = local.locator(".wording-original p");
  await sourceWords.waitFor();
  assert.equal(
    await sourceWords.innerText(),
    "评审结论是不批准上线，继续内部测试。",
  );
  assert.match(
    await sourceWords.locator("mark").first().innerText(),
    /评审结论/,
  );
  assert.equal(
    await local.locator(".wording-revised p").innerText(),
    "不批准上线，继续内部测试。",
  );
  assert.equal(summary.confirmed, 2);
  await page.screenshot({ path: join(out, "wording-mobile.png") });
  await button("清除草稿").click();
  assert.equal(await local.innerText(), "");
  await button("下一段").click();
  await rewrite.click();
  await local.getByText(/已拦截|未采用|不符/).waitFor();
  assert.doesNotMatch(await local.innerText(), /90%/);
  assert.equal(await button("复制草稿").count(), 0);
  await button("重新选择").click();
  assert.equal(await local.innerText(), "");
  assert.equal(summary.preview, before);
  assert.equal(summary.confirmed, 2);
  summary.localRewrite = true;

  await button("下一段").click();
  await button("下一段").click();
  const quote = page.locator(".quote-turn.selected > p.flow-text");
  const panel = page.locator(".quote-rewrite");
  const enforce = panel.getByRole("checkbox", { name: "本次严格复核" });
  let calls = 0;
  page.on("request", (r) => {
    if (r.url().endsWith("/rewrite")) calls++;
  });
  const checkRoute = async ({
    source,
    text,
    ref,
    cue,
    check,
    mode,
    action,
    capture,
  }) => {
    const forced = mode === "strict";
    const blocked = action === "withhold";
    const prior = calls;
    assert.equal(await quote.innerText(), source);
    assert.equal(await quote.locator("mark").count(), 0);
    assert(!(await enforce.isChecked()));
    await panel.getByText(/自动撤下或提醒，仍可能漏检/).waitFor();
    if (forced) {
      const alternate = panel.getByRole("checkbox", {
        name: "本次平衡复核（试验）",
      });
      assert(!(await alternate.isChecked()));
      await alternate.check();
      await enforce.check();
      assert(!(await alternate.isChecked()));
      await panel.getByText(/可能误拦正确内容/).waitFor();
    }
    assert.equal(await local.innerText(), "");
    assert.equal(calls, prior);
    const checked = page.waitForResponse((r) => r.url().endsWith("/rewrite"));
    await rewrite.click();
    const reply = await (await checked).json();
    assert.equal(calls, prior + 1);
    assert.equal(reply.strict_evidence, forced);
    assert.equal(reply.state, blocked ? "source_only" : "draft");
    const [note] = blocked ? reply.withheld : reply.claim_advice;
    assert.equal(note.route.mode, mode);
    assert.equal(note.route.action, action);
    assert.equal(note.route.check, check);
    assert.deepEqual(note.refs, [ref]);
    const offset = Array.from(source).indexOf(cue[0]);
    assert.deepEqual(note.source_span, [
      offset,
      offset + Array.from(cue).length,
    ]);
    const locate = button("查看原话中的“" + cue + "”");
    await locate.waitFor();
    assert.equal(await locate.getAttribute("data-ref"), ref);
    assert(!(await enforce.isVisible()));
    const visible = await local.innerText();
    assert(visible.includes(note.reason));
    assert(note.route.detail && visible.includes(note.route.detail));
    assert(visible.includes(forced ? "本次严格复核" : "自动复核"));
    if (blocked) {
      assert(!JSON.stringify(reply).includes(text));
      assert(!(await page.locator("body").textContent()).includes(text));
      assert.equal(await button("复制草稿").count(), 0);
    } else {
      assert(visible.includes(text));
      assert.match(visible, /复制附带提醒/);
    }
    assert(
      await local.evaluate((node) => node.scrollWidth <= node.clientWidth + 1),
    );
    await page.locator("#toast").waitFor({ state: "hidden" });
    await page.screenshot({ path: join(out, capture + "-mobile.png") });
    if (!blocked) {
      await button("复制草稿").click();
      const clipboard = await page.evaluate(
        () => document.documentElement.dataset.copied,
      );
      assert(clipboard.includes("第 1 条待核对"));
      assert(clipboard.includes(note.reason));
      assert(clipboard.includes(text));
    }
    await locate.click();
    await quote.locator("mark").waitFor();
    assert(!(await enforce.isChecked()));
    assert.equal(await quote.innerText(), source);
    assert.deepEqual(await quote.locator("mark").allTextContents(), [cue]);
    assert.equal(calls, prior + 1);
  };
  const weak = {
    source: estimate,
    text: tentative,
    ref: "t4",
    cue: "约",
    check: "context",
  };
  await checkRoute({
    ...weak,
    mode: "auto",
    action: "remind",
    capture: "qualifier-warning",
  });
  // Clear all highlighting before checking the same passage in strict mode.
  await button("上一段").click();
  await button("下一段").click();
  await checkRoute({
    ...weak,
    mode: "strict",
    action: "withhold",
    capture: "qualifier-strict",
  });
  await button("下一段").click();
  await checkRoute({
    source: earnings,
    text: rejected,
    ref: "t5",
    cue: "归母",
    check: "metric",
    mode: "auto",
    action: "withhold",
    capture: "qualifier-auto",
  });
  await page.screenshot({ path: join(out, "qualifier-mobile.png") });
  await button("复制发言").click();
  assert.equal(
    await page.evaluate(() => document.documentElement.dataset.copied),
    earnings,
  );
  await button("上一段").click();
  assert.equal(await quote.locator("mark").count(), 0);
  assert.equal(summary.preview, before);
  assert.equal(summary.confirmed, 2);
  assert.equal(calls, 3);
  summary.qualifierReview = true;
  summary.strictEvidence = true;

  // A withheld answer before a retained one must never shift the warning's numbering.
  await button("返回问答").click();
  await page.setViewportSize({ width: 1360, height: 875 });
  await page.getByLabel("问答方式").selectOption("model");
  await page
    .getByLabel("输入会议问题")
    .fill("请整理财务摘要，说明计提和利润。");
  await button("发送问题").click();
  assert(!(await strict.isChecked()));
  await button("确认发送并分析").click();
  const exchange = page.locator(".messages .exchange").last();
  await exchange.getByRole("button", { name: "查看原话中的“归母”" }).waitFor();
  await exchange.getByRole("button", { name: "查看原话中的“约”" }).waitFor();
  assert.equal(await exchange.locator(".answer-text").count(), 1);
  assert((await exchange.innerText()).includes(tentative));
  assert(!(await exchange.textContent()).includes(rejected));
  await exchange.getByRole("button", { name: "复制回答" }).click();
  const answer = await page.evaluate(
    () => document.documentElement.dataset.copied,
  );
  assert(answer.includes("第 1 条待核对") && answer.includes(tentative));
  assert(!answer.includes(rejected));
  assert.equal(summary.confirmed, 3);
  assert.equal(calls, 3);
  summary.automaticEvidence = true;

  // Restore a synthetic completed job. These examples exercise the response
  // contract and Unicode offsets in the UI, independently of model selection.
  const cases = [
    {
      issue: "semantic_cause",
      label: "因果关系",
      prefix: "🧱复盘发现，",
      quote: "原料价格上涨导致二期项目延期",
      reason: "请核对事件的因果方向。",
      detail: "原话和改写中的原因与结果交换了位置。",
    },
    {
      issue: "semantic_subject",
      label: "主体",
      prefix: "按分工，",
      quote: "设备组负责与供应商确认到货时间",
      reason: "请核对任务的负责方。",
      detail: "原话中执行任务的团队与改写不同。",
    },
    {
      issue: "semantic_scope",
      label: "范围",
      prefix: "本月起，",
      quote: "仅对华东地区的试点门店开放延期申请",
      reason: "请核对试点的适用范围。",
      detail: "改写没有保留地区限制。",
    },
  ];
  const sources = cases.map(({ prefix, quote }) => prefix + quote + "。");
  const semanticMeeting = {
    title: "证据关系复核演练",
    parts: [
      {
        content: sources
          .map((s, i) => ["小林", "小陈", "小徐"][i] + "：" + s)
          .join("\n"),
      },
    ],
  };
  const { meeting_id } = await ingest("", {
    ...semanticMeeting,
    preview_hash: (await ingest("/preview", semanticMeeting)).preview_hash,
    idempotency_key: "semantic-evidence-probe",
  });
  const endpoint = url + "/v1/studio/meetings/" + meeting_id;
  const doc = await (await fetch(endpoint)).json();
  const [cause, subject, scope] = cases.map(
    ({ issue, prefix, quote, reason, detail }, i) => ({
      section: "items",
      issue,
      reason,
      refs: ["t" + (i + 1)],
      source_span: [
        Array.from(prefix).length,
        Array.from(prefix + quote).length,
      ],
      route: {
        check: "semantic",
        mode: "auto",
        action: i === 2 ? "remind" : "withhold",
        detail,
      },
    }),
  );
  const result = {
    question: "项目进度和试点安排如何？",
    model: "demo",
    content_revision: doc.content_revision,
    total_turns: 3,
    scanned_turns: 3,
    total: 1,
    items: [{ text: "试点门店可以申请延期。", refs: scope.refs }],
    // The server normally omits rejected wording. Inject unexpected text
    // fields here to catch a client that renders or copies the entire note.
    withheld: [
      {
        ...cause,
        text: "项目延期造成原料涨价。",
        // Reverse the two pointers, keep their original code-point offsets.
        review_evidence: [
          {
            ref: "t1",
            start: cause.source_span[0] + 8,
            end: cause.source_span[1],
            kind: "effect",
            cited: true,
          },
          {
            ref: "t1",
            start: cause.source_span[0],
            end: cause.source_span[0] + 6,
            kind: "cause",
            cited: true,
          },
        ],
      },
      {
        ...subject,
        text: "采购组确认到货时间。",
        review_evidence: [
          {
            ref: "t2",
            start: subject.source_span[0],
            end: subject.source_span[1],
            kind: "voice",
            cited: true,
          },
          { ref: "t1", start: 6, end: 12, kind: "context", cited: false },
        ],
      },
    ],
    claim_advice: [
      {
        ...scope,
        position: 1,
        review_evidence: [
          { ref: "t1", start: 1, end: 6, kind: "contrast", cited: false },
        ],
      },
    ],
  };
  const job = { job_id: "semantic", status: "completed", tool: "ask", result };
  await page.route(
    endpoint,
    (r) => r.fulfill({ json: { ...doc, recent_jobs: [job] } }),
    { times: 1 },
  );
  await page.goto(url + "/#/meetings/" + meeting_id);
  const restored = page.locator("#ans-semantic");
  await restored.waitFor();
  await page.setViewportSize({ width: 360, height: 790 });
  const noRejectedWording = (text) => {
    for (const note of result.withheld) assert(!text.includes(note.text));
  };
  noRejectedWording(await page.locator("body").innerHTML());
  const pairs = restored.getByRole("button", {
    name: "同屏对照 2 段发言",
    exact: true,
  });
  assert.equal(await pairs.count(), 2);
  const compareCalls = [];
  const watchCompare = (r) => {
    if (
      r.url().endsWith("/review-sentence") ||
      r.url().endsWith("/assist") ||
      r.url().endsWith("/rewrite")
    )
      compareCalls.push(r.url());
  };
  page.on("request", watchCompare);
  const spans = restored.getByRole("button", {
    name: "同段核对 2 处",
    exact: true,
  });
  await spans.click();
  await dialog.getByText("核对同一段里的不同说法", { exact: true }).waitFor();
  assert.equal(await dialog.locator(".contrast-card").count(), 1);
  await dialog
    .getByText("待核对的原因 · 待核对的结果", { exact: true })
    .waitFor();
  assert.equal(
    await dialog.locator(".contrast-card .flow-text").textContent(),
    sources[0],
  );
  assert.deepEqual(await dialog.locator("mark[data-spot]").allTextContents(), [
    "原料价格上涨",
    "二期项目延期",
  ]);
  assert.deepEqual(
    await dialog
      .locator("mark[data-spot]")
      .evaluateAll((nodes) => nodes.map((n) => n.dataset.spot)),
    ["1", "2"],
  );
  noRejectedWording(await page.locator("body").innerHTML());
  assert(await dialog.evaluate((n) => n.scrollWidth <= n.clientWidth + 1));
  await page.locator("#toast").waitFor({ state: "hidden" });
  await page.screenshot({ path: join(out, "single-turn-comparison.png") });
  const reviewAudit = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  assert.deepEqual(
    reviewAudit.violations.map((v) => [v.id, v.nodes[0]?.failureSummary]),
    [],
  );
  await dialog.getByRole("button", { name: "定位第 2 处结果线索" }).click();
  await quote.locator("mark").waitFor();
  assert.equal(await quote.locator("mark").textContent(), "二期项目延期");
  await button("返回问答").click();
  await spans.click();
  await button("用原引用写一句").click();
  assert.equal(await paste.inputValue(), "");
  assert.deepEqual(await checkedTurns(), ["小林"]);
  await button("关闭并清空").click();
  await pairs.first().click();
  await dialog.getByText("按发言顺序对照", { exact: true }).waitFor();
  const sourceCards = dialog.locator(".contrast-card");
  assert.equal(await sourceCards.count(), 2);
  assert.match(await sourceCards.first().innerText(), /未引用 · 背景/);
  assert.match(await sourceCards.last().innerText(), /原引用/);
  assert.deepEqual(
    await sourceCards.locator(".flow-text").allTextContents(),
    sources.slice(0, 2),
  );
  assert.deepEqual(await sourceCards.locator("mark").allTextContents(), [
    Array.from(sources[0]).slice(6, 12).join(""),
    cases[1].quote,
  ]);
  noRejectedWording(await page.locator("body").innerHTML());
  assert(await dialog.evaluate((n) => n.scrollWidth <= n.clientWidth + 1));
  await page.locator("#toast").waitFor({ state: "hidden" });
  await page.screenshot({ path: join(out, "evidence-comparison-narrow.png") });
  const contrastAudit = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  assert.deepEqual(
    contrastAudit.violations.map((v) => [v.id, v.nodes[0]?.failureSummary]),
    [],
  );
  await button("用原引用写一句").click();
  assert.equal(await paste.inputValue(), "");
  assert.deepEqual(await checkedTurns(), ["小陈"]);
  await button("关闭并清空").click();
  await page.setViewportSize({ width: 1280, height: 840 });
  await pairs.last().click();
  await dialog.getByText("第 1 条回答", { exact: true }).waitFor();
  noRejectedWording(await page.locator("body").innerHTML());
  assert.match(await dialog.innerText(), /试点门店可以申请延期/);
  assert.deepEqual(await sourceCards.locator(".flow-text").allTextContents(), [
    sources[0],
    sources[2],
  ]);
  assert.deepEqual(await sourceCards.last().locator("mark").allTextContents(), [
    cases[2].quote,
  ]);
  const bounds = await sourceCards.evaluateAll((nodes) =>
    nodes.map((n) => Math.round(n.getBoundingClientRect().top)),
  );
  assert.equal(bounds[0], bounds[1]);
  await page.screenshot({ path: join(out, "evidence-comparison-wide.png") });
  const between = dialog.getByRole("button", {
    name: "查看中间 1 段发言",
    exact: true,
  });
  assert.equal(await between.getAttribute("aria-expanded"), "false");
  assert(!(await dialog.innerText()).includes(sources[1]));
  await between.click();
  assert.equal(
    await dialog.locator(".between-line .flow-text").textContent(),
    sources[1],
  );
  assert.equal(await sourceCards.count(), 2);
  assert.equal(await dialog.locator(".between-line button").count(), 0);
  assert.equal(
    await dialog
      .getByRole("button", { name: "收起中间发言" })
      .getAttribute("aria-expanded"),
    "true",
  );
  noRejectedWording(await dialog.innerHTML());
  await page.screenshot({ path: join(out, "between-turns-wide.png") });
  await button("核对本句副本").click();
  assert.equal(await paste.inputValue(), result.items[0].text);
  assert.deepEqual(await checkedTurns(), ["小徐"]);
  await button("关闭并清空").click();
  assert.deepEqual(compareCalls, []);
  page.off("request", watchCompare);
  await page.setViewportSize({ width: 360, height: 790 });
  summary.comparison = true;
  assert(
    await restored.evaluate((node) => node.scrollWidth <= node.clientWidth + 1),
  );
  for (const [index, entry] of cases.entries()) {
    assert((await restored.innerText()).includes(entry.detail));
    const locate = restored.getByRole("button", {
      name: "核对原话中的" + entry.label,
    });
    assert.equal(await locate.getAttribute("data-ref"), "t" + (index + 1));
    await locate.click();
    await quote.locator("mark").waitFor();
    assert.equal(await quote.innerText(), sources[index]);
    assert.deepEqual(await quote.locator("mark").allTextContents(), [
      entry.quote,
    ]);
    noRejectedWording(await page.locator("body").innerHTML());
    if (index === 0) {
      await page.locator("#toast").waitFor({ state: "hidden" });
      await page.screenshot({ path: join(out, "semantic-cause-mobile.png") });
    }
    await button("返回问答").click();
  }
  await restored.getByRole("button", { name: /对照发言.*未引用/ }).click();
  await verifyText.click();
  assert.equal(await evidencePicks.nth(0).isChecked(), false);
  assert.equal(await evidencePicks.nth(2).isChecked(), true);
  await dialog.getByText(/当前查看的发言没有被这句话引用/).waitFor();
  await button("关闭并清空").click();
  await button("返回问答").click();
  summary.contextIsNotCitation = true;
  await restored.getByRole("button", { name: "复制回答" }).click();
  const clip = await page.evaluate(
    () => document.documentElement.dataset.copied,
  );
  assert(clip.includes(scope.reason) && clip.includes(result.items[0].text));
  assert(!clip.includes(sources[1]));
  noRejectedWording(clip);
  assert.equal(summary.confirmed, 3);
  assert.equal(calls, 3);
  summary.semanticSpanFixture = true;

  {
    // Long, non-adjacent references can straddle a correction. Show intervening
    // remarks only on demand. Never promote one to a citation or a checked item.
    const interposed = [
      "这次先安排两家门店试跑。",
      "那就确定所有门店都能申请了？",
      "先等等，西区还没确认。",
      "更正一下，西区本月不能申请。",
      "我会把区域名单发给设备组。",
    ];
    const speakers = ["小林", "小陈", "小徐", "小林", "小陈"];
    const middle = interposed.map((text, i) => ({
      ...doc.turns[1],
      id: "t" + (i + 2),
      text,
      speaker: speakers[i],
    }));
    const expandedDoc = {
      ...doc,
      turns: [
        { ...doc.turns[0], text: "试点反馈不错，建议所有门店都开放延期申请。" },
        ...middle,
        { ...doc.turns[2], id: "t7" },
      ],
    };
    const list = {
      ...result,
      scanned_turns: 7,
      total_turns: 7,
      withheld: [{ ...subject, refs: ["t1", "t7"], source_span: undefined }],
      claim_advice: [],
    };
    const fixture = { ...job, job_id: "between", result: list };
    async function openView(data) {
      await page.route(
        endpoint,
        (r) => r.fulfill({ json: { ...data, recent_jobs: [fixture] } }),
        { times: 1 },
      );
      await page.reload();
      await button("打开会议助手").click();
      await page
        .locator("#ans-between")
        .getByRole("button", { name: "同屏对照 2 段发言" })
        .click();
      await dialog.getByText("按发言顺序对照", { exact: true }).waitFor();
    }
    await openView(expandedDoc);
    page.on("request", watchCompare);
    assert.equal(await dialog.locator(".between-line").count(), 0);
    const middleControl = dialog.getByRole("button", {
      name: "查看中间 5 段发言",
    });
    await middleControl.click();
    const lines = dialog.locator(".between-line .flow-text");
    assert.deepEqual(await lines.allTextContents(), interposed.slice(0, 3));
    const region = dialog.getByRole("region", { name: /之间的未引用发言/ });
    assert.equal(await region.getByRole("checkbox").count(), 0);
    const next = region.getByRole("button", { name: /下一组/ });
    const prev = region.getByRole("button", { name: /上一组/ });
    assert(await prev.isDisabled());
    await next.click();
    assert.deepEqual(await lines.allTextContents(), interposed.slice(3));
    assert(await next.isDisabled());
    assert(await dialog.evaluate((n) => n.scrollWidth <= n.clientWidth + 1));
    noRejectedWording(await dialog.innerHTML());
    await region.scrollIntoViewIfNeeded();
    await page.screenshot({ path: join(out, "between-turns-mobile.png") });
    await prev.click();
    await dialog.getByRole("button", { name: "收起中间发言" }).click();
    assert.equal(await lines.count(), 0);
    await middleControl.click();
    assert.deepEqual(await lines.allTextContents(), interposed.slice(0, 3));
    await next.click();
    const audit = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
      .analyze();
    assert.deepEqual(
      audit.violations.map((x) => [x.id, x.nodes[0]?.failureSummary]),
      [],
    );
    await button("用原引用写一句").click();
    assert.equal(await paste.inputValue(), "");
    assert.deepEqual(await checkedTurns(), ["小林", "小徐"]);
    await button("关闭并清空").click();
    assert.deepEqual(compareCalls, []);
    page.off("request", watchCompare);
    // Same two displayed anchors. A boundary inside the gap forbids
    // showing another document's words as the missing part of this file.
    await openView({
      ...expandedDoc,
      parts: [doc.parts[0], { ...doc.parts[0], name: "另一文件" }],
      turns: expandedDoc.turns.map((t, i) => (i === 3 ? { ...t, part: 1 } : t)),
    });
    assert.equal(await dialog.locator(".between-switch").count(), 0);
    await dialog.getByRole("button", { name: "返回", exact: true }).click();
    summary.contextPage = true;
  }

  {
    // A yes/no answer can be useless in isolation. The neighbouring
    // question may be displayed but must never be preselected for review.
    const q = "所以所有门店从今天开始都能申请延期吗？";
    const a = "不，只开放试点门店，其他门店还在等通知。";
    const passage = "其他门店还在等通知。";
    const nearby = doc.turns.map((v, i) => ({
      ...v,
      text: [q, a, "好的，我来同步。"][i],
    }));
    const pending = {
      ...result,
      items: [{ text: passage, refs: ["t2"] }],
      withheld: [
        {
          section: "items",
          issue: "question",
          reason: "这里引用的是一条提问。",
          refs: ["t1"],
          text: result.withheld[0].text,
        },
      ],
      claim_advice: [
        {
          section: "items",
          position: 1,
          issue: "exchange_position",
          reason: "请核对试点范围。",
          refs: ["t2"],
          review_evidence: [
            {
              ref: "t2",
              kind: "anchor",
              start: a.indexOf(passage),
              end: a.length,
              cited: true,
            },
          ],
        },
      ],
    };
    const box = page.locator("#ans-adjacent");
    const earlier = box.getByRole("button", {
      name: "回看前一问",
      exact: true,
    });
    const later = box.getByRole("button", {
      name: "回看紧接的发言",
      exact: true,
    });
    async function adjacent(turns, data = pending) {
      await page.route(
        endpoint,
        (r) =>
          r.fulfill({
            json: {
              ...doc,
              turns,
              parts: [doc.parts[0], { ...doc.parts[0], name: "备忘" }],
              recent_jobs: [{ ...job, job_id: "adjacent", result: data }],
            },
          }),
        { times: 1 },
      );
      await page.reload();
      await button("打开会议助手").click();
      await box.waitFor();
      const cautions = box.locator("details.claim-cautions");
      if (!(await cautions.evaluate((e) => e.open))) {
        await cautions.locator("summary").click();
      }
    }
    await adjacent(nearby);
    page.on("request", watchCompare);
    await earlier.click();
    await dialog.getByText("核对问题与相邻发言", { exact: true }).waitFor();
    assert.deepEqual(
      await dialog.locator(".contrast-card .flow-text").allTextContents(),
      [q, a],
    );
    assert.equal(
      await dialog.locator(".background-turn .flow-text").textContent(),
      q,
    );
    assert.equal(
      await dialog.locator(".contrast-card mark").textContent(),
      passage,
    );
    noRejectedWording(await dialog.innerHTML());
    assert(await dialog.evaluate((d) => d.scrollWidth <= d.clientWidth));
    await page.locator("#toast").waitFor({ state: "hidden" });
    await page.screenshot({ path: join(out, "adjacent-question-mobile.png") });
    const audit = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
      .analyze();
    assert.deepEqual(
      audit.violations.map((v) => [v.id, v.nodes[0]?.failureSummary]),
      [],
    );
    await button("核对本句副本").click();
    assert.equal(await paste.inputValue(), passage);
    assert.deepEqual(await checkedTurns(), ["小陈"]);
    await button("关闭并清空").click();
    await page.setViewportSize({ width: 1190, height: 850 });
    await later.click();
    assert.equal(
      await dialog.locator(".background-turn .flow-text").textContent(),
      a,
    );
    noRejectedWording(await dialog.innerHTML());
    await page.screenshot({ path: join(out, "adjacent-reply-wide.png") });
    await button("用原引用写一句").click();
    assert.equal(await paste.inputValue(), "");
    assert.deepEqual(await checkedTurns(), ["小林"]);
    await button("关闭并清空").click();
    assert.deepEqual(compareCalls, []);
    page.off("request", watchCompare);
    await page.setViewportSize({ width: 360, height: 790 });
    for (const turns of [
      nearby.map((v, i) => (i ? { ...v, part: 1 } : v)),
      nearby.map((v, i) => (i === 0 ? { ...v, speaker: "小陈" } : v)),
      nearby.map((v, i) => (i === 0 ? { ...v, text: "试点范围待定。" } : v)),
      nearby.map((v, i) => (i === 1 ? { ...v, text: "你说哪几家？" } : v)),
      nearby.map((v, i) => (i === 1 ? { ...v, text: "很长".repeat(501) } : v)),
    ]) {
      await adjacent(turns);
      assert.equal(await earlier.count(), 0);
      assert.equal(await later.count(), 0);
    }
    const ignored = {
      ...pending,
      withheld: [{ ...pending.withheld[0], issue: "revision" }],
      claim_advice: [
        {
          ...pending.claim_advice[0],
          review_evidence: [
            { ref: "t2", start: 0, end: 999, kind: "anchor", cited: true },
          ],
        },
      ],
    };
    await adjacent(nearby, ignored);
    assert.equal(await earlier.count(), 0);
    assert.equal(await later.count(), 0);
    summary.adjacentQuestion = true;
  }

  {
    const retained = {
      ...result,
      claim_checks: {
        attempts: 0,
        local_model: false,
        not_scored: 0,
        failed: false,
      },
      withheld: [],
      claim_advice: [],
      items: [
        {
          text: "原料价格上涨导致二期项目延期，设备组负责与供应商确认到货时间，安装流程也需要调整。",
          refs: ["t2", "t1"],
        },
      ],
    };
    const block = page.locator("#ans-fragments .answer-source");
    const switches = block.locator(".quote-pick");
    async function mount(saved) {
      await page.route(
        endpoint,
        (r) =>
          r.fulfill({
            json: {
              ...doc,
              ...saved,
              recent_jobs: [{ ...job, job_id: "fragments", result: retained }],
            },
          }),
        { times: 1 },
      );
      await page.reload();
      await button("打开会议助手").click();
      await block.locator("summary").first().click();
    }
    await mount({});
    await switches.first().waitFor();
    page.on("request", watchCompare);
    assert.equal(await switches.count(), 3);
    assert.deepEqual(await block.locator("blockquote p").allTextContents(), [
      sources[1],
      sources[0],
    ]);
    await switches.first().click();
    assert.equal(
      await block.locator("blockquote mark").textContent(),
      cases[0].quote,
    );
    await block
      .getByRole("button", { name: "定位第 2 份引用中的相同字词" })
      .click();
    assert(
      await block
        .locator("blockquote mark")
        .evaluate((e) => document.activeElement === e),
    );
    await switches.nth(1).click();
    assert.equal(
      await block.locator("blockquote mark").textContent(),
      cases[1].quote,
    );
    assert.equal(await block.locator('[aria-pressed="true"]').count(), 1);
    assert(await block.evaluate((e) => e.scrollWidth <= e.clientWidth));
    await page.locator("#toast").waitFor({ state: "hidden" });
    await block.locator(".quote-index").scrollIntoViewIfNeeded();
    await page.screenshot({ path: join(out, "fragments-mobile.png") });
    const proofAudit = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
      .analyze();
    assert.deepEqual(
      proofAudit.violations.map((x) => [x.id, x.nodes[0]?.failureSummary]),
      [],
    );
    await page.setViewportSize({ width: 1260, height: 875 });
    await switches.first().click();
    assert.equal(await block.locator("blockquote mark").count(), 1);
    await page.screenshot({ path: join(out, "fragments-wide.png") });
    await switches.last().click();
    assert.equal(await block.locator("mark").count(), 0);
    assert.match(await block.getByRole("status").innerText(), /同义改写/);
    await switches.last().click();
    assert.equal(await block.locator('[aria-pressed="true"]').count(), 0);
    noRejectedWording(await block.innerHTML());
    assert.deepEqual(compareCalls, []);
    const more = block.locator(".more-quotes");
    await more.locator("summary").click();
    await more.getByText(/没有发现连续五字/).waitFor();
    await page.setViewportSize({ width: 360, height: 790 });
    page.off("request", watchCompare);
    await mount({
      turns: doc.turns.map((t, i) =>
        i === 2
          ? { ...t, text: "🧭交接后，安装流程也需要调整，等设备组补充。" }
          : t,
      ),
    });
    page.on("request", watchCompare);
    await more.locator("summary").click();
    const openCandidate = more.getByRole("button", { name: /对照这一段/ });
    await openCandidate.waitFor();
    assert.equal(await more.locator("mark").innerText(), "安装流程也需要调整");
    assert.equal(await more.getByText("未引用", { exact: true }).count(), 1);
    assert(await block.evaluate((e) => e.scrollWidth <= e.clientWidth + 1));
    await page.locator("#toast").waitFor({ state: "hidden" });
    await more.scrollIntoViewIfNeeded();
    await page.screenshot({ path: join(out, "other-source-mobile.png") });
    await openCandidate.click();
    await dialog.getByText(/当前查看的发言没有被这句话引用/).waitFor();
    assert.deepEqual(await checkedTurns(), ["小林", "小陈"]);
    const highlighted = dialog.locator(".evidence-pick.located input");
    assert.equal(await highlighted.isChecked(), false);
    assert.equal(await paste.inputValue(), retained.items[0].text);
    await highlighted.check();
    assert.deepEqual(await checkedTurns(), ["小林", "小陈", "小徐"]);
    await dialog.getByText("临时调整 · 加入 1 段").click();
    await dialog.locator(".source-diff").getByText(/小徐/).waitFor();
    await dialog.getByText("临时调整 · 加入 1 段").click();
    assert.deepEqual(compareCalls, []);
    page.off("request", watchCompare);
    const posted = [];
    const captureReview = (req) => {
      if (req.url().endsWith("/review-sentence"))
        posted.push(req.postDataJSON());
      if (/\/(?:assist|rewrite)$/.test(req.url()))
        throw Error("unexpected external request");
    };
    page.on("request", captureReview);
    const referenceButton = button("与本句原引用对照");
    const restoreButton = button("还原本句引用");
    const switched = dialog.getByRole("group", { name: "按引用查看核对结果" });
    async function replyToReview(route) {
      const body = route.request().postDataJSON();
      const added = body.refs.includes("t3");
      await route.fulfill({
        json: {
          read_only: true,
          requests: 0,
          refs: body.refs,
          content_revision: doc.content_revision,
          context_count: 1,
          strict_evidence: body.strict_evidence,
          state: added ? "unconfirmed" : "check",
          reason: added
            ? "请对照本次新增的发言。"
            : "请检查原引用能否单独支持这句话。",
        },
      });
    }
    await page.route("**/review-sentence", replyToReview, { times: 2 });
    await button("核对这一句").click();
    await referenceButton.waitFor();
    await dialog.getByText(/引用已调整。未见冲突不代表证据充分/).waitFor();
    assert.equal(posted.length, 1);
    await referenceButton.press("Enter");
    await dialog.getByText("引用不同，核对结果不同").waitFor();
    assert.equal(posted.length, 2);
    assert.deepEqual(
      posted.map((p) => p.refs),
      [
        ["t1", "t2", "t3"],
        ["t1", "t2"],
      ],
    );
    assert.equal(posted[0].text, retained.items[0].text);
    assert.equal(posted[0].strict_evidence, posted[1].strict_evidence);
    assert.deepEqual({ ...posted[0], refs: posted[1].refs }, posted[1]);
    assert.equal(
      await switched
        .locator("[aria-pressed=true]")
        .evaluate((e) => document.activeElement === e),
      true,
    );
    await dialog.getByText("请检查原引用能否单独支持这句话。").waitFor();
    await switched.getByRole("button", { name: /当前勾选/ }).click();
    await dialog.getByText("请对照本次新增的发言。").waitFor();
    await dialog.getByText("原引用仍有疑点").waitFor();
    assert.match(
      await dialog.locator(".source-caution").innerText(),
      /请检查原引用能否单独支持这句话。/,
    );
    await dialog.getByText(/查看这组依据 · 3 段/).click();
    await dialog.locator(".sentence-outcome").getByText("本次加入").waitFor();
    assert.deepEqual(await checkedTurns(), ["小林", "小陈", "小徐"]);
    assert.equal(posted.length, 2);
    assert(await dialog.evaluate((e) => e.scrollWidth <= e.clientWidth + 1));
    await switched.scrollIntoViewIfNeeded();
    await page.screenshot({ path: join(out, "changed-sources-mobile.png") });
    await restoreButton.press("Enter");
    assert.equal(await dialog.locator(".source-caution").count(), 0);
    assert.equal(await switched.count(), 0);
    assert.deepEqual(await checkedTurns(), ["小林", "小陈"]);
    const firstPicker = dialog.locator(".evidence-pick input").first();
    await firstPicker.uncheck();
    await dialog.getByText("临时调整 · 取消 1 段").waitFor();
    await paste.fill("交接后请再核对安装流程，原话仍需确认。");
    await restoreButton.click();
    assert.equal(
      await paste.inputValue(),
      "交接后请再核对安装流程，原话仍需确认。",
    );
    assert.deepEqual(await checkedTurns(), ["小林", "小陈"]);
    assert.equal(posted.length, 2);
    await firstPicker.uncheck();
    await page.route("**/review-sentence", replyToReview, { times: 1 });
    await button("核对这一句").click();
    await referenceButton.waitFor();
    await page.route(
      "**/review-sentence",
      (r) => r.fulfill({ status: 409, json: { code: "conflict" } }),
      { times: 1 },
    );
    await referenceButton.click();
    await dialog.getByText(/上下文已变化，请重新打开核对窗口/).waitFor();
    assert.equal(await switched.count(), 0);
    assert.equal(posted.length, 4);
    assert.deepEqual(
      posted.slice(2).map((p) => p.refs),
      [["t2"], ["t1", "t2"]],
    );
    page.off("request", captureReview);
    page.on("request", watchCompare);
    summary.citationChange = true;
    await button("关闭并清空").click();
    await openCandidate.click();
    assert.deepEqual(await checkedTurns(), ["小林", "小陈"]);
    await button("关闭并清空").click();
    assert.deepEqual(compareCalls, []);
    page.off("request", watchCompare);
    summary.outsideReference = true;
    // A complete round trip against the read-only local API (no response
    // stubs). Changing citations is the only changed request field.
    await mount({});
    await block.getByRole("button", { name: "带入本句核对" }).click();
    assert.equal(await restoreButton.count(), 0);
    await dialog.getByLabel("扩大检查范围").check();
    await dialog.locator(".evidence-pick input").nth(2).check();
    page.on("request", captureReview);
    const observed = page.waitForResponse((r) =>
      r.url().endsWith("/review-sentence"),
    );
    await button("核对这一句").click();
    const real = await (await observed).json();
    assert(real.read_only && real.strict_evidence && real.requests === 0);
    await referenceButton.waitFor();
    const again = page.waitForResponse((r) =>
      r.url().endsWith("/review-sentence"),
    );
    await referenceButton.click();
    const baseline = await (await again).json();
    assert(
      baseline.read_only && baseline.strict_evidence && baseline.requests === 0,
    );
    await switched.waitFor();
    assert.deepEqual(
      posted.slice(-2).map((p) => p.refs),
      [
        ["t1", "t2", "t3"],
        ["t1", "t2"],
      ],
    );
    assert.equal(posted.length, 6);
    assert.deepEqual({ ...posted[4], refs: posted[5].refs }, posted[5]);
    await paste.fill("手动更新句子后清除两种对照结果。");
    assert.equal(await switched.count(), 0);
    assert.equal(await dialog.locator(".sentence-outcome").innerText(), "");
    await button("关闭并清空").click();
    page.off("request", captureReview);
    summary.realComparison = true;

    await mount({
      turns: doc.turns.map((t, i) =>
        i === 2
          ? {
              ...t,
              speaker: doc.turns[0].speaker,
              text: "安装完毕以后，流程得重新调整。",
            }
          : t,
      ),
    });
    page.on("request", watchCompare);
    await more.locator("summary").click();
    await more.getByText(/同名发言 · 仅短词相似/).waitFor();
    assert.equal(await more.locator("mark").textContent(), "安装");
    assert.equal(await more.getByRole("button").count(), 1);
    assert(await block.evaluate((e) => e.scrollWidth <= e.clientWidth + 1));
    assert.deepEqual(compareCalls, []);
    page.off("request", watchCompare);
    summary.shortContext = true;
    await mount({
      parts: [doc.parts[0], { ...doc.parts[0], name: "另一个文件" }],
      turns: doc.turns.map((t, i) => (i === 1 ? { ...t, part: 1 } : t)),
    });
    assert.equal(await switches.count(), 0);
    assert.equal(await more.count(), 0);
    await page.setViewportSize({ width: 360, height: 790 });
    summary.byPhrase = true;
  }

  {
    // Partial answers expose a *separate* source-only supplement for each
    // eligible omission. A context pointer, revision or neighbouring note
    // is never allowed to populate it.
    const mixResult = {
      ...result,
      claim_checks: {
        attempts: 0,
        local_model: false,
        not_scored: 0,
        failed: false,
      },
      withheld: [
        ...result.withheld,
        { ...subject, issue: "revision", refs: ["t1"] },
        {
          ...cause,
          review_evidence: [
            { ref: "t1", start: 1, end: 5, kind: "context", cited: false },
          ],
        },
      ],
    };
    const mixedJob = { ...job, job_id: "supplement", result: mixResult };
    // Attach a source location to an otherwise identical transcript.
    // The parser is tested separately; this fixture exercises presentation
    // of evidence after a refreshed chat, including multi-file coordinates.
    const mixedDoc = {
      ...doc,
      parts: [
        doc.parts[0],
        { ...doc.parts[0], name: "不应复制的文件名称.docx" },
      ],
      turns: doc.turns.map((t, i) =>
        i === 1
          ? { ...t, part: 1, word: { paragraph: 12 }, source_line: null }
          : i === 0
            ? { ...t, source_line: 20 }
            : t,
      ),
      recent_jobs: [mixedJob],
    };
    await page.route(endpoint, (r) => r.fulfill({ json: mixedDoc }), {
      times: 1,
    });
    await page.reload();
    await button("打开会议助手").click();
    const mixed = page.locator("#ans-supplement");
    await mixed.waitFor();
    await page.setViewportSize({ width: 360, height: 810 });
    const summaries = mixed.locator(".omitted-sources");
    assert.equal(await summaries.count(), 2);
    const supplemental = summaries.nth(1);
    const opening = supplemental.getByText("补查第 2 处撤下内容 · 1 段原话", {
      exact: true,
    });
    const used = [];
    const onSourceOnly = (r) => {
      if (r.url().endsWith("/review-sentence")) used.push(r.postDataJSON());
    };
    page.on("request", onSourceOnly);
    await opening.click();
    const spare = supplemental.getByLabel("第 1 条核对副本");
    await spare.waitFor();
    assert.equal(await spare.inputValue(), "");
    assert(await spare.evaluate((n) => n.readOnly));
    const viewText = await supplemental.innerText();
    assert(viewText.includes(sources[1]));
    assert.match(viewText, /文件 2 · 第 2 段 · 小陈 · Word 第 12 段/);
    assert(!viewText.includes(sources[0]) && !viewText.includes(sources[2]));
    noRejectedWording(await mixed.innerHTML());
    const pickExtra = supplemental.getByRole("checkbox", {
      name: "加入第 1 条",
    });
    assert(await pickExtra.isDisabled());
    await supplemental.evaluate((x) =>
      x.scrollIntoView({ block: "start", behavior: "instant" }),
    );
    await page.screenshot({ path: join(out, "supplement-source-mobile.png") });
    await supplemental
      .getByRole("button", { name: "第 1 条摘用第 2 段原话" })
      .click();
    assert.equal(await spare.inputValue(), sources[1]);
    assert.equal(used.length, 0);
    await supplemental.getByRole("button", { name: "重新核对第 1 条" }).click();
    await pickExtra.check();
    assert.equal(used.length, 1);
    assert.deepEqual(used[0].refs, ["t2"]);
    assert.equal(used[0].strict_evidence, true);
    await supplemental.getByRole("button", { name: "预览所选" }).click();
    const extraText = await supplemental.getByLabel("复制前预览").inputValue();
    assert.match(extraText, /补查不会改动原回答/);
    assert.match(extraText, /文件 2 · 第 2 段 · Word 第 12 段/);
    assert.doesNotMatch(extraText, /不应复制的文件名称/);
    assert(
      extraText.includes(sources[1]) &&
        !extraText.includes(result.items[0].text),
    );
    noRejectedWording(extraText);
    await page.evaluate(() =>
      Object.defineProperty(navigator, "clipboard", {
        configurable: true,
        value: {
          writeText: async (v) => {
            document.documentElement.dataset.copied = v;
          },
        },
      }),
    );
    await supplemental.getByRole("button", { name: "复制所选摘录" }).click();
    assert.equal(
      await page.evaluate(() => document.documentElement.dataset.copied),
      extraText,
    );
    await mixed.getByRole("button", { name: "复制回答", exact: true }).click();
    const originalCopy = await page.evaluate(
      () => document.documentElement.dataset.copied,
    );
    assert(
      originalCopy.includes(result.items[0].text) &&
        !originalCopy.includes(sources[1]),
    );
    noRejectedWording(originalCopy);
    assert(
      await supplemental.evaluate(
        (node) => node.scrollWidth <= node.clientWidth + 1,
      ),
    );
    await page.locator("#toast").waitFor({ state: "hidden" });
    await supplemental.scrollIntoViewIfNeeded();
    await page.screenshot({ path: join(out, "supplement-quote-mobile.png") });
    const auditExtra = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
      .analyze();
    assert.deepEqual(
      auditExtra.violations.map((x) => [x.id, x.nodes[0]?.failureSummary]),
      [],
    );
    await opening.click();
    await spare.waitFor({ state: "detached" });
    await opening.click();
    assert.equal(await spare.inputValue(), "");
    assert.equal(await supplemental.getByLabel("复制前预览").count(), 0);
    await page.route(
      "**/review-sentence",
      (r) => r.fulfill({ status: 409, json: { code: "conflict" } }),
      { times: 1 },
    );
    await supplemental
      .getByRole("button", { name: "第 1 条摘用第 2 段原话" })
      .click();
    await supplemental.getByRole("button", { name: "重新核对第 1 条" }).click();
    await mixed.getByText("来源已变化，请刷新后重新查看。").waitFor();
    assert.equal(await summaries.count(), 1);
    assert.equal(await opening.count(), 0);
    assert.equal(
      await supplemental.locator("input,textarea,button").count(),
      0,
    );
    page.off("request", onSourceOnly);
    assert.equal(used.length, 2);
    assert.equal(summary.confirmed, 3);
    summary.omissionsIsolated = true;
    await page.setViewportSize({ width: 360, height: 790 });
  }
  // An ordinary one-item answer with no numeric recovery still needs a
  // route to the excerpt. Background turns must never be offered as sources.
  const single = {
    ...result,
    withheld: [],
    claim_checks: {
      attempts: 0,
      local_model: false,
      not_scored: 0,
      failed: false,
    },
  };
  const singleJob = { ...job, job_id: "one-quote", result: single };
  await page.route(
    endpoint,
    (r) => r.fulfill({ json: { ...doc, recent_jobs: [singleJob] } }),
    { times: 1 },
  );
  await page.reload();
  await button("打开会议助手").click();
  const oneAnswer = page.locator("#ans-one-quote");
  await oneAnswer.waitFor();
  await page.evaluate(() =>
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: {
        writeText: async (v) => {
          document.documentElement.dataset.copied = v;
        },
      },
    }),
  );
  const lookups = [];
  const inspectReply = (q) => {
    if (q.url().endsWith("/review-sentence")) lookups.push(q.postDataJSON());
  };
  page.on("request", inspectReply);
  const oneSummary = oneAnswer.getByText("严格复核并整理摘录", { exact: true });
  await oneSummary.click();
  await oneAnswer.getByRole("button", { name: "开始逐条核对" }).click();
  await oneAnswer.getByText(/已核对 1 \/ 1 条/).waitFor();
  await oneAnswer.getByText("整理核对稿", { exact: true }).click();
  await oneAnswer.getByText("引用的原话 · 1 段", { exact: true }).click();
  const extract = oneAnswer.getByRole("button", { name: /摘用第 .* 段原话/ });
  assert.equal(await extract.count(), 1);
  await extract.click();
  assert.equal(lookups.length, 1);
  assert.equal(
    await oneAnswer.getByLabel("第 1 条核对副本").inputValue(),
    sources[2],
  );
  await oneAnswer.getByRole("button", { name: "重新核对第 1 条" }).click();
  await oneAnswer
    .getByRole("checkbox", { name: "加入第 1 条" })
    .check({ timeout: 5000 });
  assert.deepEqual(
    lookups.map((x) => x.refs),
    [["t3"], ["t3"]],
  );
  assert(lookups.every((v) => v.strict_evidence));
  await oneAnswer.getByRole("button", { name: "预览所选" }).click();
  const oneOutput = await oneAnswer.getByLabel("复制前预览").inputValue();
  assert(oneOutput.includes("摘用原话 · 小徐「" + sources[2] + "」"));
  assert(oneOutput.includes("第 3 段") && !oneOutput.includes("第 1 段"));
  assert(!oneOutput.includes(sources[0]));
  assert(await oneAnswer.evaluate((n) => n.scrollWidth <= n.clientWidth + 1));
  await oneAnswer.getByLabel("复制前预览").scrollIntoViewIfNeeded();
  await page.screenshot({ path: join(out, "single-excerpt.png") });
  await oneSummary.click();
  await oneAnswer.locator(".review-excerpt").waitFor({ state: "detached" });
  assert.equal(await oneAnswer.locator("textarea").count(), 0);
  page.off("request", inspectReply);
  await oneAnswer.getByRole("button", { name: "复制回答" }).click();
  const initialWording = await page.evaluate(
    () => document.documentElement.dataset.copied,
  );
  assert(initialWording.includes(result.items[0].text));
  assert(!initialWording.includes("摘用原话"));
  summary.singleQuote = true;

  // A fully withheld response can lead only to an exact original quote.
  // The note contains deliberately bogus text and a separate context pointer.
  const removed = {
    ...single,
    claim_advice: [],
    items: [],
    total: 0,
    insufficient: true,
    withheld: [result.withheld[1]],
  };
  const refused = { ...job, job_id: "held-only", result: removed };
  await page.route(
    endpoint,
    (r) => r.fulfill({ json: { ...doc, recent_jobs: [refused] } }),
    { times: 1 },
  );
  await page.reload();
  await button("打开会议助手").click();
  const blank = page.locator("#ans-held-only");
  await blank.waitFor();
  noRejectedWording(await blank.innerHTML());
  const grab = blank.locator(".review-excerpt");
  const summaryAction = grab.getByText(/从原话重新整理/);
  await summaryAction.click();
  await grab.getByLabel("第 1 条核对副本").waitFor();
  assert.equal(
    await blank.getByRole("button", { name: "复制回答" }).count(),
    0,
  );
  assert(!(await grab.innerText()).includes(sources[0]));
  assert((await grab.innerText()).includes(sources[1]));
  assert.doesNotMatch(await grab.innerText(), /第 2 段 · 小陈 · 第 2 段/);
  const quotePreview = grab.getByLabel("第 1 条核对副本");
  assert.equal(await quotePreview.inputValue(), "");
  assert(await quotePreview.evaluate((t) => t.readOnly));
  const recheck = grab.getByRole("button", { name: "重新核对第 1 条" });
  assert(await recheck.isDisabled());
  page.on("request", inspectReply);
  const n = lookups.length;
  await grab.getByRole("button", { name: "第 1 条摘用第 2 段原话" }).click();
  assert.equal(lookups.length, n);
  assert.equal(await quotePreview.inputValue(), sources[1]);
  const include = grab.getByRole("checkbox", { name: "加入第 1 条" });
  assert(await include.isDisabled());
  await recheck.click();
  await include.check({ timeout: 6500 });
  assert.equal(lookups.length, n + 1);
  assert.deepEqual(lookups.at(-1).refs, ["t2"]);
  assert.equal(lookups.at(-1).text, sources[1]);
  assert.equal(lookups.at(-1).strict_evidence, true);
  await grab.getByRole("button", { name: "预览所选" }).click();
  const quoteResult = await grab.getByLabel("复制前预览").inputValue();
  assert.match(quoteResult, /原回答已全部撤下/);
  assert(quoteResult.includes("摘用原话 · 小陈「" + sources[1] + "」"));
  noRejectedWording(quoteResult);
  assert(!quoteResult.includes(sources[0]));
  await page.setViewportSize({ width: 360, height: 810 });
  await grab.getByLabel("复制前预览").scrollIntoViewIfNeeded();
  assert(
    await grab.evaluate((node) => node.scrollWidth <= node.clientWidth + 1),
  );
  await page.screenshot({ path: join(out, "held-quote.png") });
  await grab.getByRole("button", { name: "清空第 1 条摘录" }).click();
  assert.equal(await quotePreview.inputValue(), "");
  assert.equal(await grab.getByLabel("复制前预览").count(), 0);
  assert(await include.isDisabled());
  await summaryAction.click();
  await quotePreview.waitFor({ state: "detached" });
  page.off("request", inspectReply);
  assert.equal(summary.confirmed, 3);
  assert.equal(calls, 3);
  summary.rejectedAnswerKeptHidden = true;
  await page.setViewportSize({ width: 1280, height: 840 });

  const many = {
    title: "多段依据回看演练",
    parts: [
      {
        content: [
          "采购部：供应商已报价。",
          "工程部：试验场仍在筹备。",
          "渠道部：谢谢。采购小组已开始确认到货时间。但具体日期仍需供应商确认。",
          "门店：需要再核对库存。",
          "项目组：下周安排核验。",
          "运营部：对账尚未完成。",
          "技术部：研发小组已经完成产品检验。",
          "财务部：收到结算清单。",
        ].join("\n"),
      },
    ],
  };
  const reviewMany = await ingest("/preview", many);
  const imported = await ingest("", {
    ...many,
    preview_hash: reviewMany.preview_hash,
    idempotency_key: "over-limit-probe",
  });
  await page.setViewportSize({ width: 1280, height: 860 });
  await page.goto(url + "/#/meetings/" + imported.meeting_id);
  await page.getByRole("heading", { name: many.title, exact: true }).waitFor();
  await page.getByLabel("问答方式").selectOption("model");
  await page.getByLabel("输入会议问题").fill("请清点八个来源。");
  await button("发送问题").click();
  await button("确认发送并分析").click();
  const originButton = button("回看 8 段原话");
  await originButton.waitFor();
  assert.equal(summary.confirmed, 4);
  assert(
    !(await page.locator("body").innerText()).includes("不应出现的超限改述"),
  );
  await originButton.click();
  await dialog.getByText("回看未采用回答的来源").waitFor();
  assert.equal(await dialog.locator(".small-card").count(), 8);
  assert.match(
    await dialog.locator(".small-card").first().innerText(),
    /供应商已报价/,
  );
  assert.match(
    await dialog.locator(".small-card").last().innerText(),
    /收到结算清单/,
  );
  await page.setViewportSize({ width: 360, height: 800 });
  assert(
    await dialog.evaluate((node) => node.scrollWidth <= node.clientWidth + 1),
  );
  await page.locator("#toast").waitFor({ state: "hidden" });
  await page.screenshot({ path: join(out, "manual-fallback.png") });
  await button("定位第 8 段原话").click();
  await page
    .locator(".quote-turn.selected")
    .getByText(/收到结算清单/)
    .waitFor();
  await verifyText.click();
  const beforeSearch = await checkedTurns();
  await dialog.getByText("查找更早或更晚的发言", { exact: true }).click();
  const lookup = dialog.getByRole("searchbox", {
    name: "查找同一文件的其他发言",
  });
  const queryLog = [];
  const watchLocal = (request) => {
    if (
      request.url().endsWith("/review-sentence") ||
      request.url().includes("/intelligence")
    )
      queryLog.push(request.method());
  };
  page.on("request", watchLocal);
  const searchResult = dialog.locator(".sentence-match");
  const filterSpeaker = dialog.getByRole("checkbox", { name: "只查完整署名" });
  const longLabel = "𠮷".repeat(100);
  await lookup.fill(longLabel);
  assert.equal(await lookup.inputValue(), longLabel);
  assert.equal(
    findSpeech([{ part: 1, text: "", speaker: longLabel }], 1, longLabel, true)
      .length,
    1,
  );
  await lookup.fill("。");
  await dialog.getByText("1–6 / 8 段", { exact: true }).waitFor();
  assert.equal(await searchResult.count(), 6);
  assert(
    await lookup.evaluate((el) =>
      [{ isComposing: true }, { keyCode: 229 }].every((evt) => {
        const enter = new KeyboardEvent("keydown", {
          key: "Enter",
          bubbles: true,
          cancelable: true,
          ...evt,
        });
        return el.dispatchEvent(enter) && el === document.activeElement;
      }),
    ),
  );
  await lookup.press("Enter");
  assert(
    await searchResult.first().evaluate((el) => el === document.activeElement),
  );
  await dialog.getByRole("button", { name: "发言查找下一页" }).press("Enter");
  await dialog.getByText("7–8 / 8 段", { exact: true }).waitFor();
  assert.deepEqual(
    await searchResult.evaluateAll((rows) => rows.map((v) => v.dataset.ref)),
    ["t7", "t8"],
  );
  assert(
    await searchResult.first().evaluate((e) => e === document.activeElement),
  );
  assert(await dialog.evaluate((e) => e.scrollWidth <= e.clientWidth + 1));
  await dialog.locator(".turn-search-pager").scrollIntoViewIfNeeded();
  await page.screenshot({ path: join(out, "search-page-two.png") });
  await dialog.getByRole("button", { name: "发言查找上一页" }).click();
  assert.equal(await searchResult.first().getAttribute("data-ref"), "t1");
  await dialog.getByRole("button", { name: "只看署名为财务部的发言" }).click();
  assert.equal(await lookup.inputValue(), "财务部");
  assert(await filterSpeaker.isChecked());
  assert.equal(await searchResult.count(), 1);
  assert.equal(await searchResult.first().getAttribute("data-ref"), "t8");
  await lookup.fill("部");
  await dialog.getByText("没有这个署名，请核对全名。").waitFor();
  assert.equal(await searchResult.count(), 0);
  await filterSpeaker.uncheck();
  assert((await searchResult.count()) > 1);
  assert.deepEqual(await checkedTurns(), beforeSearch);
  assert.equal(await paste.inputValue(), "");
  assert.deepEqual(queryLog, []);
  page.off("request", watchLocal);
  await lookup.fill("供应商已报价");
  const early = dialog.locator(".sentence-match");
  assert.equal(await early.count(), 1);
  assert.equal(await early.getAttribute("data-ref"), "t1");
  const queries = [];
  const onReview = (req) => {
    if (req.url().endsWith("/review-sentence"))
      queries.push(req.postDataJSON());
  };
  page.on("request", onReview);
  await early.first().click();
  assert.deepEqual(await checkedTurns(), beforeSearch);
  assert(
    await evidencePicks
      .nth(0)
      .evaluate((e) => document.activeElement === e && !e.checked),
  );
  await evidencePicks.nth(0).check();
  await paste.fill("供应商已报价。");
  assert.deepEqual(queries, []);
  assert(await dialog.evaluate((el) => el.scrollWidth <= el.clientWidth + 1));
  await page.screenshot({ path: join(out, "distant-evidence.png") });
  await inspect.click();
  await dialog.locator(".sentence-outcome .badge").first().waitFor();
  page.off("request", onReview);
  assert.deepEqual(
    queries.map((x) => x.refs),
    [["t1", "t8"]],
  );
  assert(!JSON.stringify(queries).includes("查找更早"));
  await button("关闭并清空").click();
  await verifyText.click();
  await dialog.getByText("查找更早或更晚的发言", { exact: true }).click();
  assert.equal(await lookup.inputValue(), "");
  assert.equal(await paste.inputValue(), "");
  await button("关闭并清空").click();
  summary.distantEvidence = true;
  await page.setViewportSize({ width: 1280, height: 860 });
  await page.reload();
  await button("模型调用记录").click();
  await dialog.getByText("未采用", { exact: true }).waitFor();
  await originButton.click();
  await dialog.getByText("回看未采用回答的来源").waitFor();
  assert(!(await dialog.innerText()).includes("不应出现的超限改述"));
  assert.equal(summary.confirmed, 4);
  assert.equal(calls, 3);
  summary.citationOverflow = true;
  // Source navigation is not a recovered answer. Start with no selected
  // words, and retain a reference to each verified quotation only.
  const repair = dialog.locator(".review-excerpt");
  const unfold = repair.getByText("从原话重新整理 · 8 段", { exact: true });
  page.on("request", onReview);
  const quotedAt = queries.length;
  await unfold.click();
  await repair.getByLabel("第 8 条核对副本").waitFor();
  assert.equal(await repair.locator("textarea").count(), 8);
  assert(
    await repair
      .locator("textarea")
      .evaluateAll((ns) => ns.every((t) => t.readOnly && !t.value)),
  );
  assert.equal(await repair.locator("input:checked").count(), 0);
  await repair.getByText(/查看第 8 段/).click();
  for (const n of [8, 1]) {
    await repair
      .getByRole("button", {
        name: "第 " + n + " 条摘用第 " + n + " 段原话",
        exact: true,
      })
      .click();
    const selected = repair.getByRole("checkbox", {
      name: "加入第 " + n + " 条",
      exact: true,
    });
    assert(await selected.isDisabled());
    await repair
      .getByRole("button", { name: "重新核对第 " + n + " 条", exact: true })
      .click();
    await selected.check({ timeout: 7500 });
  }
  assert.deepEqual(
    queries.slice(quotedAt).map((x) => x.refs),
    [["t8"], ["t1"]],
  );
  assert(queries.slice(quotedAt).every((q) => q.strict_evidence));
  await repair.getByRole("button", { name: "预览所选" }).click();
  const previewOnly = repair.getByLabel("复制前预览");
  const recoveredText = await previewOnly.inputValue();
  assert.match(recoveredText, /模型回答未采用.*不代表已回答问题/);
  assert.match(recoveredText, /供应商已报价.*第 1 段/su);
  assert.match(recoveredText, /收到结算清单.*第 8 段/su);
  assert.doesNotMatch(recoveredText, /超限改述|第 2 段|对账/);
  assert(recoveredText.indexOf("供应商") < recoveredText.indexOf("结算"));
  await page.setViewportSize({ width: 360, height: 810 });
  await previewOnly.scrollIntoViewIfNeeded();
  assert.equal(await dialog.locator(".small-card:visible").count(), 0);
  assert.equal(await button("用所选原话核对一句").count(), 0);
  assert(await button("清空摘录并返回列表").isVisible());
  assert(await dialog.evaluate((n) => n.scrollWidth <= n.clientWidth + 1));
  await page.screenshot({ path: join(out, "refused-quotation.png") });
  await page.keyboard.press("Escape");
  await previewOnly.waitFor({ state: "detached" });
  assert.equal(await repair.locator("textarea").count(), 0);
  await page.setViewportSize({ width: 1280, height: 860 });
  await button("模型调用记录").click();
  await originButton.click();
  await unfold.click();
  await repair.getByLabel("第 8 条核对副本").waitFor();
  assert.equal(await repair.locator("input:checked").count(), 0);
  assert.equal(await previewOnly.count(), 0);
  assert.equal(await repair.getByLabel("第 8 条核对副本").inputValue(), "");
  {
    // One check at a time, over the original words only. Pausing must
    // preserve completed reviews and never preselect text for copying.
    const batch = repair.locator(".quote-batch");
    const atBatch = queries.length;
    await batch.getByText("按署名找原话", { exact: true }).click();
    await batch.getByRole("button", { name: "财务部 · 到第 8 段核对" }).click();
    assert(
      await repair
        .getByRole("button", { name: "第 8 条摘用第 8 段原话", exact: true })
        .isVisible(),
    );
    await repair
      .getByRole("button", { name: "第 8 条摘用第 8 段原话", exact: true })
      .click();
    await batch.getByRole("button", { name: "补入整段原话" }).click();
    await batch.getByText(/已补入 7 段/).waitFor();
    const readings = await repair
      .locator("textarea")
      .evaluateAll((ns) => ns.map((n) => n.value));
    assert.equal(readings.length, 8);
    assert(readings.every((s) => s && !s.includes("超限改述")));
    assert.equal(queries.length, atBatch);
    assert.equal(await repair.locator("input:checked").count(), 0);
    let releaseReview;
    const gateReview = new Promise((resolve) => {
      releaseReview = resolve;
    });
    const waitSecond = (route) =>
      route.request().postDataJSON().refs[0] === "t2"
        ? gateReview.then(() => route.abort())
        : route.continue();
    await page.route("**/review-sentence", waitSecond);
    const secondSeen = page.waitForRequest(
      (r) =>
        r.url().endsWith("/review-sentence") &&
        r.postDataJSON().refs[0] === "t2",
    );
    const doBatch = batch.getByRole("button", { name: "依次严格核对" });
    await doBatch.click();
    await secondSeen;
    await batch.getByRole("button", { name: "停止核对" }).click();
    await batch.getByText(/已停止。已完成/).waitFor();
    await page.unroute("**/review-sentence", waitSecond);
    releaseReview();
    await batch.getByText(/已核对 1 \/ 8/).waitFor();
    assert.deepEqual(
      queries.slice(atBatch).map((x) => x.refs),
      [["t1"], ["t2"]],
    );
    assert.equal(await repair.locator("input:checked").count(), 0);
    await doBatch.click();
    await batch.getByText(/本次核对 7 段/).waitFor({ timeout: 20000 });
    const checked = queries.slice(atBatch);
    assert.deepEqual(
      checked.map((x) => x.refs),
      ["t1", "t2", "t2", "t3", "t4", "t5", "t6", "t7", "t8"].map((k) => [k]),
    );
    assert(
      checked.every(
        (q) =>
          q.strict_evidence === true &&
          q.text === readings[Number(q.refs[0].slice(1)) - 1],
      ),
    );
    assert(await doBatch.isDisabled());
    assert.equal(await repair.locator("input:checked").count(), 0);
    assert(await repair.getByRole("button", { name: "预览所选" }).isDisabled());
    await page.setViewportSize({ width: 360, height: 800 });
    await batch.scrollIntoViewIfNeeded();
    assert(await dialog.evaluate((el) => el.scrollWidth <= el.clientWidth + 1));
    await page.screenshot({ path: join(out, "source-batch-phone.png") });
    await page.setViewportSize({ width: 1280, height: 860 });
    await repair
      .getByRole("button", { name: "撤销第 8 条摘用", exact: true })
      .click();
    assert.equal(await repair.getByLabel("第 8 条核对副本").inputValue(), "");
    assert(
      await repair
        .getByRole("checkbox", { name: "加入第 8 条", exact: true })
        .isDisabled(),
    );
    summary.serialSourceCheck = true;
  }
  await button("清空摘录并返回列表").click();
  await repair.getByLabel("第 8 条核对副本").waitFor({ state: "detached" });
  page.off("request", onReview);
  assert.equal(calls, 3);
  assert.equal(summary.confirmed, 4);
  summary.refusedQuotation = true;
  const selectOriginal = (n) =>
    dialog.getByRole("checkbox", { name: "选第 " + n + " 段", exact: true });
  const ownSentence = button("用所选原话核对一句");
  assert(await ownSentence.isDisabled());
  assert.equal(await dialog.locator(".small-card input:checked").count(), 0);
  const startAt = queries.length;
  page.on("request", onReview);
  for (const k of [8, 1, 7, 3, 2]) await selectOriginal(k).check();
  assert(await selectOriginal(4).isDisabled());
  await selectOriginal(3).uncheck();
  assert(await selectOriginal(4).isEnabled());
  await selectOriginal(7).uncheck();
  await selectOriginal(2).uncheck();
  await ownSentence.click();
  assert.equal(await paste.inputValue(), "");
  assert.deepEqual(await checkedTurns(), ["采购部", "财务部"]);
  assert.equal(queries.length, startAt);
  assert(
    await dialog.getByRole("checkbox", { name: "扩大检查范围" }).isChecked(),
  );
  await paste.fill("供应商已报价，财务部收到结算清单。");
  await inspect.click();
  await dialog.locator(".sentence-outcome .badge").first().waitFor();
  await button("关闭并清空").click();
  page.off("request", onReview);
  assert.equal(queries.length, startAt + 1);
  assert.deepEqual(queries.at(-1).refs, ["t1", "t8"]);
  assert.equal(queries.at(-1).strict_evidence, true);
  assert.equal(summary.confirmed, 4);
  assert.equal(calls, 3);
  assert.doesNotMatch(
    await page.locator(".messages").innerText(),
    /财务部收到结算清单|不应出现的超限改述/,
  );
  summary.manualAfterRefusal = true;
  await page.getByLabel("问答方式").selectOption("model");
  await page.getByLabel("输入会议问题").fill("请帮我查一下新预算。");
  await button("发送问题").click();
  await button("确认发送并分析").click();
  const sourcesAfterError = button("回看 3 段原话");
  await sourcesAfterError.waitFor();
  await sourcesAfterError.click();
  await dialog.getByText(/整份回答未采用/).waitFor();
  const notices = dialog.locator(".small-card");
  assert.equal(await notices.count(), 3);
  assert.match(await notices.first().innerText(), /供应商已报价/);
  assert.match(await notices.last().innerText(), /收到结算清单/);
  assert.doesNotMatch(
    await page.locator("body").innerText(),
    /735188|隐藏的邻项改写/,
  );
  await page.reload();
  await button("模型调用记录").click();
  await sourcesAfterError.click();
  await dialog.getByText(/整份回答未采用/).waitFor();
  assert.equal(summary.confirmed, 5);
  assert.equal(await notices.count(), 3);
  assert(await ownSentence.isDisabled());
  assert.equal(await dialog.locator(".small-card input:checked").count(), 0);
  await selectOriginal(1).check();
  assert(await ownSentence.isEnabled());
  summary.rejectedNumbers = true;
  await dialog
    .getByRole("button", { name: "关闭", exact: true })
    .last()
    .click();
  await page.getByLabel("问答方式").selectOption("model");
  await page.getByLabel("输入会议问题").fill("请分开看检验与预算。");
  await button("发送问题").click();
  await button("确认发送并分析").click();
  const remaining = page.locator(".messages");
  const reduced = remaining.locator(".partial-validation");
  if (!expectPartial) {
    await sourcesAfterError.waitFor();
    assert.equal(summary.confirmed, 6);
    assert.equal(await reduced.count(), 0);
    assert.equal(await remaining.locator(".answer-text").count(), 0);
    await sourcesAfterError.click();
    await dialog.getByText(/整份回答未采用/).waitFor();
    assert.equal(await notices.count(), 3);
    assert.match(await notices.nth(1).innerText(), /研发小组已经完成产品检验/);
    assert.equal(await dialog.locator(".small-card input:checked").count(), 0);
    assert.doesNotMatch(
      await page.locator("body").innerText(),
      /714081|待定的金额不会写入/,
    );
    summary.wholeRejection = true;
    await repair.getByText("从原话重新整理 · 3 段", { exact: true }).click();
    await repair
      .getByRole("button", { name: "第 1 条摘用第 2 段原话", exact: true })
      .click();
    await page.route(
      "**/review-sentence",
      (r) => r.fulfill({ status: 409, json: { code: "conflict" } }),
      { times: 1 },
    );
    await repair
      .getByRole("button", { name: "重新核对第 1 条", exact: true })
      .click();
    await dialog.getByText("原话需要更新", { exact: true }).waitFor();
    assert.equal(await dialog.locator("textarea,input,.small-card").count(), 0);
    assert.equal(await button("清空摘录并返回列表").count(), 0);
    assert.equal(await button("复制所选摘录").count(), 0);
    summary.staleReceipt = true;
  } else {
    await reduced.waitFor();
    const fromNumbers = remaining.locator(".omitted-sources");
    assert.equal(await fromNumbers.count(), 2);
    assert.match(await fromNumbers.first().innerText(), /补查原回答第 1 条/);
    assert.match(await fromNumbers.last().innerText(), /补查原回答第 3 条/);
    await fromNumbers.first().locator("summary").first().click();
    const recoverNumber = fromNumbers.first().getByLabel("第 1 条核对副本");
    await recoverNumber.waitFor();
    assert.equal(await recoverNumber.inputValue(), "");
    assert.match(await fromNumbers.first().innerText(), /收到结算清单/);
    assert.doesNotMatch(
      await fromNumbers.first().innerText(),
      /714081|产品检验|待定的金额不会写入/,
    );
    await fromNumbers.first().locator("summary").first().click();
    await recoverNumber.waitFor({ state: "detached" });
    assert.match(await reduced.innerText(), /仅保留 1 \/ 3 条/);
    assert.equal(await remaining.locator(".answer-text").count(), 1);
    assert.match(
      await remaining.locator(".answer-text").first().innerText(),
      /已经完成产品检验/,
    );
    const noFailedStatement = async () =>
      assert.doesNotMatch(
        await remaining.innerText(),
        /714081|待定的金额不会写入/,
      );
    await noFailedStatement();
    await page.evaluate(() =>
      Object.defineProperty(navigator, "clipboard", {
        configurable: true,
        value: {
          writeText: async (v) => {
            document.documentElement.dataset.partial = v;
          },
        },
      }),
    );
    await button("复制回答").click();
    const captured = await page.evaluate(
      () => document.documentElement.dataset.partial,
    );
    assert.match(captured, /仅保留 1 \/ 3 条/);
    assert.match(captured, /产品检验。.*第 7 段/);
    assert.doesNotMatch(captured, /714081|待定的金额不会写入/);
    await page.setViewportSize({ width: 360, height: 810 });
    await reduced.scrollIntoViewIfNeeded();
    await page.locator("#toast").waitFor({ state: "hidden" });
    assert(
      await reduced.evaluate(
        (node) => node.scrollWidth <= node.clientWidth + 1,
      ),
    );
    await page.screenshot({ path: join(out, "partial-review.png") });
    await remaining.getByText("逐条严格复核 · 1 条", { exact: true }).click();
    await button("开始逐条核对").click();
    await remaining.getByText(/已核对 1 \/ 1 条/).waitFor();
    await remaining.getByText("整理核对稿", { exact: true }).click();
    await remaining.getByRole("checkbox", { name: "加入第 1 条" }).check();
    await button("预览所选").click();
    const filtered = await remaining.getByLabel("复制前预览").inputValue();
    assert.match(filtered, /仅保留 1 \/ 3 条/);
    assert.doesNotMatch(filtered, /714081|待定的金额不会写入/);
    await page.setViewportSize({ width: 1280, height: 860 });
    await page.reload();
    await reduced.waitFor();
    await noFailedStatement();
    assert.equal(summary.confirmed, 6);
    summary.independentItem = true;
  }

  // Never submit on recovery, and don't replace a question the person
  // started writing while the model was working.
  if (await dialog.isVisible()) await page.keyboard.press("Escape");
  const localDraft = page.getByLabel("输入会议问题");
  const askMode = page.getByLabel("问答方式");
  const rescue = button("带回本地问答");
  const localCalls = [];
  page.on("request", (req) => {
    if (req.url().endsWith("/ask")) localCalls.push(req.postDataJSON());
  });
  const questionForFailure = "格式失败演练，供应商已报价吗？";
  await askMode.selectOption("model");
  await localDraft.fill(questionForFailure);
  await button("发送问题").click();
  await button("确认发送并分析").click();
  await page
    .locator(".job-banner.failed")
    .getByText(/没有按约定返回/)
    .waitFor();
  await rescue.waitFor();
  assert.doesNotMatch(await page.locator("body").innerText(), /不可作为答案/);
  assert.equal(await localDraft.inputValue(), "");
  assert.equal(summary.confirmed, 7);
  await localDraft.fill("保留正在编辑的问题");
  await rescue.click();
  assert.equal(await localDraft.inputValue(), "保留正在编辑的问题");
  assert.equal(await askMode.inputValue(), "model");
  await localDraft.fill("");
  await rescue.click();
  assert.equal(await askMode.inputValue(), "local");
  assert.equal(await localDraft.inputValue(), questionForFailure);
  assert(await localDraft.evaluate((el) => el === document.activeElement));
  assert.equal(summary.confirmed, 7);
  assert.deepEqual(localCalls, []);
  await localDraft.fill("供应商已报价吗？");
  await button("发送问题").click();
  await remaining.getByText("供应商已报价吗？", { exact: true }).waitFor();
  assert.equal(localCalls.length, 1);
  assert.equal(localCalls[0].question, "供应商已报价吗？");
  assert.equal(localCalls[0].semantic, false);
  assert.equal(summary.confirmed, 7);
  await page.reload();
  await askMode.waitFor();
  assert.equal(await rescue.count(), 0);
  assert.equal(await localDraft.inputValue(), "");
  const emptyQuestion = "空回答演练，供应商已报价吗？";
  await askMode.selectOption("model");
  await localDraft.fill(emptyQuestion);
  await button("发送问题").click();
  await button("确认发送并分析").click();
  await remaining.getByRole("button", { name: "带回本地问答" }).waitFor();
  assert.equal(await localDraft.inputValue(), "");
  await rescue.click();
  assert.equal(await localDraft.inputValue(), emptyQuestion);
  assert.equal(await askMode.inputValue(), "local");
  assert.equal(summary.confirmed, 8);
  assert.equal(localCalls.length, 1);
  assert.equal(calls, 3);
  summary.explicitLocalRecovery = true;
  await askMode.selectOption("model");
  const sourceOnly = page.getByLabel("按发言人选取原句（多轮问答）");
  const confirmEvidence = dialog.getByRole("button", {
    name: /^(确认发送并分析|仅在本机选句)$/,
  });
  const renewEvidence = dialog.getByRole("button", {
    name: /^更新(发送|处理)预览$/,
  });
  const evidencePreview = async (start = false) => {
    if (!start) assert(!(await confirmEvidence.isVisible()));
    const pending = page.waitForResponse((r) =>
      r.url().endsWith("/assist/preview"),
    );
    await (start ? button("发送问题") : renewEvidence).click();
    const response = await pending;
    const plan = await response.json();
    await confirmEvidence.waitFor();
    assert.equal(
      await button("仅在本机选句").isVisible(),
      plan.max_requests === 0,
    );
    assert.equal(await sourceOnly.isChecked(), plan.source_sentences);
    if (plan.indexed_available === true) {
      assert.equal(await indexed.isChecked(), plan.indexed_evidence);
      assert.equal(await indexed.isEnabled(), plan.source_sentences);
    } else assert.equal(await indexed.count(), 0);
    return response.request().postDataJSON();
  };
  const startEvidence = async (focus = "") => {
    const question = "多轮原句演练，这几轮发言中各方分别做了什么？" + focus;
    await localDraft.fill(question);
    await evidencePreview(true);
    if (!(await sourceOnly.isChecked())) {
      await sourceOnly.check();
      await evidencePreview();
    }
    await indexed.waitFor();
    return question;
  };
  // Exercise transitions in both directions regardless of the packaged default.
  const chooseIndexed = async (enabled) => {
    if ((await indexed.isChecked()) === enabled) {
      await indexed.click();
      await evidencePreview();
    }
    await indexed.setChecked(enabled);
    const sent = await evidencePreview();
    assert.equal(sent.source_sentences, true);
    assert.equal(sent.indexed_evidence, enabled);
    assert.equal(await indexed.isChecked(), enabled);
    await dialog.getByText(/署名只表示发言人/).waitFor();
    await dialog.locator("summary").click();
    return preview.innerText();
  };
  await startEvidence();
  await sourceOnly.uncheck();
  assert(await indexed.isDisabled());
  const disabled = await evidencePreview();
  assert.equal(disabled.source_sentences, false);
  assert.equal(disabled.indexed_evidence, null);
  await sourceOnly.check();
  await evidencePreview();
  for (const incompatible of [compact, strict, balanced]) {
    await incompatible.check();
    assert(await indexed.isDisabled());
    await incompatible.uncheck();
    assert(await indexed.isEnabled());
  }
  assert.doesNotMatch(await chooseIndexed(false), /【\d+】/);
  await dialog.getByText(/每段展示一句原话/).waitFor();
  const posted = page.waitForRequest((req) => req.url().endsWith("/assist"));
  await confirmEvidence.click();
  const legacyRequest = (await posted).postDataJSON();
  assert.equal(legacyRequest.source_sentences, true);
  assert.equal(legacyRequest.indexed_evidence, false);
  assert.equal(legacyRequest.allow_cloud, true);
  await remaining.getByText("技术部的原话", { exact: true }).waitFor();
  const messages = await remaining.innerText();
  assert(messages.includes("研发小组已经完成产品检验"));
  assert.doesNotMatch(messages, /凭空补出的负责人|报价导致产品通过检验/);
  const sourceDetail = remaining.locator("details.answer-source").last();
  await sourceDetail.locator(":scope > summary").click();
  assert.equal(
    await sourceDetail.locator("blockquote mark").innerText(),
    "研发小组已经完成产品检验。",
  );
  assert.equal(summary.confirmed, 9);
  summary.separateSpeakerFromActor = true;
  // A more focused question resolves the last available slot locally if
  // the broader one needed a model to choose among several similar replies.
  for (const focus of ["", "到货、检验和对账有何进展？"]) {
    const before = summary.confirmed;
    const question = await startEvidence(focus);
    const disclosed = await chooseIndexed(true);
    const localOnly = await button("仅在本机选句").isVisible();
    assert.doesNotMatch(disclosed, /渠道部/);
    await dialog.getByText(/相邻的限定条件.*按预览文字计.*320 字/).waitFor();
    if (localOnly) {
      assert.doesNotMatch(disclosed, /【\d+】/);
      assert.match(await dialog.innerText(), /不向模型发送内容，不收费/);
      assert.doesNotMatch(
        await dialog.innerText(),
        /接收方|将发送|确认后才调用模型|模型只返回编号/,
      );
    } else {
      assert.match(
        disclosed,
        /【\d+】采购小组已开始确认到货时间。【\d+】但具体日期/,
      );
      await dialog.getByText(/模型只返回编号/).waitFor();
    }
    assert.equal(summary.confirmed, before);
    const numberedPost = page.waitForRequest((req) =>
      req.url().endsWith("/assist"),
    );
    await confirmEvidence.click();
    const indexedRequest = (await numberedPost).postDataJSON();
    assert.equal(indexedRequest.indexed_evidence, true);
    assert.equal(indexedRequest.allow_cloud, !localOnly);
    const excerpt = "采购小组已开始确认到货时间。但具体日期仍需供应商确认。";
    const lastAnswer = remaining.locator(".exchange").last();
    await lastAnswer.getByText(question, { exact: true }).waitFor();
    await lastAnswer.getByText("渠道部的原话", { exact: true }).waitFor();
    assert.doesNotMatch(
      await lastAnswer.innerText(),
      /凭空补出的负责人|报价导致产品通过检验|【\d+】/,
    );
    if (localOnly) {
      await lastAnswer.getByText("本机选句", { exact: true }).waitFor();
      assert.doesNotMatch(await lastAnswer.innerText(), /已遮盖后发送/);
    } else
      await lastAnswer.getByText("已遮盖后发送", { exact: true }).waitFor();
    const excerptRow = lastAnswer
      .locator(".answer-text")
      .filter({ hasText: excerpt });
    assert.equal(
      await excerptRow.locator(".cite").getAttribute("data-ref"),
      "t3",
    );
    const detail = lastAnswer
      .locator("details.answer-source")
      .filter({ hasText: excerpt });
    await detail.locator(":scope > summary").click();
    assert.equal(await detail.locator("blockquote mark").innerText(), excerpt);
    assert.equal(await detail.locator(".wording-compare").count(), 0);
    await page.evaluate(() => {
      delete document.documentElement.dataset.copied;
      Object.defineProperty(navigator, "clipboard", {
        configurable: true,
        value: {
          writeText: async (v) => {
            document.documentElement.dataset.copied = v;
          },
        },
      });
    });
    await lastAnswer.getByRole("button", { name: "复制回答" }).click();
    const excerptCopy = await page.evaluate(
      () => document.documentElement.dataset.copied,
    );
    assert(excerptCopy.includes("【渠道部的原话】" + excerpt));
    assert.match(excerptCopy, /第 3 段/);
    assert.doesNotMatch(excerptCopy, /【\d+】|谢谢|〔成员/);
    assert.equal(summary.confirmed, before + 1);
    if (localOnly) {
      await button("模型调用记录").click();
      await dialog
        .getByText("本机选句 · 未调用模型", { exact: true })
        .waitFor();
      await page.keyboard.press("Escape");
      summary.indexedLocal = true;
      break;
    }
    summary.indexedModel = true;
  }
  assert.equal(summary.indexedLocal, true);
  summary.indexedExcerpts = true;
  const priorApproved = summary.confirmed;
  await askMode.selectOption("excerpts");
  const standaloneQuestion =
    "结合这几轮发言，各方分别做了什么？哪些日期仍待确认？";
  await localDraft.fill(standaloneQuestion);
  const localResponse = page.waitForResponse((r) => r.url().endsWith("/ask"));
  await button("发送问题").click();
  const localResult = await (await localResponse).json();
  assert.equal(localResult.requests, 0);
  assert.equal(localResult.engine, "local-index");
  assert(localResult.items.length >= 1);
  await remaining
    .locator(".exchange")
    .last()
    .getByText(standaloneQuestion, { exact: true })
    .waitFor();
  assert.equal(summary.confirmed, priorApproved);
  summary.localExcerpts = true;
  assert.equal(summary.external, 0);
  assert.deepEqual(errors, []);
  assert.deepEqual(summary.violations, []);
  console.log(
    "✓ preview refresh, masking, mobile consent, scoped alias restoration",
  );
} finally {
  await browser?.close();
  if (server.exitCode === null) server.kill("SIGTERM");
  await writeFile(
    join(out, "disclosure.json"),
    JSON.stringify(summary, null, 2) + "\n",
  );
}
