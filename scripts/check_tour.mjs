/** Exercise the same standalone temporary service a first-time user launches. */
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdtemp, mkdir, readdir, rmdir } from "node:fs/promises";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { chromium } from "playwright";
import { AxeBuilder } from "@axe-core/playwright";

const folder = await mkdtemp(join(tmpdir(), "meeting-demo-test-"));
const reports = process.env.STUDIO_REPORTS;
if (reports) await mkdir(reports, { recursive: true });
const python = process.env.STUDIO_PYTHON || resolve(".venv/bin/python");
const server = createServer();
server.listen(0, "127.0.0.1");
await once(server, "listening");
const port = server.address().port;
await new Promise((done) => server.close(done));
const url = "http://127.0.0.1:" + port;
const args = ["-m", "meeting_agent.cli", "studio-tour", "--port", String(port)];
const cmd = spawn(python, args, {
  cwd: folder,
  stdio: ["ignore", "ignore", "inherit"],
  env: {
    HOME: folder,
    TMPDIR: folder,
    PATH: process.env.PATH,
    PYTHONPATH: resolve("src"),
    PYTHONUTF8: "1",
    HARNESS_PROVIDER: "must-ignore",
    AGENT_DATA_DIR: join(folder, "must-not-write"),
  },
});
const stopped = once(cmd, "exit");
let browser, p;
const get = async (path = "/v1/studio/library") =>
  (await fetch(url + path)).json();
const issues = [];
const click = async (name) =>
  p.getByRole("button", { name, exact: true }).click();
const home = async () => {
  await click("返回演练首页");
  await p.locator(".tour-home").waitFor();
};
const shot = async (name) => {
  if (!reports) return;
  await p.waitForTimeout(160);
  await p.screenshot({
    path: join(reports, "tour-" + name + ".png"),
    animations: "disabled",
  });
};
async function check(label) {
  const overlap = await p.evaluate(() =>
    [
      ...document.querySelectorAll(
        "html,#main,.tour-home,.tour-grid,.topbar,dialog[open],.assistant.shown",
      ),
    ]
      .filter((el) => el.scrollWidth > el.clientWidth + 1)
      .map((el) => [el.className, el.scrollWidth, el.clientWidth]),
  );
  assert.deepEqual(overlap, [], label);
  const a = await new AxeBuilder({ page: p })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  assert.deepEqual(
    a.violations.map((x) => [x.id, x.nodes[0]?.failureSummary]),
    [],
    label,
  );
}
try {
  for (let i = 0; i < 180; i++) {
    if (cmd.exitCode != null) throw Error("walkthrough startup failed");
    try {
      if ((await fetch(url + "/health")).ok) break;
    } catch {}
    await delay(150);
  }
  const initial = await get();
  assert(
    initial.tour && initial.tour.weeks === 15 && !initial.gateway.available,
  );
  assert.equal(initial.meetings.length, 15);
  assert.equal(initial.tasks.length, 4);
  browser = await chromium.launch({
    headless: true,
    executablePath: process.env.PW_EXECUTABLE_PATH || undefined,
  });
  const ctx = await browser.newContext({
    locale: "zh-CN",
    viewport: { width: 1440, height: 960 },
  });
  p = await ctx.newPage();
  p.setDefaultTimeout(7500);
  p.on("pageerror", (e) => issues.push(e.message));
  p.on("console", (m) => {
    if (m.type() === "error") issues.push(m.text().slice(0, 120));
  });
  await p.route("**/*", (route) => {
    if (new URL(route.request().url()).origin !== url) {
      issues.push("unexpected request");
      return route.abort();
    }
    return route.continue();
  });
  await p.goto(url);
  await p.locator(".tour-home h1").waitFor();
  assert.equal(await p.locator(".tour-case").count(), 4);
  assert(await p.locator(".tour-art").evaluate((v) => v.naturalWidth > 0));
  await shot("intro");
  const practiceCalls = [];
  const watchReview = (q) => {
    if (q.url().endsWith("/review-sentence"))
      practiceCalls.push(q.postDataJSON());
    if (q.url().endsWith("/assist") || q.url().endsWith("/rewrite"))
      issues.push("unexpected generation");
  };
  p.on("request", watchReview);
  await click("试试逐条复核");
  const window = p.locator("dialog[open]");
  await window.getByText("检查三条模拟纪要", { exact: true }).waitFor();
  const panel = window.locator(".answer-checks");
  assert.equal(await panel.locator(".small-card:visible").count(), 3);
  assert.equal(practiceCalls.length, 0);
  const handoffQuote = panel.locator(".small-card").nth(1);
  await handoffQuote.locator("summary").click();
  assert.match(await handoffQuote.innerText(), /程帆/);
  assert.equal(practiceCalls.length, 0);
  await handoffQuote.locator("summary").click();
  await check("blind practice intro");
  await shot("practice");
  await click("开始逐条核对");
  await panel.getByText(/已核对 3 \/ 3 条，建议回看 2 条/).waitFor();
  assert.deepEqual(
    practiceCalls.map((v) => v.refs),
    [["t3"], ["t10"], ["t3", "t8"]],
  );
  assert(practiceCalls.every((v) => v.strict_evidence));
  assert.equal(await panel.locator(".small-card:visible").count(), 0);
  const checked = panel.locator(".checked-item");
  assert.match(await checked.nth(0).innerText(), /未见明确冲突/);
  assert.match(await checked.nth(1).innerText(), /程帆/);
  assert.equal(await checked.nth(2).locator("mark").count(), 2);
  const joined = checked.nth(2).locator(".contrast-card");
  assert.equal(await joined.count(), 2);
  assert.match(await joined.first().innerText(), /终端版本已经更新/);
  assert.match(await joined.last().innerText(), /晚高峰仍会有人误扫付款码/);
  await check("practice comparison");
  await joined.first().scrollIntoViewIfNeeded();
  await shot("practice-results");
  await p.setViewportSize({ width: 360, height: 810 });
  await check("practice phone");
  await shot("practice-phone");
  await panel.getByText("整理核对稿", { exact: true }).click();
  const tray = window.locator(".review-excerpt");
  const allDrafts = tray.locator("textarea");
  const include = (n) =>
    tray.getByRole("checkbox", { name: "加入第 " + n + " 条" });
  const edit = (n) => tray.getByLabel("第 " + n + " 条核对副本");
  const exportView = tray.getByLabel("复制前预览");
  await allDrafts.last().waitFor({ state: "visible" });
  assert.equal(await allDrafts.count(), 3);
  assert(await tray.getByRole("button", { name: "预览所选" }).isDisabled());
  assert.equal(await tray.locator("input:checked").count(), 0);
  assert(await include(2).isDisabled());
  assert(await include(3).isDisabled());
  await include(1).check();
  await click("预览所选");
  assert.match(await exportView.inputValue(), /选取 1 \/ 3 条/);
  assert.match(await exportView.inputValue(), /第 3 段/);
  assert.doesNotMatch(await exportView.inputValue(), /罗宁|旨在/);
  await edit(2).fill("程帆负责补充双机重试记录，下周一交付。");
  assert.equal(await exportView.count(), 0);
  assert.equal(practiceCalls.length, 3);
  await click("重新核对第 2 条");
  await include(2).check({ timeout: 6000 });
  await click("预览所选");
  const before = await exportView.inputValue();
  assert.match(before, /合成演练/);
  assert.match(before, /经编辑 · 程帆负责/);
  assert.equal(before.match(/经编辑/g).length, 1);
  assert.match(before, /第 10 段/);
  assert.doesNotMatch(before, /罗宁|旨在/);
  assert.equal(await checked.count(), 3);
  assert.match(await checked.nth(1).innerText(), /罗宁/);
  await check("review draft phone");
  await exportView.scrollIntoViewIfNeeded();
  await shot("excerpt");
  await p.evaluate(() =>
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: {
        writeText: async (text) => {
          document.documentElement.dataset.excerpt = text;
        },
      },
    }),
  );
  await click("复制所选摘录");
  assert.equal(
    await p.evaluate(() => document.documentElement.dataset.excerpt),
    before,
  );
  await edit(2).fill("待改的临时句子。");
  assert(await include(2).isDisabled());
  assert.equal(await include(2).isChecked(), false);
  assert.equal(await exportView.count(), 0);
  await click("恢复第 2 条原句");
  assert.match(await edit(2).inputValue(), /罗宁/);
  assert(await include(2).isDisabled());
  // An in-flight check must not certify a subsequent edit.
  const gate = "**/review-sentence";
  let release;
  const held = new Promise((resolve) => {
    release = resolve;
  });
  const sent = p.waitForRequest(gate);
  const delayed = async (route) => {
    await held;
    await route.continue().catch(() => {});
  };
  await p.route(gate, delayed, { times: 1 });
  await edit(2).fill("程帆负责补充双机重试记录，下周一交付。");
  await click("重新核对第 2 条");
  await sent;
  await edit(2).fill("改成另一句，必须再次核对。");
  release();
  await tray.locator('[aria-busy="true"]').waitFor({ state: "detached" });
  assert(await include(2).isDisabled());
  assert.equal(await exportView.count(), 0);
  await click("预览所选");
  assert.doesNotMatch(await exportView.inputValue(), /再次核对|程帆/);
  const thirdDraft = tray.locator(".excerpt-part").nth(2);
  const changeTo = async (n) => {
    await thirdDraft.getByText("引用的原话 · 2 段", { exact: true }).click();
    await click("第 3 条摘用第 " + n + " 段原话");
    assert(await include(3).isDisabled());
    assert(!(await include(3).isChecked()));
    assert.equal(await exportView.count(), 0);
  };
  const priorNote = "核对中保留的编辑内容。";
  await edit(3).fill(priorNote);
  await changeTo(3);
  assert.match(await edit(3).inputValue(), /终端版本已经更新/);
  assert.equal(practiceCalls.length, 5);
  await click("撤销第 3 条摘用");
  assert.equal(await edit(3).inputValue(), priorNote);
  await changeTo(3);
  await click("重新核对第 3 条");
  await include(3).check({ timeout: 5000 });
  assert.deepEqual(practiceCalls[5].refs, ["t3"]);
  await include(1).uncheck();
  await click("预览所选");
  const reduced = await exportView.inputValue();
  assert.match(
    reduced,
    /摘用原话 · 程帆「新城项目的终端版本已经更新，取件页保留了人工呼叫。」/,
  );
  assert.match(reduced, /第 3 段/);
  assert.doesNotMatch(reduced, /第 8 段|旨在|误扫付款码/);
  await check("quoted excerpt landscape");
  await thirdDraft.scrollIntoViewIfNeeded();
  await shot("select-quote");
  await changeTo(8);
  assert.equal(practiceCalls.length, 6);
  assert.match(await edit(3).inputValue(), /误扫付款码/);
  // Restore the initial references after changing the selected source
  // while a check with identical wording and a different reference is in flight.
  let unblockSource;
  const waitSource = new Promise((resolve) => {
    unblockSource = resolve;
  });
  await p.route(
    gate,
    async (r) => {
      await waitSource;
      await r.abort().catch(() => {});
    },
    { times: 1 },
  );
  await edit(3).fill(practiceCalls[5].text);
  const pending = p.waitForRequest((r) => r.url().endsWith("/review-sentence"));
  await click("重新核对第 3 条");
  await pending;
  await changeTo(3);
  unblockSource();
  await tray.locator('[aria-busy="true"]').waitFor({ state: "detached" });
  assert(await include(3).isDisabled());
  assert.deepEqual(practiceCalls[6].refs, ["t8"]);
  assert.equal(practiceCalls[6].text, practiceCalls[5].text);
  await click("撤销第 3 条摘用");
  assert.match(
    await thirdDraft.locator(".excerpt-binding").innerText(),
    /仅第 8 段/,
  );
  assert.equal(await edit(3).inputValue(), practiceCalls[6].text);
  await click("撤销第 3 条摘用");
  assert.match(
    await thirdDraft.locator(".excerpt-binding").innerText(),
    /仅第 3 段/,
  );
  assert(await include(3).isDisabled());
  await click("撤销第 3 条摘用");
  assert.equal(await edit(3).inputValue(), priorNote);
  assert(!(await thirdDraft.locator(".excerpt-binding").isVisible()));
  await click("恢复第 3 条原句");
  assert.match(await edit(3).inputValue(), /旨在/);
  assert(!(await thirdDraft.locator(".excerpt-binding").isVisible()));
  assert(await include(3).isDisabled());
  const split = await p.evaluate(async () => {
    const { sentenceRanges, excerptSource } =
      await import("/web/studio/review-source.js");
    const value =
      "记录了「延期？还没定。」这句。 😊成本 8.5 元。\n第二方案（仅现场！）可行吗？可以！";
    const positions = sentenceRanges(value);
    const pieces = positions.map((r) =>
      Array.from(value).slice(r.start, r.end).join(""),
    );
    const text = "这".repeat(791) + "。 😊客户再次核对，收到货物后才支付。";
    let picked;
    const container = document.createElement("div");
    container.append(
      ...excerptSource({ text, id: "t4" }, 1, (_, v) => {
        picked = v;
      }),
    );
    container.querySelector(".quote-toggle").click();
    const lines = container.querySelectorAll(".quote-line");
    lines[0].click();
    lines[1].click();
    const button = container.querySelector(".quote-choice .primary");
    const blocked = button.disabled;
    lines[1].click();
    button.click();
    return [pieces, blocked, picked?.text];
  });
  assert.deepEqual(split, [
    [
      "记录了「延期？还没定。」这句。",
      "😊成本 8.5 元。",
      "第二方案（仅现场！）可行吗？",
      "可以！",
    ],
    true,
    "😊客户再次核对，收到货物后才支付。",
  ]);
  const scopeLabel = "第 3 条 · 第 8 段 · ";
  await thirdDraft.getByText("引用的原话 · 2 段", { exact: true }).click();
  await click(scopeLabel + "按句选取");
  const qlines = thirdDraft.locator(".quote-line");
  assert.equal(await qlines.count(), 3);
  const quoteBtn = thirdDraft.getByRole("button", {
    name: scopeLabel + "摘用所选原句",
  });
  assert(await quoteBtn.isDisabled());
  await qlines.last().click();
  await qlines.first().click();
  assert.equal(
    await thirdDraft.locator('.quote-line[aria-pressed="true"]').count(),
    3,
  );
  await click(scopeLabel + "清除选择");
  assert(await quoteBtn.isDisabled());
  await qlines.nth(1).press("Enter");
  await qlines.last().press("Space");
  await thirdDraft.locator(".quote-actions").scrollIntoViewIfNeeded();
  await check("continuous quote, phone");
  await shot("sentence-range-phone");
  await p.setViewportSize({ width: 1240, height: 860 });
  await thirdDraft.locator(".quote-choice").scrollIntoViewIfNeeded();
  await shot("sentence-range");
  assert.equal(practiceCalls.length, 7);
  await quoteBtn.click();
  const exactWords = "店员记录了当时的排队情况。具体原因还要核实。";
  assert.equal(await edit(3).inputValue(), exactWords);
  assert(await include(3).isDisabled());
  await click("重新核对第 3 条");
  await include(3).check({ timeout: 5000 });
  assert.deepEqual(practiceCalls[7].refs, ["t8"]);
  assert.equal(practiceCalls[7].text, exactWords);
  await click("预览所选");
  assert(
    (await exportView.inputValue()).includes(
      "原话节选 · 温岚「" + exactWords + "」",
    ),
  );
  assert.match(await exportView.inputValue(), /第 8 段 · 第 2 至 3 句/);
  assert.doesNotMatch(await exportView.inputValue(), /付款码/);
  await edit(3).fill("店员记录了当时的排队情况。");
  assert.equal(await exportView.count(), 0);
  await click("重新核对第 3 条");
  await include(3).check({ timeout: 5000 });
  await click("预览所选");
  assert.match(await exportView.inputValue(), /经编辑 · 店员/);
  assert.doesNotMatch(await exportView.inputValue(), /原话节选|第 2 至 3 句/);
  await click("撤销第 3 条摘用");
  assert.match(await edit(3).inputValue(), /旨在/);
  assert.equal(await exportView.count(), 0);
  await p.setViewportSize({ width: 360, height: 810 });
  await tray.locator("summary").first().click();
  await tray.locator("textarea").first().waitFor({ state: "detached" });
  assert.equal(await tray.locator("input:checked").count(), 0);
  assert.equal(practiceCalls.length, 9);
  assert.deepEqual(practiceCalls[3].refs, ["t10"]);
  await click("单独核对第 3 条");
  const wording = window.getByLabel("待核对的纪要");
  assert.match(await wording.inputValue(), /旨在/);
  assert.equal(await window.locator(".evidence-pick input:checked").count(), 2);
  await wording.fill("终端版本已经更新。晚高峰仍会有人误扫付款码。");
  await click("核对这一句");
  await window.getByText("未见明确冲突", { exact: true }).waitFor();
  assert.deepEqual(practiceCalls[9].refs, ["t3", "t8"]);
  assert.equal(practiceCalls[9].strict_evidence, true);
  await click("对照日常核对");
  const methods = window.getByRole("group", { name: "查看同句核对结果" });
  await methods.waitFor();
  assert.equal(practiceCalls.length, 11);
  assert.deepEqual(practiceCalls[10], {
    ...practiceCalls[9],
    strict_evidence: false,
  });
  const expandedMode = methods.getByRole("button", { name: /扩大范围/ });
  const usualMode = methods.getByRole("button", { name: /日常核对/ });
  assert.equal(await usualMode.getAttribute("aria-pressed"), "true");
  await expandedMode.click();
  assert.equal(await expandedMode.getAttribute("aria-pressed"), "true");
  await usualMode.click();
  assert.equal(practiceCalls.length, 11);
  await check("one statement both readings");
  await shot("side-by-side-review-phone");
  await p.setViewportSize({ width: 1240, height: 870 });
  await shot("side-by-side-review");
  await wording.fill("另一句待核实的说法。");
  assert.equal(await methods.count(), 0);
  assert.equal(await window.locator(".sentence-outcome").textContent(), "");
  // Reject a receipt that refers to different evidence, even if the
  // same revision and word-for-word input would otherwise be present.
  const wider = window.getByRole("checkbox", { name: "扩大检查范围" });
  await wider.uncheck();
  await wording.fill("终端版本已经更新，旨在减少晚高峰误扫付款码的风险。");
  await click("核对这一句");
  const challenge = window.getByRole("button", { name: "对照扩大范围" });
  await challenge.waitFor({ state: "visible" });
  await challenge.click();
  await methods.waitFor();
  assert.deepEqual(practiceCalls.at(-1), {
    ...practiceCalls.at(-2),
    strict_evidence: true,
  });
  await expandedMode.click();
  assert.match(await expandedMode.innerText(), /建议回看|需留意/);
  assert.equal(await wider.isChecked(), false);
  await check("two reviews on conflicting goal");
  await shot("scope-contrast");
  await click("核对这一句");
  await challenge.waitFor({ state: "visible" });
  await p.route(
    gate,
    async (r) => {
      const res = await r.fetch();
      const body = await res.json();
      await r.fulfill({
        response: res,
        json: { ...body, refs: ["t1"], reason: "不应出现的错位说明" },
      });
    },
    { times: 1 },
  );
  await challenge.click();
  await window.getByText(/上下文已变化/).waitFor();
  assert.equal(await methods.count(), 0);
  assert(!(await window.innerText()).includes("不应出现的错位说明"));
  await click("核对这一句");
  await challenge.waitFor({ state: "visible" });
  let answerLater;
  const untilEdit = new Promise((resolve) => {
    answerLater = resolve;
  });
  await p.route(
    gate,
    async (r) => {
      await untilEdit;
      await r.abort().catch(() => {});
    },
    { times: 1 },
  );
  const sentCompare = p.waitForRequest(gate);
  await challenge.click();
  await sentCompare;
  await wording.fill("已修改，旧的对照不再有效。");
  answerLater();
  assert.equal(await methods.count(), 0);
  assert.equal(await window.locator(".sentence-outcome").textContent(), "");
  await click("关闭并清空");
  await p.setViewportSize({ width: 1440, height: 960 });
  await home();
  assert.deepEqual((await get()).tasks, initial.tasks);
  p.off("request", watchReview);
  await click("跨会调查");
  await p.getByLabel("调查目标").waitFor();
  await shot("inquiry");
  await check("read-only investigation");
  await click("开始调查");
  const outcome = p.locator(".inquiry-outcome");
  await outcome.waitFor();
  assert.equal(await p.locator(".inquiry-item").count(), 3);
  await p.getByText("有人报告完成", { exact: true }).waitFor();
  await p.locator(".inquiry-trace summary").click();
  await p.getByText("核对同段进展与相邻回答", { exact: true }).waitFor();
  await check("decision log");
  await outcome.evaluate((v) =>
    v.scrollIntoView({ behavior: "instant", block: "start" }),
  );
  await shot("inquiry-results");
  await p.locator(".inquiry-hit").first().click();
  await click("返回跨会调查");
  await outcome.waitFor();
  await p.setViewportSize({ width: 390, height: 844 });
  await check("narrow evidence");
  await shot("inquiry-mobile");
  await p.setViewportSize({ width: 1440, height: 960 });
  await p.getByLabel("指定主题", { exact: true }).fill(initial.tour.issue);
  await click("找最早依据");
  await click("开始调查");
  await p.getByText("最早提及", { exact: true }).waitFor();
  assert.equal(await p.locator(".inquiry-hit").count(), 1);
  const originalGoal = await p.getByLabel("调查目标").inputValue();
  await click("在原范围对照首尾");
  await p.getByText("最近提及", { exact: true }).waitFor();
  assert.equal(await p.getByLabel("调查目标").inputValue(), originalGoal);
  assert.equal(await p.getByLabel("调查方式").inputValue(), "timeline");
  assert.equal(await p.locator(".inquiry-hit").count(), 2);
  await click("对照首尾");
  await click("开始调查");
  await p.getByText("最近提及", { exact: true }).waitFor();
  await p.getByText("最早提及", { exact: true }).waitFor();
  assert.equal(await p.locator(".inquiry-hit").count(), 2);
  await p.locator(".inquiry-trace summary").click();
  await p.getByText("按日期从两端查找原话", { exact: true }).waitFor();
  await check("timeline first and last source");
  await p
    .locator(".inquiry-outcome")
    .evaluate((v) => v.scrollIntoView({ behavior: "instant", block: "start" }));
  await shot("timeline");
  await p.setViewportSize({ width: 360, height: 810 });
  await check("timeline mobile");
  await p.setViewportSize({ width: 1440, height: 960 });
  assert.deepEqual((await get()).tasks, initial.tasks);
  await click("演练首页");
  await p.locator(".tour-home h1").waitFor();
  await check("tour home");
  await click("打开核对稿");
  await click("本地核对");
  await p.locator(".quantity-label").first().waitFor();
  await click("采纳修订");
  assert.match(
    await p.locator(".check-results .preview").innerText(),
    /新城店取件成功率92%/,
  );
  await home();
  await p.getByText("已采纳", { exact: true }).waitFor();
  await click("逐处校词");
  await click("查找位置");
  const choices = p.locator("dialog .term-places .selection-row");
  await choices.first().waitFor();
  assert.equal(await choices.count(), 4);
  assert.equal(await p.locator(".term-places input:checked").count(), 0);
  for (const entry of await choices.all()) {
    if ((await entry.innerText()).includes("新城项目"))
      await entry.getByRole("checkbox").check();
  }
  await click("核对更改");
  await click("确认校正 2 处");
  await p.locator("dialog").waitFor({ state: "hidden" });
  await home();
  await p.getByText("两处已改", { exact: true }).waitFor();
  await click("核对进度");
  await p
    .locator(".minutes-section")
    .getByRole("button", { name: "核对进度", exact: true })
    .click();
  await click("确认更新为已完成");
  await p.locator("dialog").waitFor({ state: "hidden" });
  await p.getByText("已确认 · 已完成", { exact: true }).waitFor();
  await home();
  const after = await get();
  assert.equal(after.tasks.length, 4);
  assert.equal(
    after.tasks.find((t) => t.task_id === initial.tour.check_task).status,
    "completed",
  );
  assert.equal(
    after.tasks.find((t) => t.task_id === initial.tour.blocked_task).status,
    "blocked",
  );
  assert.equal(after.tour.corrected, 2);
  assert.equal(after.tour.preserved, 2);
  // The drill still resolves its sources after the project-name edit.
  await click("试试逐条复核");
  await click("开始逐条核对");
  await panel.getByText(/已核对 3 \/ 3 条，建议回看 2 条/).waitFor();
  await click("清空复核结果");
  assert.equal(await checked.count(), 0);
  await click("关闭练习");
  await home();
  await click("生成试点简报");
  const first = p.locator(".brief-topic").first();
  await first.getByText("限制条件", { exact: true }).waitFor();
  await p.getByText("所查最早", { exact: true }).waitFor();
  await p.locator("#toast").waitFor({ state: "hidden" });
  await shot("brief");
  await check("generated brief");
  await home();
  await p.setViewportSize({ width: 350, height: 790 });
  await check("phone");
  await shot("phone");
  await click("打开阶段复盘");
  await p.locator(".meeting-heading").waitFor();
  await check("phone review");
  await home();
  await p.setViewportSize({ width: 900, height: 900 });
  await check("tablet");
  await shot("tablet");
  assert.deepEqual(issues, []);
  console.log(
    "walkthrough: fresh 15-meeting project, correction, review, task progress, brief and narrow layouts",
  );
} catch (err) {
  if (p) await shot("failure").catch(() => {});
  throw err;
} finally {
  await browser?.close();
  if (cmd.exitCode === null) cmd.kill("SIGINT");
  await stopped;
  const leftovers = await readdir(folder);
  assert(!leftovers.includes("must-not-write"));
  assert(!leftovers.some((f) => f.startsWith("meeting-studio-tour-")));
  if (!leftovers.length) await rmdir(folder);
}
