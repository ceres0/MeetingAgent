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
const server = spawn(
  py,
  [join(root, "tests/studio/disclosure_server.py"), String(port)],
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
  await dialog.getByLabel("额外遮盖词").fill("拾光\n项目甲");
  assert(!(await button("确认发送并分析").isVisible()));
  await button("更新发送预览").click();
  await preview.waitFor();
  const actual = await preview.innerText();
  assert.doesNotMatch(actual, /林悦|周航|拾光|项目甲|example.test|13800123456/);
  assert.match(actual, /〔成员/);
  assert.match(actual, /〔已遮盖〕/);
  await dialog.getByLabel("选择模型").selectOption("alternate");
  assert(!(await button("确认发送并分析").isVisible()));
  await button("更新发送预览").click();
  await preview.waitFor();
  assert.equal(await preview.innerText(), actual);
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
  await button("确认发送并分析").click();
  await page.setViewportSize({ width: 1360, height: 875 });
  await page.locator(".answer-text").first().waitFor();
  assert.match(await page.locator(".answer-text").first().innerText(), /林悦/);
  assert(await page.getByText("已遮盖后发送", { exact: true }).isVisible());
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

  const gate = {
    title: "上线复核演练",
    parts: [
      {
        content:
          "李宁：评审结论是不批准上线，继续内部测试。\n叶秋：采购价格下降。\n陈晨：项目组选择年度订购。",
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
  await button("确认发送并分析").click();
  await page.getByText("已撤下 1 条待核对的说法", { exact: true }).waitFor();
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
  assert.equal(await advice.getByRole("button").count(), 2);
  assert.match(
    await page.locator(".answer-text").last().innerText(),
    /项目组选择年度订购/,
  );
  summary.meaning = true;
  await page.screenshot({ path: join(out, "claim-check.png") });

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
