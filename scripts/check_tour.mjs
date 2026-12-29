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
  await check("practice comparison");
  await shot("practice-results");
  await p.setViewportSize({ width: 360, height: 810 });
  await check("practice phone");
  await shot("practice-phone");
  await click("单独核对第 3 条");
  const wording = window.getByLabel("待核对的纪要");
  assert.match(await wording.inputValue(), /旨在/);
  assert.equal(await window.locator(".evidence-pick input:checked").count(), 2);
  await wording.fill("终端版本已经更新。晚高峰仍会有人误扫付款码。");
  await click("核对这一句");
  await window.getByText("未见明确冲突", { exact: true }).waitFor();
  assert.deepEqual(practiceCalls[3].refs, ["t3", "t8"]);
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
