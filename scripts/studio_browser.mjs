/** Reproducible browser journeys on a temporary SQLite instance with synthetic data.
 * Run npm test after uv sync, npm ci and npx playwright install chromium.
 * Override PW_EXECUTABLE_PATH to select an existing headless Chromium installation.
 */
import assert from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
import { once } from "node:events";
import { mkdir, mkdtemp, readFile, writeFile } from "node:fs/promises";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright";
import { AxeBuilder } from "@axe-core/playwright";

const live = process.argv.includes("--live");
const withPublic = process.argv.includes("--public-journey");
const withPdf = process.argv.includes("--public-pdf");
const withWord = process.argv.includes("--public-word");
const withForum = process.argv.includes("--public-forum");
const withHeadings = process.argv.includes("--public-headings");
const withScribe = process.argv.includes("--public-scribe");
const withAudio = process.argv.includes("--public-audio");
const withCollection = process.argv.includes("--public-collection");
if (
  live &&
  (withPublic ||
    withPdf ||
    withScribe ||
    withAudio ||
    withCollection ||
    withWord ||
    withForum ||
    withHeadings)
)
  throw Error("Public fixture journeys must use the offline server.");
if (live && !process.env.BOHRIUM_API_KEY)
  throw Error("--live requires BOHRIUM_API_KEY in the process environment");
const root = fileURLToPath(new URL("../", import.meta.url));
const temp = await mkdtemp(join(tmpdir(), "studio-journey-"));
const out = resolve(
  process.env.STUDIO_REPORTS || join(root, "reports", "ci", "browser"),
);
await mkdir(out, { recursive: true });
const host = "127.0.0.1";
const probe = createServer();
probe.listen(0, host);
await once(probe, "listening");
const port = probe.address().port;
await new Promise((done) => probe.close(done));
const url = "http://" + host + ":" + port;
const python =
  process.env.STUDIO_PYTHON || join(root, ".venv", "bin", "python");
const server = spawn(
  python,
  [
    "-m",
    "meeting_agent.cli",
    "studio",
    ...(live ? [] : ["--offline"]),
    ...(withAudio
      ? [
          "--speech-dir",
          join(root, "data/local/studio-next-20261226/speech/models"),
        ]
      : []),
    "--port",
    String(port),
    "--data-dir",
    temp,
  ],
  {
    cwd: temp,
    env: {
      PATH: process.env.PATH,
      HOME: temp,
      PYTHONPATH: join(root, "src"),
      PYTHONUTF8: "1",
      ...(live ? { BOHRIUM_API_KEY: process.env.BOHRIUM_API_KEY } : {}),
    },
    stdio: ["ignore", "ignore", "inherit"],
  },
);
delete process.env.BOHRIUM_API_KEY;
const record = {
  scenarios: [],
  checks: [],
  clicks: {},
  accessibility: [],
  errors: [],
  external: [],
};
const mark = (name) => {
  record.scenarios.push(name);
  console.log("✓", name);
};
let browser, page;
const button = (name, host = page) =>
  host.getByRole("button", { name, exact: true });
const click = async (name, host) => button(name, host).click();
const text = (name, host = page) => host.getByText(name, { exact: true });
const dialog = () => page.locator("dialog[open]");
const ready = () => page.locator(".meeting-heading h1").waitFor();

const waitClosed = () => page.locator("dialog").waitFor({ state: "hidden" });
const get = async (endpoint) => (await fetch(url + endpoint)).json();
let usingPublic = false;
async function capture(name) {
  if (usingPublic) return;
  await page.waitForTimeout(120);
  await page.screenshot({
    path: join(out, name + ".png"),
    animations: "disabled",
  });
}
async function widthCheck(name) {
  const overflow = await page.evaluate(() =>
    Array.from(
      document.querySelectorAll(
        "html,#main,.workspace,.assistant,dialog[open],.tabs,.topbar,.form-actions,.action-list",
      ),
    )
      .filter((n) => n.scrollWidth - n.clientWidth > 1)
      .map((n) => [n.className, n.scrollWidth, n.clientWidth]),
  );
  if (overflow.length)
    console.error(
      "overflow",
      await page.evaluate(() => {
        const root = document.querySelector("#main");
        const x = root.getBoundingClientRect().right;
        return [...root.querySelectorAll("*")]
          .filter((n) => n.getBoundingClientRect().right > x + 1)
          .slice(0, 12)
          .map((n) => [
            n.tagName,
            String(n.className).slice(0, 60),
            n.scrollWidth,
            n.clientWidth,
          ]);
      }),
    );
  assert.deepEqual(overflow, [], name);
  record.checks.push(name);
}
async function audit(name) {
  const { violations } = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  record.accessibility.push({
    name,
    violations: violations.map((v) => ({
      id: v.id,
      impact: v.impact,
      count: v.nodes.length,
      targets: v.nodes.slice(0, 8).map((n) => n.target.join(" ")),
      sample: v.nodes[0].failureSummary,
    })),
  });
}
async function slot(name, fn) {
  let count = 0;
  const clicks = (r) => {
    if (r.type() === "debug" && r.text() === "studio-click") count++;
  };
  page.on("console", clicks);
  try {
    await fn();
    record.clicks[name] = count;
  } finally {
    page.off("console", clicks);
  }
}
async function open(size) {
  const ctx = await browser.newContext({
    viewport: size,
    locale: "zh-CN",
    timezoneId: "Asia/Shanghai",
    acceptDownloads: true,
  });
  const p = await ctx.newPage();
  p.setDefaultTimeout(6500);
  p.on("pageerror", (e) => record.errors.push(e.message));
  p.on("console", (msg) => {
    if (msg.type() === "error") record.errors.push(msg.text().slice(0, 120));
  });
  await p.route("**/*", async (route) => {
    const u = new URL(route.request().url());
    if (u.protocol.startsWith("http") && u.origin !== url) {
      record.external.push(u.origin);
      return route.abort();
    }
    return route.continue();
  });
  await p.addInitScript(() =>
    document.addEventListener(
      "click",
      (e) => {
        if (e.isTrusted) console.debug("studio-click");
      },
      true,
    ),
  );
  return p;
}
function silentWave(rate = 8000, frames = 3 * rate) {
  // PCM silence for verifying local seeking. No microphone or music.
  const b = Buffer.alloc(44 + frames * 2);
  b.write("RIFF", 0);
  b.writeUInt32LE(b.length - 8, 4);
  b.write("WAVEfmt ", 8);
  b.writeUInt32LE(16, 16);
  b.writeUInt16LE(1, 20);
  b.writeUInt16LE(1, 22);
  b.writeUInt32LE(rate, 24);
  b.writeUInt32LE(rate * 2, 28);
  b.writeUInt16LE(2, 32);
  b.writeUInt16LE(16, 34);
  b.write("data", 36);
  b.writeUInt32LE(b.length - 44, 40);
  return b;
}

function syntheticWord(short = false) {
  const source = spawnSync(
    python,
    [
      "-c",
      [
        "import runpy,sys",
        "t=runpy.run_path('tests/studio/test_word.py')",
        "p=t['paragraph']",
        "values=[('提问','答复'),('开放报名的日期是哪天？','周四启动，仅限测试组。'),('谁来发公告？','待补充')]",
        "body=p('灰度评审')+p('林悦 0:03')+p('今天讨论开放名单。')+p('许宁 00:00:18 好的。')+t['table'](*values)",
        short
          ? "body='<w:p><w:hyperlink><w:r><w:t>只有录音入口</w:t></w:r></w:hyperlink></w:p>'"
          : "",
        "sys.stdout.buffer.write(t['make_word'](body))",
      ].join("\n"),
    ],
    {
      cwd: root,
      env: {
        PATH: process.env.PATH,
        HOME: temp,
        PYTHONPATH: join(root, "src"),
        PYTHONUTF8: "1",
      },
    },
  );
  assert.equal(source.status, 0);
  return {
    name: short ? "录制入口.docx" : "灰度评审.docx",
    mimeType:
      "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    buffer: source.stdout,
  };
}

async function wordJourney(real = false) {
  if (real) usingPublic = true;
  const title = real ? "公开表格回放" : "灰度评审 · 表格问答";
  const count = (await get("/v1/studio/library")).meetings.length;
  const tasks = (await get("/v1/product/tasks")).length;
  await page.setViewportSize({ width: 1440, height: 900 });
  await click("导入会议");
  await click("导入文件");
  const field = () => dialog().locator("input[type=file]");
  if (!real) {
    await field().setInputFiles(syntheticWord(true));
    await click("核对正文 · 录制入口.docx");
    await dialog()
      .getByText(/正文很短/)
      .waitFor();
    await click("返回", dialog());
    await click("预览导入", dialog());
    await click("确认导入", dialog());
    await dialog()
      .getByText(/请核对含链接的短文档/)
      .waitFor();
    assert.equal((await get("/v1/studio/library")).meetings.length, count);
    await click("返回编辑", dialog());
    await click("移除 录制入口.docx");
  }
  await field().setInputFiles(
    real
      ? join(root, "data/local/studio-next-20261226/word/daff-1.docx")
      : syntheticWord(),
  );
  await dialog()
    .getByRole("button", { name: /核对正文/ })
    .click();
  await dialog().getByLabel("选择正文范围").selectOption("1");
  await page.setViewportSize({ width: 360, height: 790 });
  await widthCheck((real ? "real" : "mock") + " Word reading");
  if (real) {
    await click("下一组", dialog());
    await dialog().getByText(/11–20/).waitFor();
  } else {
    await dialog().getByLabel("查找 Word 正文").fill("测试组");
    assert.equal(await dialog().locator(".word-block").count(), 1);
    await dialog()
      .getByLabel(/按段首的姓名/)
      .check();
    await audit("Word import review");
    await capture("word-mobile");
  }
  await click("使用此设置", dialog());
  await dialog().getByLabel("会议标题").fill(title);
  await click("预览导入", dialog());
  await dialog()
    .getByText(/1 张表/)
    .waitFor();
  if (!real)
    await dialog()
      .getByText(/已按 2 处姓名/)
      .waitFor();
  await widthCheck("Word preview " + (real ? "public" : "demo"));
  assert.equal((await get("/v1/studio/library")).meetings.length, count);
  await click("确认导入", dialog());
  await page
    .getByRole("heading", { level: 1, name: title, exact: true })
    .waitFor();
  await waitClosed();
  await page.reload();
  await ready();
  const recordData = await get(
    "/v1/studio/meetings/" + page.url().split("/").at(-1),
  );
  assert.equal(recordData.word_pairs.length, real ? 23 : 2);
  assert.equal(recordData.recent_jobs.length, 0);
  if (!real) assert.equal(recordData.turns[1].start, 3);
  const board = page.locator(".word-board");
  if (real) {
    await click("下一组", board);
    await board.getByText("第 7 行", { exact: true }).waitFor();
  } else {
    await board.getByLabel("筛选表格问答").selectOption("missing");
    assert.equal(await board.locator(".agenda-item").count(), 1);
    await board.getByLabel("筛选表格问答").selectOption("all");
    await board.getByLabel("查找表格问答").fill("测试组");
    assert.equal(await board.locator(".agenda-item").count(), 1);
  }
  await board.locator("summary").first().click();
  await widthCheck("Word questions " + (real ? "public" : "demo"));
  if (!real) await audit("Word directory mobile");
  await click("查看整行原文", board);
  await dialog().locator(".word-selected").waitFor();
  if (!real) {
    assert.match(
      await dialog().locator(".word-selected").innerText(),
      /测试组/,
    );
    await audit("Word original table row");
  }
  await widthCheck("Word original row " + (real ? "public" : "demo"));
  await click("定位到逐字稿", dialog());
  await page.locator(".transcript-item.selected").waitFor();
  await widthCheck("Word transcript " + (real ? "public" : "demo"));
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.reload();
  await ready();
  const query = recordData.turns.find(
    (t) => t.id === recordData.word_pairs[0].prompt_refs[0],
  ).text;
  await page.getByLabel("问答方式").selectOption("local");
  await page.getByLabel("输入会议问题").fill(query);
  await click("发送问题");
  await click("展开问答原行");
  assert.equal(
    await dialog().locator(".word-label").innerText(),
    "表 1 · 第 2 行",
  );
  await click("下一处", dialog());
  assert.equal(
    await dialog().locator(".word-label").innerText(),
    "表 1 · 第 3 行",
  );
  await click("上一处", dialog());
  await click("返回会议", dialog());
  await waitClosed();
  if (!real) {
    await audit("Word same-row answer");
    await capture("word-qa");
  }
  assert.equal((await get("/v1/product/tasks")).length, tasks);
  mark(
    (real ? "Public DOCX" : "Synthetic DOCX") +
      " body preview, question index, same-row answer, original cell and mobile evidence",
  );
}

async function forumJourney(real = false) {
  if (real) usingPublic = true;
  let file = join(root, "data/local/studio-next-20261226/forum/forum-0.docx");
  if (!real) {
    const report = spawnSync(
      python,
      [
        "-c",
        "import sys;from tests.studio.test_word_sections import themed;sys.stdout.buffer.write(themed())",
      ],
      {
        cwd: root,
        env: {
          PATH: process.env.PATH,
          HOME: temp,
          PYTHONPATH: join(root, "src"),
          PYTHONUTF8: "1",
        },
      },
    );
    assert.equal(report.status, 0);
    file = {
      name: "发布问答.docx",
      mimeType:
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
      buffer: report.stdout,
    };
  }
  const label = real ? "公开研讨会 · 标题问答" : "文档提问 · 体验回顾";
  const tasks = (await get("/v1/product/tasks")).length;
  const count = (await get("/v1/studio/library")).meetings.length;
  await page.setViewportSize({ width: 1440, height: 900 });
  await click("导入会议");
  await click("导入文件");
  await dialog().locator("input[type=file]").setInputFiles(file);
  await dialog().getByLabel("会议标题").fill(label);
  await dialog()
    .getByRole("button", { name: /核对 \d+ 组问答/ })
    .click();
  const list = dialog().locator(".word-groups");
  assert.equal(await list.getByRole("checkbox", { checked: true }).count(), 0);
  await click("查看完整正文", dialog());
  await dialog().getByLabel("查找 Word 正文").waitFor();
  await click("返回问答建议", dialog());
  await page.setViewportSize({ width: 360, height: 790 });
  await list.locator("summary").first().click();
  if (!real) {
    await list.getByText(/周四开放第一轮/).waitFor();
    await dialog().getByLabel("查找建议问答").fill("测试人员");
    assert(await button("全选", dialog()).isDisabled());
    assert.equal(await list.getByRole("checkbox").count(), 1);
    await list.getByRole("checkbox").first().check();
    await dialog().getByLabel("查找建议问答").fill("");
  }
  await click("全选", dialog());
  assert(
    await dialog()
      .getByLabel(/按段首的姓名/)
      .isDisabled(),
  );
  for (const name of ["前几组", "后几组"]) {
    const visible = await button(name, dialog()).evaluate((node) => {
      const r = node.getBoundingClientRect();
      return [r.top + 3, r.bottom - 3].every((y) =>
        node.contains(document.elementFromPoint(r.x + r.width / 2, y)),
      );
    });
    assert(visible, "pager hidden by sticky action bar");
  }
  await click("后几组", dialog());
  await list.getByRole("checkbox").last().uncheck();
  await click("前几组", dialog());
  await widthCheck("Word heading controls " + (real ? "public" : "demo"));
  await list.locator("summary").first().click();
  if (!real) {
    await audit("DOCX question selection");
    await capture("word-selection");
  }
  await click("使用此设置", dialog());
  await click("预览导入", dialog());
  await dialog()
    .getByText(/按所选位置关联/)
    .waitFor();
  assert.equal((await get("/v1/studio/library")).meetings.length, count);
  await click("确认导入", dialog());
  await page
    .getByRole("heading", { level: 1, name: label, exact: true })
    .waitFor();
  const id = page.url().split("/").at(-1);
  const read = () => get("/v1/studio/meetings/" + id);
  const origin = await read();
  assert.equal(origin.word_pairs.length, real ? 12 : 5);
  const board = page.locator(".word-board");
  await board.locator("summary").first().click();
  await widthCheck("Word heading review " + (real ? "public" : "demo"));
  if (!real) await audit("DOCX group review");
  await click("停用配对", board);
  await click("确认停用配对", dialog());
  await waitClosed();
  assert.equal((await read()).inactive_word_pairs.length, 1);
  await page.reload();
  await ready();
  await board.getByLabel("筛选文档问答").selectOption("inactive");
  await board.locator("summary").first().click();
  await click("恢复配对", board);
  await click("确认恢复配对", dialog());
  await waitClosed();
  const after = await read();
  assert.equal(after.revision, 2);
  assert.equal(after.word_pairs.length, origin.word_pairs.length);
  assert(!after.inactive_word_pairs);
  assert.equal(await board.getByText("已停用", { exact: true }).count(), 0);
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.reload();
  await ready();
  const first = after.word_pairs[0].prompt_refs[0];
  await page.getByLabel("问答方式").selectOption("local");
  await page
    .getByLabel("输入会议问题")
    .fill(after.turns.find((t) => t.id === first).text);
  await click("发送问题");
  await click("从答复原段查看");
  await dialog().locator(".word-label").waitFor();
  await click("返回会议", dialog());
  if (!real) {
    await click("导出");
    assert(!(await dialog().getByLabel("附文档问答").isChecked()));
    await dialog().getByLabel("附文档问答").check();
    await dialog()
      .locator("pre")
      .getByText(/## 文档问答/)
      .waitFor();
    await dialog().getByLabel("另存为遮盖副本").check();
    await dialog().getByLabel("导出遮盖词").fill("泊岸内部稿");
    await dialog()
      .locator("pre")
      .getByText(/〔已遮盖〕/)
      .waitFor();
    assert(
      !/泊岸内部稿|sample-actor/.test(
        await dialog().locator("pre").innerText(),
      ),
    );
    await click("取消", dialog());
  }
  assert.equal((await get("/v1/product/tasks")).length, tasks);
  mark(
    (real ? "Public" : "Synthetic") +
      " DOCX question suggestions, opt-in review, disable, reload, restore and answer",
  );
}

async function headingJourney(real = false) {
  if (real) usingPublic = true;
  const title = real ? "公开记录 · 行号回放" : "标题发言 · 工作坊";
  const script = real
    ? [
        "from scripts.public_eval.heading_archive import sources,Counter",
        "import sys",
        "target='01b9707305126fb5027984b00d6738aa2f86f763'",
        "sys.stdout.buffer.write(next(t for _,oid,t in sources(Counter()) if oid==target).encode())",
      ].join("\n")
    : "from tests.studio.test_markdown_speakers import RAW;import sys;sys.stdout.buffer.write(RAW.encode())";
  const result = spawnSync(python, ["-c", script], {
    cwd: root,
    env: {
      PATH: process.env.PATH,
      HOME: temp,
      PYTHONPATH: join(root, "src"),
      PYTHONUTF8: "1",
    },
  });
  assert.equal(result.status, 0);
  await page.setViewportSize({ width: 1440, height: 900 });
  const before = (await get("/v1/studio/library")).meetings.length;
  await click("导入会议");
  if (real) {
    await click("导入文件");
    await dialog().locator("input[type=file]").setInputFiles({
      name: "record.md",
      mimeType: "text/markdown",
      buffer: result.stdout,
    });
    await dialog().getByRole("button", { name: "移除 record.md" }).waitFor();
  } else {
    await dialog().locator("textarea").fill(result.stdout.toString());
  }
  await dialog().getByLabel("会议标题").fill(title);
  await click("预览导入", dialog());
  await click("按标题预览发言", dialog());
  await button("改回普通文本", dialog()).waitFor();
  if (!real) {
    await click("改回普通文本", dialog());
    await click("按标题预览发言", dialog());
    await dialog()
      .getByText(/6 行可关联/)
      .waitFor();
    await audit("speaker heading preview");
  }
  await widthCheck("speaker heading preview " + (real ? "public" : "demo"));
  assert.equal((await get("/v1/studio/library")).meetings.length, before);
  await click("确认导入", dialog());
  await page
    .getByRole("heading", { level: 1, name: title, exact: true })
    .waitFor();
  await waitClosed();
  await page.reload();
  await ready();
  const saved = await get(
    "/v1/studio/meetings/" + page.url().split("/").at(-1),
  );
  assert.equal(saved.parts[0].speaker_md.labels, real ? 46 : 4);
  assert.equal(saved.recent_jobs.length, 0);
  await click("核对发言来源");
  await dialog().getByLabel("选择行类型").selectOption("other");
  assert.equal(await dialog().locator(".md-row").count(), real ? 3 : 1);
  if (!real)
    assert.match(await dialog().locator(".md-lines").innerText(), /主持笔记/);
  await click("回到引用行", dialog());
  await click("查看标题行", dialog());
  assert.match(await dialog().locator(".md-selected").innerText(), /### /);
  await click("回到引用行", dialog());
  await page.setViewportSize({ width: 360, height: 790 });
  await widthCheck("source lines " + (real ? "public" : "demo"));
  if (!real) {
    await audit("mobile Markdown context");
    await capture("heading-mobile");
  }
  await dialog()
    .locator(".md-selected")
    .getByRole("button", { name: "定位到逐字稿" })
    .click();
  await waitClosed();
  await page.locator(".transcript-item.selected").waitFor();
  await widthCheck("speaker heading transcript " + (real ? "public" : "demo"));
  if (!real) {
    await page.getByLabel("按发言人筛选").selectOption("青穗");
    assert.equal(await page.locator(".transcript-item").count(), 4);
    await click("打开来源文件 1 的第 6 行");
    assert.match(
      await dialog().locator(".md-selected").innerText(),
      /两套材料/,
    );
    await click("返回会议", dialog());
  }
  await page.setViewportSize({ width: 1440, height: 900 });
  mark(
    (real ? "Public" : "Synthetic") +
      " Markdown suggestion, explicit preview, scoped source heading, aside and return to speech",
  );
}

async function spokenJourney() {
  const count = (await get("/v1/product/tasks")).length;
  const title = "取件试点 · 会后分工";
  await page.setViewportSize({ width: 1440, height: 900 });
  await click("导入会议");
  await dialog()
    .locator("textarea")
    .fill(
      [
        "林玥：🌿 今天已經發出舊通知，後續我們會再提供更新資料。",
        "楊晨：如果工程通過，我們會在會後通知客戶。",
        "林玥：請營運團隊週五下班前提交演練清單。",
        "周研：上次我們已經整理出來了，不用再寄。",
      ].join("\n"),
    );
  await dialog().getByLabel("会议标题").fill(title);
  await click("预览导入");
  await click("确认导入");
  await page
    .getByRole("heading", { level: 1, name: title, exact: true })
    .waitFor();
  const target = page.locator(".lead-panel");
  const first = target.locator('[data-turn="t1"]');
  const second = target.locator('[data-turn="t2"]');
  await first.waitFor();
  assert.equal(
    await first.locator("mark").innerText(),
    "後續我們會再提供更新資料。",
  );
  assert.equal(await target.locator(".followup-cue").count(), 3);
  await click("暂不跟进", first);
  await button("恢复线索", first).waitFor();
  await page.reload();
  await ready();
  await target
    .locator(".cue-fold summary")
    .filter({ hasText: "暂不跟进的线索" })
    .click();
  await click("恢复线索", first);
  await button("暂不跟进", first).waitFor();
  await widthCheck("follow-up review full width");
  await audit("follow-up review and reset");
  await target.scrollIntoViewIfNeeded();
  await page.locator("#toast").waitFor({ state: "hidden" });
  await capture("work-cues");
  await page.setViewportSize({ width: 360, height: 790 });
  await widthCheck("follow-up evidence on phone");
  await click("拟为行动", second);
  assert.equal(
    await dialog().getByLabel("负责人 1", { exact: true }).inputValue(),
    "",
  );
  assert(await dialog().getByLabel("需要满足前置条件").isChecked());
  assert.match(
    await dialog().getByLabel("行动内容 1").inputValue(),
    /如果工程通過/,
  );
  await dialog().getByLabel("负责人 1", { exact: true }).fill("江岩");
  await dialog().getByLabel("行动内容 1").fill("确认工程验收后通知客户");
  await audit("draft a follow-up with conditions");
  await widthCheck("conditional task review");
  await click("预览任务", dialog());
  await text("确认创建 1 个本地任务").waitFor();
  assert.equal((await get("/v1/product/tasks")).length, count);
  await click("确认创建", dialog());
  await waitClosed();
  await target
    .locator(".cue-fold summary")
    .filter({ hasText: "本段已有任务" })
    .click();
  await button("查看已有任务", second).waitFor();
  const tasks = await get("/v1/product/tasks");
  assert.equal(tasks.length, count + 1);
  assert.equal(tasks.find((t) => t.owner === "江岩").status, "blocked");
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(url + "/#/meetings/sample");
  await ready();
  mark(
    "Chinese follow-up highlights, defer and restore, human assignment, conditional approval and existing task",
  );
}

async function termsJourney(mid) {
  const inspect = () => get("/v1/studio/meetings/" + mid);
  const original = await inspect();
  await click("逐字稿");
  await click("逐处校词");
  await dialog().getByLabel("原词").fill("Battery");
  await dialog().getByLabel("改成").fill("Battery pack");
  await page.setViewportSize({ width: 350, height: 790 });
  await widthCheck("term search form");
  await audit("term search");
  const nearby = dialog().getByLabel("同段还包含（可选）");
  await nearby.fill("unrelated");
  await click("查找位置");
  await dialog()
    .getByText(/没有可替换的位置/)
    .waitFor();
  await click("更换用词");
  await nearby.fill("replacement");
  await click("查找位置");
  await dialog()
    .getByText(/找到 11 处/)
    .waitFor();
  const boxes = dialog().locator(".term-places input[type=checkbox]");
  assert.equal(await boxes.count(), 11);
  assert.equal(await dialog().locator(".term-places input:checked").count(), 0);
  assert(await button("核对更改").isDisabled());
  await click("复听第 8 段");
  await page.waitForFunction(
    () => document.querySelector("dialog audio")?.paused === false,
  );
  await boxes.nth(2).check();
  await widthCheck("terms with media");
  await capture("term-choices");
  await boxes.nth(5).check();
  await click("核对更改");
  assert.equal(await dialog().locator(".term-places del").count(), 2);
  assert.equal(await dialog().locator(".term-places ins").count(), 2);
  assert.equal((await inspect()).revision, original.revision);
  await click("返回选择");
  assert.equal(await dialog().locator(".term-places input:checked").count(), 2);
  await click("核对更改");
  await widthCheck("mobile term preview");
  await audit("term changes before approval");
  await capture("term-review");
  await page.setViewportSize({ width: 1440, height: 900 });
  await click("确认校正 2 处");
  await waitClosed();
  const changed = await inspect();
  assert.equal(changed.revision, original.revision + 1);
  assert.equal(await page.locator(".exchange").count(), 0);
  assert.deepEqual(
    changed.turns.filter((v) => v.edited).map((v) => v.id),
    ["t8", "t46"],
  );
  assert.equal(changed.turns[7].text, "Battery pack replacement cost.");
  assert.equal(changed.turns[7].quote, original.turns[7].quote);
  await page.reload();
  await ready();
  await click("版本记录");
  await text("查看涉及的 2 段发言", dialog()).click();
  await click("回看当前第 46 段");
  await waitClosed();
  await page.locator("#turn-t46.selected").waitFor();
  await click("版本记录");
  await click("撤销这次校词");
  await click("确认撤销", dialog());
  await waitClosed();
  assert.deepEqual((await inspect()).turns, original.turns);
  mark(
    "term corrections: review, seek, confirm two of eleven, refresh and restore",
  );
}

async function timeChoice(post) {
  await page.setViewportSize({ width: 1440, height: 900 });
  const at = new Set([5, 6, 7, 8, 9, 45, 46, 73, 74, 99, 100]);
  const turns = Array.from({ length: 102 }, (_, i) => ({
    timestamp_start: 5 * i,
    timestamp_end: 5 * i + 3,
    text: at.has(i) ? "Battery replacement cost." : "Yes, so let us move on.",
  }));
  const body = {
    title: "材料讨论 · 时间定位",
    parts: [
      {
        format: "json",
        content: JSON.stringify({ turns }),
        name: "clock.json",
      },
    ],
  };
  const proposal = await post("/v1/studio/imports/preview", body);
  const saved = await post("/v1/studio/imports", {
    ...body,
    preview_hash: proposal.preview_hash,
    idempotency_key: "time-choice",
  });
  await page.goto(url + "/#/meetings/" + saved.meeting_id);
  await page.getByRole("heading", { level: 1, name: body.title }).waitFor();
  await page.getByLabel("问答方式").selectOption("local");
  await page
    .getByLabel("输入会议问题")
    .fill("What did we discuss about battery replacement cost?");
  await click("发送问题");
  await button("看看其他时间点").waitFor();
  const refs = page.locator(".exchange .answer-text .cite");
  const order = () =>
    refs.evaluateAll((nodes) => nodes.map((n) => n.dataset.ref));
  const before = await order();
  assert.deepEqual(before.slice(0, 2), ["t8", "t7"]);
  await click("看看其他时间点");
  const changed = await order();
  assert.deepEqual(changed.slice(0, 2), ["t8", "t46"]);
  assert.equal(changed.length, before.length);
  await audit("alternative recording times");
  await capture("other-times");
  await refs.first().click();
  await page.locator(".rail-evidence input[type=file]").setInputFiles({
    name: "clock.wav",
    mimeType: "audio/wav",
    buffer: silentWave(8000, 8000 * 520),
  });
  await click("回听这一句");
  const snip = page.locator(".rail-evidence audio");
  const handle = await snip.elementHandle();
  await page.waitForFunction(
    () => document.querySelector(".rail-evidence audio")?.paused === false,
  );
  assert(
    await handle.evaluate((a) => a.currentTime >= 35 && a.currentTime < 38),
  );
  await click("下一处回答依据");
  assert(await handle.evaluate((a) => a.paused && !a.hasAttribute("src")));
  await handle.dispose();
  assert.match(await page.locator(".quote-turn.selected").innerText(), /03:45/);
  await click("回听这一句");
  await page.waitForFunction(
    () => document.querySelector(".rail-evidence audio")?.paused === false,
  );
  assert(
    await snip.evaluate((a) => a.currentTime >= 225 && a.currentTime < 228),
  );
  await click("返回问答");
  assert.deepEqual(await order(), changed);
  await click("恢复原顺序");
  assert.deepEqual(await order(), before);
  await termsJourney(saved.meeting_id);
  await page.keyboard.press("Control+k");
  await dialog().getByRole("searchbox").fill("Battery replacement");
  const link = dialog().locator(".search-excerpt").first();
  await link.waitFor();
  const uri = "/v1/studio/meetings/" + saved.meeting_id;
  const current = await get(uri);
  await post(uri + "/corrections", {
    source_revision: current.source_revision,
    base_revision: current.revision,
    kind: "text",
    target: "t6",
    value: "Updated product name.",
    idempotency_key: "changed-during-search",
  });
  await link.click();
  await text("发言已更新，请重新查询。").waitFor();
  assert.equal(await page.locator(".archive-match").count(), 0);
  await click("返回搜索结果");
  await dialog().locator(".search-excerpt mark").first().waitFor();
  await dialog().locator(".search-excerpt").first().click();
  await page.locator("#turn-t7.selected .archive-match").waitFor();
  mark(
    "changed text invalidates old search position, fresh search locates the next match",
  );
  await page.goto(url + "/#/meetings/sample");
  await ready();
  mark(
    "optional time diversity, attach audio, stop on next source, restore the old answer",
  );
}

async function writtenJourney() {
  const source = await readFile(
    join(root, "data/examples/studio-markers.md"),
    "utf-8",
  );
  const prior = (await get("/v1/product/tasks")).length;
  await page.setViewportSize({ width: 1440, height: 900 });
  await click("导入会议");
  await dialog().locator("textarea").fill(source);
  await dialog().getByLabel("会议标题").fill("门店试点英文记录");
  await click("预览导入");
  await click("确认导入");
  await page
    .getByRole("heading", { level: 1, name: "门店试点英文记录" })
    .waitFor();
  await page.locator(".written-review summary").click();
  await page
    .locator(".written-review .speech-cue")
    .getByText("多人或群组", { exact: true })
    .waitFor();
  assert.equal(await page.locator(".written-review .speech-cue").count(), 2);
  assert.match(await page.locator(".action-list").innerText(), /mira/);
  await page.getByLabel("筛选书面分工线索").selectOption("written_multiple");
  assert.equal(await page.locator(".written-review .speech-cue").count(), 1);
  await page.setViewportSize({ width: 350, height: 800 });
  await page.locator(".assistant.shown").waitFor({ state: "hidden" });
  await widthCheck("written marker filter");
  await click("核实分工");
  await dialog().getByLabel("负责人 1", { exact: true }).waitFor();
  const owner = dialog().getByLabel("负责人 1", { exact: true });
  assert.equal(await owner.inputValue(), "");
  assert.equal(
    await dialog().getByLabel("行动内容 1").inputValue(),
    "compare the two retry logs.",
  );
  await audit("review unconfirmed written assignment");
  await widthCheck("unconfirmed assignment on phone");
  await capture("marker-choice");
  await click("填写负责人 jo");
  assert.equal(await owner.inputValue(), "jo");
  await dialog().getByLabel("行动内容 1").fill("Compare the two retry logs");
  await click("预览任务", dialog());
  await text("确认创建 1 个本地任务").waitFor();
  assert.equal((await get("/v1/product/tasks")).length, prior);
  await click("确认创建", dialog());
  await waitClosed();
  const created = await get("/v1/product/tasks");
  assert.equal(created.length, prior + 1);
  assert(
    created.some(
      (t) => t.title === "Compare the two retry logs" && t.owner === "jo",
    ),
  );
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(url + "/#/meetings/sample");
  await ready();
  mark(
    "written assignments: no guessed collaborator, explicit owner and one-task approval",
  );
}

async function historicalBrief(post) {
  await page.setViewportSize({ width: 1440, height: 900 });
  const resp = await fetch(url + "/v1/product/projects", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ name: "取件体验升级" }),
  });
  assert.equal(resp.status, 201);
  const project = (await resp.json()).project_id;
  const ids = [];
  const ticket = "demo-studio/kiosk#17";
  for (let i = 1; i <= 15; i++) {
    const day = "2026-01-" + String(i).padStart(2, "0");
    const note =
      "记录第 " + i + " 次进度 https://github.com/demo-studio/kiosk/issues/17";
    const extra =
      i === 1
        ? "\n\n## 会议纪要\n**议题1、门店取件试点**\n会议结论：原则同意在两家门店试行。\n需要先补齐无障碍检查。\n遗留问题：补充验收表。"
        : "";
    const packet = {
      title: "产品周会 · " + String(i).padStart(2, "0"),
      meeting_date: day,
      project_id: project,
      parts: [
        {
          format: "text",
          content:
            (i === 1 ? "何一：我负责整理巡检路线。\n" : "") +
            note +
            extra +
            (i === 15 ? "\n何一：整理巡检路线已完成。" : ""),
        },
      ],
    };
    const plan = await post("/v1/studio/imports/preview", packet);
    const saved = await post("/v1/studio/imports", {
      ...packet,
      preview_hash: plan.preview_hash,
      idempotency_key: "historical" + i,
    });
    ids.push(saved.meeting_id);
  }
  const sourceUrl = "/v1/studio/meetings/" + ids[0];
  const original = await get(sourceUrl);
  const task = {
    source_revision: original.source_revision,
    base_revision: original.revision,
    items: [{ refs: ["t1"], title: "整理巡检路线", owner: "何一" }],
  };
  const approval = await post(sourceUrl + "/tasks/preview", task);
  const created = await post(sourceUrl + "/tasks", {
    ...task,
    preview_hash: approval.preview_hash,
    decision: "approve",
  });
  const prior = await get("/v1/studio/tasks/" + created.task_ids[0]);
  await page.goto(url + "/#/brief/" + project);
  const input = page.locator(".panel-form textarea");
  await input.fill("门店取件试点\n" + ticket);
  await click("生成会前简报");
  await page.locator(".brief-topic").first().waitFor();
  assert.equal(await page.locator(".brief-topic").count(), 2);
  const first = page.locator(".brief-topic").first();
  await first.getByText("历史补查", { exact: true }).waitFor();
  await first.getByText("限制条件", { exact: true }).waitFor();
  await first
    .getByText(/补充验收表/)
    .first()
    .waitFor();
  await page.getByText("所查最早", { exact: true }).waitFor();
  assert.equal(
    await page.locator(".brief-topic").last().locator(".brief-hit").count(),
    12,
  );
  await page.locator(".brief-banner").scrollIntoViewIfNeeded();
  await page.waitForTimeout(250);
  await widthCheck("supplemental evidence");
  await audit("historical preparation");
  await capture("prepare-history");
  await page.setViewportSize({ width: 350, height: 790 });
  await first.scrollIntoViewIfNeeded();
  await widthCheck("brief on mobile");
  await capture("prepare-mobile");
  await first
    .locator(".brief-hit")
    .filter({ hasText: "补充验收表" })
    .first()
    .click();
  await button("返回会前简报").waitFor();
  assert(page.url().includes(ids[0]));
  await click("返回会前简报");
  await button("查看此编号的全部记录").waitFor();
  assert.equal(await input.inputValue(), "门店取件试点\n" + ticket);
  await click("查看此编号的全部记录");
  await dialog()
    .getByText(/15 场含此编号或链接/)
    .waitFor();
  assert.equal(await dialog().locator(".search-section").count(), 15);
  assert.equal(await dialog().getByLabel("搜索范围").inputValue(), project);
  await dialog().locator(".search-excerpt").nth(4).click();
  await page.locator(".archive-match").waitFor();
  await click("返回会前简报");
  await page.locator(".brief-topic").first().waitFor();
  await page.setViewportSize({ width: 1440, height: 900 });
  const readDownload = page.waitForEvent("download");
  await click("下载", page.locator(".brief-body"));
  const exported = await readFile(await (await readDownload).path(), "utf-8");
  assert.match(exported, /补充验收表/);
  assert.match(exported, /另有 3 场/);
  assert.match(exported, /限制条件/);
  assert.doesNotMatch(exported, /整理巡检路线/);
  await click("核对早期任务");
  await click("有后续线索 1");
  await dialog().getByText("整理巡检路线", { exact: true }).waitFor();
  assert.equal(
    await dialog().getByRole("button", { name: "核对进度" }).count(),
    0,
  );
  await page.setViewportSize({ width: 350, height: 790 });
  await widthCheck("earlier project tasks");
  await audit("review older work");
  await capture("earlier-tasks");
  await click("回看后续会议");
  await page.locator(".reviewed-lead").waitFor();
  assert(page.url().includes(ids[14]));
  await click("返回早期任务");
  await button("有后续线索 1").waitFor();
  assert.equal(
    await button("有后续线索 1").getAttribute("aria-pressed"),
    "true",
  );
  await page.keyboard.press("Escape");
  await waitClosed();
  await page.setViewportSize({ width: 1440, height: 900 });
  const next = await get("/v1/studio/tasks/" + created.task_ids[0]);
  assert(next.version === prior.version && next.status === prior.status);
  mark(
    "earlier local action opens its current follow-up and returns without a write",
  );

  await page.locator(".panel-form details summary").click();
  const box = page.locator(".scope-list").getByRole("checkbox").first();
  await box.check();
  assert(await page.getByLabel("按议题补查更早的会议").isDisabled());
  assert.equal(await page.locator(".brief-topic").count(), 0);
  await click("生成会前简报");
  await page
    .locator(".brief-scope")
    .getByText(/仅查手动指定的 1 场/)
    .waitFor();
  assert.equal(
    await page.locator(".brief-topic").last().locator(".brief-hit").count(),
    1,
  );
  assert.equal(await button("查看此编号的全部记录").count(), 0);
  assert.equal(await button("核对早期任务").count(), 0);
  await input.fill("新议题");
  assert.equal(await page.locator(".brief-topic").count(), 0);
  await page.goto(url + "/#/meetings/sample");
  await ready();
  mark(
    "preparation: 15 sessions, explicit field and condition, issue drilldown, return, download and manual scope",
  );
}

async function agendaJourney() {
  await page.setViewportSize({ width: 1440, height: 900 });
  const source = await readFile(
    join(root, "data/examples/studio-topics.md"),
    "utf-8",
  );
  await click("导入会议");
  await dialog().locator("textarea").fill(source);
  await dialog().getByLabel("会议标题").fill("门店体验评审");
  await click("预览导入");
  await click("确认导入");
  await page.locator(".agenda-board").waitFor();
  assert.equal(await page.locator(".agenda-item").count(), 4);
  await page.locator(".agenda-title").first().click();
  await page
    .locator(".agenda-detail")
    .first()
    .getByText(/未通过前保持关闭/)
    .waitFor();
  await page.getByLabel("问答方式").selectOption("local");
  await page.getByLabel("输入会议问题").fill("议题1和议题2分别有什么结论？");
  await click("发送问题");
  const first = page.locator(".exchange").last();
  await first.locator(".answer-text").first().waitFor();
  assert.match(await first.locator(".answer-text").nth(1).innerText(), /暂缓/);
  await page.locator("#toast").waitFor({ state: "hidden" });
  await page.locator(".agenda-item[open]").waitFor();
  assert.equal(
    await page.locator(".agenda-item").nth(2).getByText("核对条件").count(),
    0,
  );
  await widthCheck("topic evidence");
  await capture("topic-evidence");
  await audit("topic evidence");
  const sources = await first
    .locator(".answer-text .cite")
    .evaluateAll((nodes) => [
      ...new Map(
        nodes.map((n) => [
          n.dataset.ref,
          n.title.split(" · ").slice(1).join(" · "),
        ]),
      ).values(),
    ]);
  assert(sources.length >= 3 && sources.some((t) => t.includes("暂缓")));
  await first.locator(".answer-text .cite").first().click();
  await page
    .locator(".quote-turn.selected")
    .getByText(/两家门店/)
    .waitFor();
  const rail = page.locator(".rail-evidence");
  assert(await button("上一处回答依据").isDisabled());
  assert.equal(
    await rail.getByText("回答依据 1 / " + sources.length).count(),
    1,
  );
  await page.setViewportSize({ width: 350, height: 784 });
  for (let i = 1; i < sources.length; i++) {
    await click("下一处回答依据");
    await rail
      .getByText("回答依据 " + (i + 1) + " / " + sources.length)
      .waitFor();
    assert.equal(
      await rail.locator(".quote-turn.selected p").first().innerText(),
      sources[i],
    );
  }
  assert(await button("下一处回答依据").isDisabled());
  assert.match(await rail.locator(".selected").innerText(), /未通过前保持关闭/);
  await widthCheck("cycle answer sources");
  await audit("answer sources");
  await capture("answer-sources");
  for (let i = 1; i < sources.length; i++) await click("上一处回答依据");
  assert.match(await rail.locator(".selected").innerText(), /两家门店/);
  await page.setViewportSize({ width: 1440, height: 900 });
  await click("返回问答");
  await page.getByLabel("输入会议问题").fill("议题1「离线条码打印」的结论？");
  await click("发送问题");
  await page
    .locator(".exchange")
    .last()
    .getByText(/编号与标题无法同时对应/)
    .waitFor();
  await click("导出");
  assert(!(await dialog().getByLabel("附各议题记录").isChecked()));
  await dialog().getByLabel("附各议题记录").check();
  await dialog()
    .locator("pre")
    .getByText(/逐项记录/)
    .waitFor();
  await dialog().getByLabel("另存为遮盖副本").check();
  await dialog().getByLabel("导出遮盖词").fill("条码");
  await dialog()
    .locator("pre")
    .getByText(/〔已遮盖〕/)
    .waitFor();
  assert(!/条码/.test(await dialog().locator("pre").innerText()));
  await click("取消", dialog());
  await page.setViewportSize({ width: 360, height: 790 });
  await click("收起助手");
  await page.getByLabel("筛选议题").selectOption("follow");
  assert.equal(await page.locator(".agenda-item").count(), 2);
  await page.getByLabel("搜索议题").fill("断网");
  assert.equal(await page.locator(".agenda-item").count(), 1);
  await page.locator(".agenda-title").click();
  await widthCheck("filtered topics on mobile");
  await capture("topic-mobile");
  await page.setViewportSize({ width: 1440, height: 900 });
  mark(
    "agenda retrieval, title mismatch, conditions, citation, filters and masked opt-in",
  );
}

async function collectionJourney(real = false) {
  const archive = [
    "# 研发周会年度会议纪要",
    "",
    "## 2025-03-04 研发例会",
    "最终决定先完成试用。",
    "2025-03-07 之前完成测试。",
    "## 2025-03-11 研发例会",
    "因假期冲突，会议顺延一周。",
    "",
    "## 2025-03-18 研发例会",
    "阶段总结。",
  ].join("\n");
  await page.setViewportSize({ width: 1440, height: 900 });
  const count = async () => (await get("/v1/studio/library")).meetings.length;
  const before = await count();
  await click("导入会议");
  if (real) {
    usingPublic = true;
    const manifest = JSON.parse(
      await readFile(
        join(root, "docs/studio/field-validation/community-files.json"),
        "utf8",
      ),
    );
    const entry = manifest.release.files[1];
    const buffer = await readFile(
      join(
        root,
        "data/local/studio-next-20261226/community/documents/release/" +
          entry[1] +
          ".txt",
      ),
    );
    assert.equal(buffer.length, entry[2]);
    const { createHash } = await import("node:crypto");
    assert(
      createHash("sha1")
        .update("blob " + buffer.length + "\0")
        .update(buffer)
        .digest("hex") === entry[1],
    );
    await click("导入文件");
    await dialog()
      .locator("input[type=file]")
      .setInputFiles({ name: "archive.txt", mimeType: "text/plain", buffer });
  } else {
    await dialog().locator("textarea").fill(archive);
  }
  await click("按会议拆分");
  await button("预览所选会议").waitFor();
  const total = real ? 27 : 2;
  assert.equal(await count(), before);
  if (!real) {
    await text("已选 2 / 3 段", dialog()).waitFor();
    await widthCheck("collection split desktop");
    await capture("collection");
    await audit("collection");
    await dialog().getByLabel("只看有提醒的段落").check();
    assert.equal(await dialog().locator(".collection-item").count(), 1);
    await dialog().getByLabel("只看有提醒的段落").uncheck();
    await dialog()
      .getByLabel("标题 · 第 1 行", { exact: true })
      .fill("独立周会甲");
    await dialog()
      .getByLabel("标题 · 第 9 行", { exact: true })
      .fill("独立周会乙");
    await click("调整边界");
    await click("从第 5 行分场");
    await click("应用边界");
    await text("已选 3 / 4 段", dialog()).waitFor();
    await click("调整边界");
    await click("合并第 5 行到上段");
    await click("应用边界");
    await text("已选 2 / 3 段", dialog()).waitFor();
    assert.equal(
      await dialog().getByLabel("标题 · 第 9 行").inputValue(),
      "独立周会乙",
    );
    await dialog()
      .getByLabel("标题 · 第 1 行", { exact: true })
      .fill("独立周会甲");
    await page.setViewportSize({ width: 360, height: 790 });
    await widthCheck("mobile split preview");
    await capture("collection-mobile");
  } else {
    await text("已选 27 / 27 段", dialog()).waitFor();
    await click("下一页", dialog());
    await dialog().locator("details summary").first().click();
    await dialog().locator("pre.preview").first().waitFor();
  }
  await click("预览所选会议");
  await button("确认分场导入").waitFor();
  assert.equal(await dialog().locator(".collection-result").count(), total);
  assert.equal(await count(), before);
  await widthCheck("collection confirmation");
  await click("返回调整");
  await click("预览所选会议");
  const req = page.waitForRequest(
    (r) => r.url() === url + "/v1/studio/collections",
  );
  await click("确认分场导入");
  await waitClosed();
  const payload = (await req).postDataJSON();
  assert.equal(await count(), before + total);
  const repeated = await (
    await fetch(url + "/v1/studio/collections", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(payload),
    })
  ).json();
  assert(repeated.replayed && repeated.meetings.length === total);
  assert.equal(await count(), before + total);
  if (!real) {
    const second = await get(
      "/v1/studio/meetings/" + repeated.meetings[1].meeting_id,
    );
    assert.equal(second.title, "独立周会乙");
    assert.equal(second.meeting_date, "2025-03-18");
    assert(!JSON.stringify(second.turns).includes("试用"));
    assert(!JSON.stringify(second.turns).includes("假期"));
  }
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(url + "/#/meetings/sample");
  await ready();
  mark(
    real
      ? "public annual engineering record: 27 reviewed meetings, source evidence and retry"
      : "collection: calendar, exclusions, explicit boundary editing, scoped content and atomic retry",
  );
}

async function audioJourney(real) {
  await page.setViewportSize({ width: 1440, height: 900 });
  const length = 129,
    rate = 16000;
  const audio = silentWave(rate, rate * length);
  const title = real ? "录音回听验证" : "录音导入流程";
  if (real) {
    usingPublic = true;
    const clip = spawnSync(
      python,
      ["-m", "scripts.public_eval.speech_fixture"],
      {
        cwd: root,
        env: {
          PATH: process.env.PATH,
          HOME: temp,
          PYTHONPATH: join(root, "src"),
          PYTHONUTF8: "1",
        },
        maxBuffer: rate * 2 * length + 1024,
      },
    );
    assert(
      clip.status === 0 && clip.stdout.length === audio.length - 44,
      "verified PCM fixture",
    );
    clip.stdout.copy(audio, 44);
  } else {
    await page.route(url + "/v1/studio/library", async (route) => {
      const response = await route.fetch();
      const data = await response.json();
      data.speech = {
        modes: ["auto"],
        seconds: 96,
        sample_rate: 16000,
        credits: ["转写测试替身"],
      };
      await route.fulfill({ response, json: data });
    });
    await page.reload();
    await ready();
  }
  const calls = [];
  const routePattern = url + "/v1/studio/imports/audio*";
  await page.route(routePattern, async (route) => {
    const req = route.request(),
      body = req.postDataBuffer();
    const more = new URL(req.url()).searchParams.get("more") === "true";
    calls.push({
      bytes: body?.length,
      mime: req.headers()["content-type"],
      more,
    });
    if (real) return route.continue();
    const packet = {
      studio_audio: "v1",
      mode: "auto",
      duration: more ? 80 : 49,
      cues: more
        ? [
            { start: 0.5, end: 2, text: "今天先核对测试数字。" },
            { start: 4, end: 6, text: "我来统计。" },
          ]
        : [{ start: 1, end: 5, text: "周宁负责整理报名表。" }],
    };
    if (calls.length === 2) {
      await delay(750);
      if (calls.length === 2) return route.abort().catch(() => {});
    }
    return route.fulfill({ json: packet }).catch(() => {});
  });
  const n = (await get("/v1/studio/library")).meetings.length;
  const tasks = (await get("/v1/product/tasks")).length;
  await click("导入会议");
  await click("录音转写");
  await dialog().locator("input[type=file]").setInputFiles({
    name: "meeting.wav",
    mimeType: "audio/wav",
    buffer: audio,
  });
  await dialog().locator("audio").waitFor();
  await dialog().getByLabel("会议标题").fill(title);
  await page.setViewportSize({ width: 360, height: 790 });
  await widthCheck("audio picker");
  if (!real) {
    await audit("audio picker");
    await capture("audio-picker");
  }
  assert.equal(calls.length, 0);
  await click("开始本机转写");
  if (!real) {
    await page.waitForFunction(() =>
      document.querySelector(".audio-status")?.textContent.includes("01:20"),
    );
    await click("暂停");
    await button("继续转写").waitFor();
    await click("继续转写");
  }
  await button("预览导入").waitFor({ timeout: real ? 145000 : 8500 });
  assert.equal((await get("/v1/studio/library")).meetings.length, n);
  assert.equal(calls.filter((x) => x.more).length, 1);
  assert(
    calls.every(
      (x) =>
        x.mime === "application/vnd.meetingstudio.pcm16" &&
        x.bytes > 0 &&
        x.bytes <= 3072000,
    ),
  );
  assert.equal(calls[0].bytes, 3072000);
  assert.equal(calls.at(-1).more, false);
  await widthCheck("audio draft");
  await click("选择录音范围 · meeting.wav");
  await click("从第 2 段起");
  await click("到第 2 段止");
  await widthCheck("mobile selection");
  if (!real) {
    await audit("recording range");
    await capture("recording-range");
  }
  await click("应用选段");
  const previewRequest = page.waitForRequest(
    (req) => req.url() === url + "/v1/studio/imports/preview",
  );
  await click("预览导入");
  const sent = (await previewRequest).postDataJSON();
  const selected = JSON.parse(sent.parts[0].content);
  assert.equal(selected.cues.length, 1);
  assert.equal(selected.selection.start, selected.cues[0].start);
  assert.equal(selected.selection.end, selected.cues[0].end);
  assert.equal(selected.duration, length);
  assert.deepEqual(Object.keys(sent.parts[0]).sort(), [
    "content",
    "format",
    "name",
  ]);
  if (!real) {
    assert(!JSON.stringify(sent).includes("测试数字"));
    assert(!JSON.stringify(sent).includes("周宁"));
  }
  await dialog()
    .getByText(/仅导入/)
    .waitFor();
  await click("返回编辑");
  await click("选择录音范围 · meeting.wav");
  await click("恢复全段");
  await click("应用选段");
  await click("预览导入");
  await dialog()
    .getByText(/未判定说话人/)
    .waitFor();
  await click("确认导入");
  await page.getByRole("heading", { name: title, level: 1 }).waitFor();
  await page.locator(".media-box audio").waitFor();
  await widthCheck("mobile bound recording");
  await page.locator(".recording-status summary").click();
  await click("回听空档");
  await page.waitForFunction(
    () => !document.querySelector(".media-box audio").paused,
  );
  await page.locator(".media-box audio").evaluate((n) => n.pause());
  await page.setViewportSize({ width: 1440, height: 900 });
  const mid = page.url().split("/").at(-1);
  const doc = await get("/v1/studio/meetings/" + mid);
  assert.equal(doc.parts[0].recording.duration, length);
  if (!real) {
    assert.equal(doc.minutes.actions.length, 0);
    assert.equal(doc.minutes.recording_checks.length, 2);
    await page.locator(".speech-review summary").click();
    await text("缺少具体事项").waitFor();
    await text("负责人未核实").waitFor();
    await page
      .locator(".speech-cue")
      .first()
      .getByRole("button", { name: "复听", exact: true })
      .click();
    assert.match(await dialog().innerText(), /今天先核对测试数字/);
    assert(!/周宁/.test(await dialog().innerText()));
    await click("复听本段");
    await page.waitForFunction(
      () => !document.querySelector("dialog audio").paused,
    );
    await click("暂停复听");
    await audit("hearing unconfirmed action");
    await capture("recording-action");
    await click("关闭窗口");
    await waitClosed();
    await page.locator(".speech-cue .cite").first().click();
    const rail = page.locator(".rail-evidence");
    assert.match(
      await rail.locator(".quote-turn.selected").innerText(),
      /我来统计/,
    );
    assert.match(await rail.innerText(), /核对测试数字/);
    assert.doesNotMatch(await rail.innerText(), /周宁/);
    assert.equal(await rail.locator(".answer-sources").count(), 0);
    await page.setViewportSize({ width: 350, height: 780 });
    const snip = rail.locator("audio");
    await snip.waitFor({ state: "attached" });
    assert(await snip.evaluate((a) => a.paused));
    const listening = () =>
      page.waitForFunction(
        () => document.querySelector(".rail-evidence audio")?.paused === false,
      );
    await click("回听这一句");
    await listening();
    assert(await snip.evaluate((a) => a.currentTime >= 4 && a.currentTime < 6));
    await page.waitForFunction(
      () => document.querySelector(".rail-evidence audio")?.paused,
    );
    assert(
      await snip.evaluate((a) => a.currentTime >= 5.9 && a.currentTime <= 6.3),
    );
    await widthCheck("listen to a citation");
    await audit("listen to a citation");
    await capture("answer-listen");
    const old = await snip.elementHandle();
    await click("前后各听 3 秒");
    await listening();
    assert(await snip.evaluate((a) => a.currentTime >= 1 && a.currentTime < 4));
    await click("返回问答");
    assert(
      await old.evaluate(
        (a) => a.paused && !a.isConnected && !a.getAttribute("src"),
      ),
    );
    await old.dispose();
    await page.setViewportSize({ width: 1440, height: 900 });
    mark("recording citation: time bounds, gap, listen, stop on leaving");
  }
  assert(
    doc.turns.length >= 3 &&
      doc.turns.every(
        (t, i) =>
          !t.speaker &&
          t.start >= 0 &&
          t.end <= length &&
          t.end > t.start &&
          (!i || doc.turns[i - 1].end <= t.start),
      ),
  );
  assert(doc.turns.at(-1).start >= 80);
  await click("逐字稿");
  await button("校正发言").first().click();
  await click("前后各听 3 秒");
  await page.waitForFunction(
    () => !document.querySelector("dialog audio").paused,
  );
  await click("暂停复听");
  if (!real) {
    await audit("listening");
    await capture("audio-review");
  }
  await dialog().getByLabel("发言内容").fill("这是一段人工复听后的校正。");
  await click("保存校正");
  await waitClosed();
  await page.locator(".media-box audio").waitFor();
  await page.locator(".speaker-name").first().click();
  await dialog().getByLabel("显示名称").fill("演练发言人");
  await click("同时标注其他段");
  assert(await button("预览标注").isDisabled());
  assert.equal(
    await dialog().locator("input[type=checkbox]:checked").count(),
    0,
  );
  await click("复听第 2 段");
  await dialog().locator("input[type=checkbox]").first().check();
  if (!real) {
    await audit("explicit speaker selection");
    await page.setViewportSize({ width: 360, height: 790 });
    await widthCheck("mobile speaker selection");
    await capture("multiple-speakers");
    await page.setViewportSize({ width: 1440, height: 900 });
  }
  await click("预览标注");
  assert.equal(
    (await get("/v1/studio/meetings/" + mid)).turns[0].speaker,
    null,
  );
  await click("确认标注 2 段");
  await waitClosed();
  const named = await get("/v1/studio/meetings/" + mid);
  assert.equal(named.turns[0].speaker, "演练发言人");
  assert.equal(named.turns[1].speaker, "演练发言人");
  assert.equal(named.turns[2].speaker, null);
  await click("版本记录");
  await click("撤销这组标注");
  await click("确认撤销");
  await waitClosed();
  const undone = await get("/v1/studio/meetings/" + mid);
  assert(undone.turns.every((t) => t.speaker === null));
  assert(undone.turns[0].edited);
  await page.reload();
  await ready();
  assert.equal(await page.locator(".media-box audio").count(), 0);
  const edited = await get("/v1/studio/meetings/" + mid);
  assert(
    edited.turns[0].edited &&
      edited.turns[0].quote === doc.turns[0].quote &&
      edited.turns[0].start === doc.turns[0].start,
  );
  assert.equal((await get("/v1/product/tasks")).length, tasks);
  await page.unroute(routePattern);
  if (!real) await page.unroute(url + "/v1/studio/library");
  record.audio = {
    real,
    seconds: length,
    turns: doc.turns.length,
    requests: calls.length,
  };
  mark(
    real
      ? "public offline PCM, seek, gaps, playback, source-preserving edit and reload"
      : "audio UI with mocked PCM, pause and resume, time offsets, seek, corrections and ephemeral attachment",
  );
}

try {
  for (let i = 0; i < 160; i++) {
    if (server.exitCode !== null) throw Error("temporary server stopped");
    try {
      record.version = (await get("/health")).version;
      break;
    } catch {
      await delay(150);
    }
  }
  assert(record.version);
  browser = await chromium.launch({
    headless: true,
    executablePath: process.env.PW_EXECUTABLE_PATH || undefined,
  });
  record.browser = browser.version();
  page = await open({ width: 1440, height: 900 });
  await page.goto(url);
  await ready();
  assert.deepEqual((await get("/v1/studio/library")).meetings, []);
  await widthCheck("1440×900 sample");
  await capture("desktop");
  await audit("sample");
  await click("导入会议");
  await dialog().locator("textarea").fill("中途关闭后依然可找回的合成文稿。");
  await page.keyboard.press("Escape");
  await click("导入会议");
  await click("恢复上次输入");
  assert.equal(
    await dialog().locator("textarea").inputValue(),
    "中途关闭后依然可找回的合成文稿。",
  );
  await dialog().locator("textarea").fill("");
  await click("取消", dialog());
  assert.deepEqual((await get("/v1/studio/library")).meetings, []);
  mark("recover a dismissed import from memory without storing the transcript");
  await click("谁负责哪些行动？");
  await page.locator(".answer-text").first().waitFor();
  assert.match(await page.locator(".messages").innerText(), /周航/);
  await page.locator(".answer-text .cite").first().click();
  await page.locator(".quote-turn.selected").waitFor();
  await click("查看逐字稿");
  await page.locator(".transcript-item.selected").waitFor();
  await click("会议纪要");
  await click("返回问答");
  mark("sample preview, local Q&A and citation navigation");
  await page.getByLabel("问答方式").selectOption("local");
  await page
    .getByLabel("输入会议问题")
    .fill("用户灰度开放的比例是 70% 还是 80%？");
  await click("发送问题");
  const recent = page.locator(".exchange").last();
  await recent.getByText(/未逐字出现「70%」「80%」/).waitFor();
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
  await click("复制回答", recent);
  const copied = await page.evaluate(
    () => document.documentElement.dataset.copied,
  );
  assert.match(copied, /未逐字出现「70%」「80%」/);
  assert.match(copied, /\d{2}:\d{2} · 第 /);
  const questionDraft = "下一条还没想好";
  await page.getByLabel("输入会议问题").fill(questionDraft);
  await widthCheck("number warning");
  await capture("numbers-in-answer");
  await audit("number warning");
  const localRequest = page.waitForRequest((req) => req.url().endsWith("/ask"));
  await click("用原问题谨慎查证", recent);
  const recheckPacket = (await localRequest).postDataJSON();
  assert(recheckPacket.strict && !recheckPacket.semantic);
  assert.equal(recheckPacket.question, "用户灰度开放的比例是 70% 还是 80%？");
  await recent.getByText(/未逐字找到/).waitFor();
  assert.equal(
    await page.getByLabel("输入会议问题").inputValue(),
    questionDraft,
  );
  assert.equal(await page.getByLabel("问答方式").inputValue(), "local");
  await page.getByLabel("输入会议问题").fill("");
  await page.getByLabel("问答方式").selectOption("strict");
  mark(
    "unmatched numbers travel with copied timestamps, strict follow-up preserves the unsent draft",
  );
  await recent.getByText(/未逐字找到/).waitFor();
  assert.match(await recent.innerText(), /「70%」「80%」/);
  assert.equal(await recent.locator(".answer-text").count(), 0);
  await recent.locator("details summary").click();
  assert.match(await recent.innerText(), /10%/);
  await widthCheck("structured verification and evidence gap");
  await capture("cautious");
  await audit("cautious lookup");
  await recent.locator(".small-card .cite").first().click();
  await page.locator(".quote-turn.selected").waitFor();
  assert.match(await page.locator(".quote-turn.selected").innerText(), /10%/);
  await click("返回问答");
  await page
    .getByLabel("输入会议问题")
    .fill("用户灰度开放的比例是 10% 还是 90%？");
  await click("发送问题");
  await recent.getByText(/未逐字找到「90%」/).waitFor();
  await recent
    .getByRole("button", { name: /查看「10%」出现的位置/ })
    .first()
    .click();
  await page.locator(".quote-turn.selected mark").waitFor();
  assert.equal(
    await page.locator(".quote-turn.selected mark").innerText(),
    "10%",
  );
  await widthCheck("cited literal highlight");
  await click("返回问答");
  await recent.locator(".literal-checks").waitFor();
  await widthCheck("side by side literal matches");
  await audit("literal evidence links");
  await capture("literal-checks");
  await page.getByLabel("问答方式").selectOption("local");
  mark("cautious check, missing numeric alternatives and source lookup");
  await page
    .getByLabel("输入会议问题")
    .fill("灰度用户清单由谁整理？启动时长优化报告什么时候交？");
  await click("发送问题");
  await recent.locator(".question-parts summary").click();
  assert.equal(await recent.locator(".part-query").count(), 2);
  const asked = await page.locator(".exchange").count();
  await recent.getByRole("button", { name: "编辑第 2 个小问" }).click();
  assert.equal(
    await page.getByLabel("输入会议问题").inputValue(),
    "启动时长优化报告什么时候交？",
  );
  assert.equal(await page.locator(".exchange").count(), asked);
  await recent.getByRole("button", { name: "编辑第 1 个小问" }).click();
  assert.equal(
    await page.getByLabel("输入会议问题").inputValue(),
    "启动时长优化报告什么时候交？",
  );
  await widthCheck("compound question parts");
  await page.getByLabel("输入会议问题").fill("");
  await audit("question parts");
  await capture("compound");
  mark(
    "edit one question without overwriting an unsent draft or submitting it",
  );
  await click("保存示例", page.locator(".topbar"));
  await page.waitForURL("**/#/meetings/m_*");
  await button("收藏会议").waitFor();
  await slot("approve_three_suggestions", async () => {
    await click("核对并创建");
    await dialog().getByLabel("负责人 1").fill("李欣");
    await click("预览任务");
    await text("确认创建 3 个本地任务").waitFor();
    assert.equal((await get("/v1/product/tasks")).length, 0);
    await click("确认创建");
    await waitClosed();
    await button("查看跟进").waitFor();
  });
  const tasks = await get("/v1/product/tasks");
  assert.equal(tasks.length, 3);
  assert(tasks.some((t) => t.owner === "李欣"));
  await click("查看跟进");
  await page.locator(".task-line").first().click();
  await dialog().getByLabel("当前状态").selectOption("in_progress");
  await click("保存进度");
  await waitClosed();
  await page.reload();
  await page.locator(".task-line").first().waitFor();
  assert(
    (await get("/v1/product/tasks")).some(
      (t) => t.status === "in_progress" && t.history.length === 1,
    ),
  );
  await widthCheck("1440×900 tasks");
  await capture("tasks");
  await audit("tasks");
  mark("review before atomic approval, progress and reload");
  await click("项目空间");
  await click("新建项目");
  await dialog().getByLabel("项目名称").fill("灰度计划");
  await click("创建项目");
  await click("关联已有会议");
  await click("关联会议");
  await waitClosed();
  await text("拾光 App 2.4 发布评审", page.locator("#main")).waitFor();
  const content =
    "1\n00:00:00,000 --> 00:00:01,000\nSpeaker 1：最终决定保留首页入口。\n\n2\n00:00:01,500 --> 00:00:02,000\nSpeaker 2：我负责提交文稿。";
  await click("导入会议", page.locator("#main"));
  await click("导入文件");
  await dialog()
    .locator("input[type=file]")
    .setInputFiles([
      {
        name: "评审.srt",
        mimeType: "text/plain",
        buffer: Buffer.from(content),
      },
      {
        name: "补充.vtt",
        mimeType: "text/vtt",
        buffer: Buffer.from(
          "WEBVTT\n\n00:00.020 --> 00:01.000\n<v Speaker 1>本期的风险是安卓适配时间不足。北区转化率增长8%，南区转化率增长12%。</v>\n\n00:01.020 --> 00:02.000\n<v 李欣>整理灰度用户清单已经完成。</v>",
        ),
      },
    ]);
  await dialog().getByLabel("会议标题").fill("第二次灰度评审");
  await dialog().getByLabel("会议日期").fill("2026-12-28");
  await click("预览导入");
  await text("2 个来源").waitFor();
  await click("确认导入");
  await page
    .locator("h1")
    .getByText("第二次灰度评审", { exact: true })
    .waitFor();
  assert.equal(await page.locator(".chapter-row").count(), 2);
  await click("仅询问第 2 节");
  await page.getByLabel("输入会议问题").fill("有哪些风险？");
  await click("发送问题");
  await page.locator(".answer-text").first().waitFor();
  assert.match(await page.locator(".messages").innerText(), /安卓/);
  assert.doesNotMatch(await page.locator(".messages").innerText(), /报告/);
  await click("查整场");
  await page.locator(".chapter-link").last().click();
  await page.locator(".transcript-item.selected").waitFor();
  assert.match(
    await page.locator(".transcript-item.selected .turn-text").innerText(),
    /安卓/,
  );
  await page.getByLabel("跳到章节").selectOption("t1");
  await page.locator("#turn-t1.selected").waitFor();
  await click("会议纪要");
  await audit("chapter navigation and scoped answer");
  await click("导出");
  await dialog().getByLabel("附分段导航").check();
  await dialog()
    .locator("pre")
    .getByText(/分段导航/)
    .waitFor();
  await click("取消", dialog());
  mark(
    "file chapters, scoped Q&A, transcript jump and opt-in navigation export",
  );
  await click("核对进度");
  await capture("followup");
  assert.equal(
    (await get("/v1/product/tasks")).filter((t) => t.status === "completed")
      .length,
    0,
  );
  await click("确认更新为已完成");
  await waitClosed();
  await text("已确认 · 已完成").waitFor();
  const updated = await get("/v1/product/tasks");
  assert.equal(updated.length, 3);
  assert.equal(updated.filter((t) => t.status === "completed").length, 1);
  mark("confirmed follow-up updates original task without duplication");
  await page.locator(".timeline input[type=file]").setInputFiles({
    name: "silent.wav",
    mimeType: "audio/wav",
    buffer: silentWave(),
  });
  await page.locator("audio").waitFor();
  await click("逐字稿");
  await page.locator(".turn-meta .code").nth(1).click();
  await page.waitForFunction(
    () => Math.abs(document.querySelector("audio")?.currentTime - 1.5) < 0.05,
  );
  await page.locator(".speaker-name").first().click();
  await dialog().getByLabel("显示名称").fill("程林");
  await click("保存姓名");
  await waitClosed();
  assert.equal(
    await page.locator(".speaker-name").filter({ hasText: "程林" }).count(),
    2,
  );
  await page
    .locator(".turn-meta")
    .nth(1)
    .getByRole("button", { name: "校正发言" })
    .click();
  await dialog().getByLabel("发言内容").fill("我负责提交测试报告。");
  await click("保存校正");
  await waitClosed();
  await page
    .locator(".turn-text")
    .getByText("我负责提交测试报告。", { exact: true })
    .waitFor();
  await click("标记发言", page.locator(".turn-meta").first());
  await button("取消标记").waitFor();
  await click("笔记");
  await page
    .locator(".tab-body textarea")
    .fill("下次讨论，不能出现在默认分享稿。");
  await click("保存笔记");
  await text("已保存到工作区").waitFor();
  await click("导出");
  await dialog()
    .locator("pre")
    .getByText(/会议摘要/)
    .waitFor();
  assert(!(await dialog().locator("pre").innerText()).includes("默认分享稿"));
  await dialog().getByLabel("文件类型").selectOption("vtt");
  await dialog()
    .locator("pre")
    .getByText(/WEBVTT/)
    .waitFor();
  const pending = page.waitForEvent("download");
  await click("下载文件");
  const file = await pending;
  const vtt = await readFile(await file.path(), "utf8");
  assert.match(vtt, /程林/);
  assert.match(vtt, /提交测试报告/);
  assert(!vtt.includes("安卓适配"));
  await click("取消", dialog());
  mark(
    "ordered file ingest, local media seek, corrections, private notes and timed export",
  );
  await click("纪要核对");
  await page
    .locator(".tab-body textarea")
    .fill("最终决定保留首页入口。\n采购预算是五万元。");
  await click("本地核对");
  await page.locator(".check-item").first().waitFor();
  assert.match(await page.locator(".check-results").innerText(), /依据不足/);
  await click("保留原句");
  await button("恢复核对").waitFor();
  await page
    .locator(".tab-body textarea")
    .fill("- 🙂 北区转化率增长12%，南区转化率增长8%。");
  await click("本地核对");
  await page.locator(".quantity-issue").first().waitFor();
  assert.equal(await page.locator(".quantity-issue").count(), 2);
  assert.equal(
    await page.locator(".check-item mark").first().innerText(),
    "增长12%",
  );
  await page.locator(".quantity-issue .cite").first().click();
  await page.locator(".quote-turn.selected mark").waitFor();
  assert.equal(
    await page.locator(".quote-turn.selected mark").innerText(),
    "增长8%",
  );
  await click("返回问答");
  await page
    .locator(".tab-body textarea")
    .fill("- 北区转化率增长12%，南区转化率增长8%。");
  await click("本地核对");
  await page
    .locator(".quantity-label")
    .getByText("北区转化率", { exact: true })
    .waitFor();
  await page
    .locator(".quantity-label")
    .getByText("南区转化率", { exact: true })
    .waitFor();
  await click("采纳修订");
  assert.equal(
    await page.locator(".check-results .preview").innerText(),
    "- 北区转化率增长8%，南区转化率增长12%。",
  );
  await widthCheck("quantity swap repair");
  await audit("numeric review");
  await capture("numeric-review");
  await click("撤销采纳");
  assert.match(
    await page.locator(".check-results .preview").innerText(),
    /北区转化率增长12%/,
  );
  mark("numeric binding, character offsets, direct source, accept and undo");
  await page.keyboard.press("Control+k");
  const searchQuery = dialog().getByRole("searchbox");
  await searchQuery.fill("测试报告");
  await dialog().locator(".search-excerpt mark").first().waitFor();
  await dialog()
    .getByText(/场包含原词/)
    .waitFor();
  await dialog().getByText("按会议日期筛选").click();
  await dialog().getByLabel("开始日期").fill("2099-01-02");
  await dialog().getByText("当前范围没有逐字命中的会议").waitFor();
  await dialog().getByLabel("结束日期").fill("2099-01-01");
  await dialog().getByText("开始日期不能晚于结束日期。").waitFor();
  await click("清除日期", dialog());
  await dialog().locator(".search-excerpt mark").first().waitFor();
  await audit("archive and exact hits");
  await capture("archive-results");
  await page.setViewportSize({ width: 350, height: 790 });
  await widthCheck("mobile archive search");
  await capture("archive-mobile");
  await dialog().locator(".search-excerpt").first().click();
  await page.locator(".transcript-item.selected mark.archive-match").waitFor();
  assert.equal(
    await page
      .locator(".transcript-item.selected mark.archive-match")
      .innerText(),
    "测试报告",
  );
  assert(!decodeURIComponent(page.url()).includes("测试报告"));
  assert.equal(await page.locator(".assistant.shown").count(), 0);
  await capture("archive-match");
  await click("返回搜索结果");
  assert.equal(await searchQuery.inputValue(), "测试报告");
  await click("相关线索", dialog());
  await dialog()
    .getByText(/相关线索按日期/)
    .waitFor();
  await click("查原词", dialog());
  await dialog()
    .getByText(/场包含原词/)
    .waitFor();
  await page.keyboard.press("Escape");
  await waitClosed();
  await page.setViewportSize({ width: 1440, height: 900 });
  mark(
    "scoped archive search, date range, highlight, restore and related mode",
  );
  await click("会前简报");
  await page.locator(".panel-form textarea").fill("首页\n安卓");
  await click("生成会前简报");
  await page.locator(".brief-hit").first().waitFor();
  assert.match(await page.locator(".brief-banner").innerText(), /2 \/ 2/);
  await widthCheck("1440×900 brief");
  await capture("brief");
  await audit("brief");
  mark("pre-publication check, cross-meeting search and project briefing");

  const libraryBefore = await get("/v1/studio/library");
  const oldTask = libraryBefore.tasks.find(
    (t) => t.project_id && ["open", "in_progress"].includes(t.status),
  );
  assert(oldTask);
  const nextPacket = {
    title: "重复行动核对",
    project_id: oldTask.project_id,
    meeting_date: "2027-01-02",
    parts: [
      {
        format: "text",
        content:
          "李欣：行动项：" +
          oldTask.title +
          "，负责人：" +
          oldTask.owner +
          "。\n叶明：我负责撰写周报摘要。",
      },
    ],
  };
  const longText = Array.from(
    { length: 4500 },
    (_, i) =>
      "主持人：行动：核对第" +
      (i + 1) +
      "份问卷；负责人：林悦；截止：2027-01-02。",
  ).join("\n");
  const packet = {
    title: "长记录测试",
    parts: [{ format: "text", content: longText }],
  };
  const post = async (endpoint, data) => {
    const r = await fetch(url + endpoint, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(data),
    });
    assert.equal(r.status, 200);
    return r.json();
  };
  const replayPlan = await post("/v1/studio/imports/preview", nextPacket);
  const replayDoc = await post("/v1/studio/imports", {
    ...nextPacket,
    preview_hash: replayPlan.preview_hash,
    idempotency_key: "recurring",
  });
  await page.goto(url + "/meetings/" + replayDoc.meeting_id);
  await text("上次已有同名任务").waitFor();
  await click("核对并创建");
  assert.equal(await dialog().locator(".edit-task").count(), 1);
  await click("取消", dialog());
  await page
    .locator(".action-row")
    .filter({ hasText: "上次已有同名任务" })
    .locator(".item-title")
    .click();
  const repeatTick = dialog().getByRole("checkbox", {
    name: "行动 1",
    exact: true,
  });
  assert.equal(await repeatTick.isChecked(), false);
  await repeatTick.check();
  await click("预览任务");
  await button("确认另建任务", dialog()).waitFor();
  await page.keyboard.press("Escape");
  assert.equal((await get("/v1/product/tasks")).length, 3);
  mark(
    "exclude recurring tasks from batch creation while allowing explicit repeats",
  );
  const chapterPacket = {
    parts: [
      {
        format: "json",
        name: "studio-chapters.json",
        content: await readFile(
          join(root, "data/examples/studio-chapters.json"),
          "utf8",
        ),
      },
    ],
  };
  const chapterPlan = await post("/v1/studio/imports/preview", chapterPacket);
  const chapterMeeting = await post("/v1/studio/imports", {
    ...chapterPacket,
    preview_hash: chapterPlan.preview_hash,
    idempotency_key: "chapter-demo",
  });
  await page.goto(url + "/meetings/" + chapterMeeting.meeting_id);
  await text("标签防水与回访").waitFor();
  assert.equal(await page.locator(".chapter-title").count(), 3);
  await click("仅询问第 2 节");
  await page.getByLabel("输入会议问题").fill("整理门店回访记录什么时候交？");
  await click("发送问题");
  await page.locator(".answer-text").first().waitFor();
  assert.match(await page.locator(".messages").innerText(), /下周一/);
  await widthCheck("1440×900 explicit sections");
  await capture("chapters");
  await audit("agenda and local section scope");
  await click("导出");
  await dialog().getByLabel("另存为遮盖副本").check();
  await dialog().getByLabel("文件类型").selectOption("json");
  await dialog().getByLabel("导出遮盖词").fill("门店");
  assert(await button("下载文件", dialog()).isDisabled());
  await dialog()
    .locator("pre")
    .getByText(/〔已遮盖〕/)
    .waitFor();
  const privateDownload = page.waitForEvent("download");
  await click("下载文件", dialog());
  const maskedFile = await privateDownload;
  assert.equal(maskedFile.suggestedFilename(), "会议遮盖副本.json");
  const masked = await readFile(await maskedFile.path(), "utf8");
  assert.doesNotMatch(masked, /门店|栖岸|秦月|邓海|徐静/);
  assert.match(masked, /〔成员A〕/);
  assert.equal(JSON.parse(masked).turns.length, 12);
  await click("取消", dialog());
  assert((await page.locator("h1").innerText()).includes("门店"));
  mark(
    "opt-in protected export, custom terms, generic file name and preserved source",
  );
  await page.setViewportSize({ width: 390, height: 844 });
  await click("收起助手");
  await widthCheck("390×844 explicit sections");
  await capture("mobile-chapters");
  await page.setViewportSize({ width: 1440, height: 900 });
  mark(
    "structured agenda, section-only rescheduling and mobile chapter layout",
  );
  const dialoguePacket = {
    title: "配送线路复盘",
    meeting_date: "2026-12-22",
    parts: [
      {
        format: "text",
        content:
          "赵苒：下次培训具体安排在哪天？\n丁言：本周五下午。\n丁言：更正，下次培训改到下周一。",
      },
    ],
  };
  const dialoguePlan = await post("/v1/studio/imports/preview", dialoguePacket);
  const dialogueSaved = await post("/v1/studio/imports", {
    ...dialoguePacket,
    preview_hash: dialoguePlan.preview_hash,
    idempotency_key: "dialogue",
  });
  await page.goto(url + "/meetings/" + dialogueSaved.meeting_id);
  await ready();
  await page.getByLabel("输入会议问题").fill("下次培训具体安排在哪天？");
  await click("发送问题");
  await page.locator(".exchange-reply").first().waitFor();
  assert.match(
    await page.locator(".exchange-reply").first().innerText(),
    /后文更正/,
  );
  await page.locator(".exchange-reply .cite").first().click();
  await page.locator(".quote-turn.selected").waitFor();
  assert.match(
    await page.locator(".quote-turn.selected").innerText(),
    /下次培训具体/,
  );
  await click("返回问答");
  const mismatched = "请看2026-12-21这场会议，整理门店回访记录什么时候交？";
  await page.getByLabel("输入会议问题").fill(mismatched);
  await click("发送问题");
  await page
    .locator(".messages .quick-prompt")
    .filter({ hasText: "栖岸门店试点" })
    .first()
    .click();
  await page.waitForURL("**/" + chapterMeeting.meeting_id);
  await page.getByText("标签防水与回访", { exact: true }).waitFor();
  assert.equal(await page.getByLabel("输入会议问题").inputValue(), mismatched);
  assert.equal(await page.locator(".answer-text").count(), 0);
  await click("发送问题");
  await page.locator(".answer-text").first().waitFor();
  assert.match(
    await page.locator(".answer-text").first().innerText(),
    /下周一/,
  );
  mark(
    "question and reply focus, later correction and explicit switch to another month",
  );
  const preview = await post("/v1/studio/imports/preview", packet);
  const saved = await post("/v1/studio/imports", {
    ...packet,
    preview_hash: preview.preview_hash,
    idempotency_key: "long",
  });
  const start = Date.now();
  await page.goto(url + "/meetings/" + saved.meeting_id);
  await page.locator(".action-row").first().waitFor({ timeout: 30000 });
  const renderedRows = await page.locator(".action-row").count();
  assert.equal(renderedRows, 30);
  record.longMeeting = {
    turns: 4500,
    characters: longText.length,
    first_page_actions: renderedRows,
    render_ms: Date.now() - start,
  };
  await click("下一页");
  await text("核对第31份问卷").waitFor();
  await click("逐字稿");
  assert.equal(await page.locator(".transcript-item").count(), 80);
  await page.getByRole("searchbox", { name: "查找发言内容" }).fill("第4500份");
  await page.locator("#turn-t4500").waitFor();
  mark("long transcript: 4500 turns, bounded pages and final-turn lookup");
  await page.context().close();
  page = await open({ width: 390, height: 844 });
  await page.goto(url + "/#/meetings/sample");
  await ready();
  await widthCheck("390×844 sample");
  await capture("mobile");
  await audit("mobile sample");
  await click("打开会议助手");
  await click("有哪些风险？");
  await page.locator(".answer-text").first().waitFor();
  await widthCheck("390×844 assistant");
  await click("收起助手");
  await click("打开菜单");
  await slot("paste_and_import", async () => {
    await click("导入会议");
    await widthCheck("390×844 import");
    await capture("mobile-import");
    await audit("import dialog");
    await dialog()
      .locator("textarea")
      .fill(
        "王琪：我负责核对设计稿，明天交付。\n陈晨：这个版本的预算尚未确定。",
      );
    await dialog().getByLabel("会议标题").fill("手机端评审");
    await click("预览导入");
    await click("确认导入");
    await page.locator("h1").getByText("手机端评审", { exact: true }).waitFor();
  });
  await widthCheck("390×844 imported");
  await click("补充信息");
  await dialog().getByLabel("会议日期").fill("2026-12-23");
  await click("保存信息");
  await waitClosed();
  await page.locator(".action-due").filter({ hasText: "12月24日" }).waitFor();
  await page.reload();
  await ready();
  await page.locator(".action-due").filter({ hasText: "12月24日" }).waitFor();
  await click("核对并创建");
  await widthCheck("390×844 approval");
  await capture("mobile-approval");
  await click("取消", dialog());
  await click("打开菜单");
  await click("行动跟进");
  await page.locator(".task-line").first().waitFor();
  await widthCheck("390×844 tasks");
  for (const width of [320, 768, 1024, 1120, 1280]) {
    await page.setViewportSize({ width, height: 768 });
    await page.goto(url + "/#/meetings/sample");
    await ready();
    await page.reload();
    await ready();
    await widthCheck(width + "×768 sample");
  }
  mark("mobile import, approval dialog, question, tasks and responsive widths");
  await page.setViewportSize({ width: 1440, height: 900 });
  const paper = await page.context().newPage();
  await paper.setContent(
    '<!doctype html><meta charset="utf-8"><style>body{font:16px Arial}section{break-after:page}</style><section>CHAIR HALL. The trial allocation is</section><div>now 35% of the signup budget.</div><div>JAMIE WATTS. The remaining budget needs review.</div>',
  );
  const pdfBytes = await paper.pdf({ format: "A4" });
  await paper.close();
  const beforePdf = (await get("/v1/studio/library")).meetings.length;
  await click("导入会议");
  await click("导入文件");
  await dialog().locator("input[type=file]").setInputFiles({
    name: "项目复盘.pdf",
    mimeType: "application/pdf",
    buffer: pdfBytes,
  });
  await click("核对文字 · 项目复盘.pdf", dialog());
  await dialog().getByLabel("第 1 页文字").waitFor();
  await click("下一页", dialog());
  const corrected = dialog().getByLabel("第 2 页文字");
  assert.match(await corrected.inputValue(), /35%/);
  await corrected.fill((await corrected.inputValue()).replace("35%", "37%"));
  await page.setViewportSize({ width: 360, height: 780 });
  await widthCheck("mobile PDF text review");
  await audit("PDF review");
  await capture("pdf-mobile");
  await click("上一页", dialog());
  await click("下一页", dialog());
  assert.match(await corrected.inputValue(), /37%/);
  await click("应用更改", dialog());
  await dialog().getByLabel("会议标题").fill("预算复盘 · 分页校对");
  await click("预览导入");
  await dialog()
    .getByText(/导入前编辑过第 2 页/)
    .waitFor();
  assert.equal((await get("/v1/studio/library")).meetings.length, beforePdf);
  await widthCheck("mobile PDF preview");
  await page.setViewportSize({ width: 1440, height: 900 });
  await click("确认导入");
  await page
    .getByRole("heading", {
      level: 1,
      name: "预算复盘 · 分页校对",
      exact: true,
    })
    .waitFor();
  await waitClosed();
  const pdfId = page.url().split("/").at(-1);
  assert.match(pdfId, /^m_/);
  assert.equal(
    (await get("/v1/studio/meetings/" + pdfId)).parts[0].page_count,
    2,
  );
  await page.reload();
  await ready();
  assert.equal(
    await page.locator(".meeting-heading h1").innerText(),
    "预算复盘 · 分页校对",
  );
  await click("逐字稿");
  await page.locator(".turn-text").filter({ hasText: "37%" }).waitFor();
  await page
    .getByRole("button", { name: "打开来源文件 1 的第 1–2 页" })
    .click();
  await dialog()
    .locator(".page-copy")
    .getByText(/trial allocation/)
    .waitFor();
  await click("下一页", dialog());
  await dialog().locator(".page-focus").filter({ hasText: "37%" }).waitFor();
  await audit("source page");
  await capture("pdf-source");
  await click("定位到逐字稿", dialog());
  await waitClosed();
  await page.locator(".transcript-item.selected").waitFor();
  mark(
    "PDF upload, edit, preview, confirm, reload, cross-page quote and page navigation",
  );
  if (!live) {
    await wordJourney();
    await forumJourney();
    await headingJourney();
  }
  if (live) {
    // Only the built-in sample can be sent. No actual user database is opened.
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(url + "/#/meetings/sample");
    await page.reload({ waitUntil: "networkidle" });
    await ready();
    await click("模型精读");
    await click("取消", dialog());
    const sampleDoc = () => get("/v1/studio/meetings/sample");
    assert.equal((await sampleDoc()).recent_jobs.length, 0);
    async function send(tool) {
      await text("确认使用 Bohrium", dialog()).waitFor();
      await dialog().locator("details summary").click();
      assert.match(await dialog().locator("pre").innerText(), /拾光/);
      await click("确认发送并分析", dialog());
      await waitClosed();
      for (let i = 0; i < 90; i++) {
        const data = await sampleDoc();
        const job = data.recent_jobs.find((j) => j.tool === tool);
        if (job && job.status === "completed") return job;
        if (job && job.status === "failed") throw Error(job.error);
        await delay(800);
      }
      throw Error("model task did not finish in time");
    }
    await click("模型精读");
    const summary = await send("minutes");
    await text("智能摘要").waitFor();
    await widthCheck("1440×900 live minutes");
    await capture("live-minutes");
    assert(summary.result.summary.length > 0);
    assert.equal(summary.result.total_turns, 12);
    await click("模型精读");
    const replay = await send("minutes");
    assert.equal(replay.job_id, summary.job_id);
    assert.equal((await sampleDoc()).recent_jobs.length, 1);
    await page.getByLabel("问答方式").selectOption("model");
    await page.getByLabel("输入会议问题").fill("灰度用户清单是谁来整理？");
    await click("发送问题");
    const answer = await send("ask");
    assert(
      answer.result.items.some(
        (item) => item.text.includes("周航") && item.refs.includes("t7"),
      ),
    );
    await page.locator(".answer-text").first().waitFor();
    await capture("live-answer");
    await click("纪要核对");
    await page
      .locator(".tab-body textarea")
      .fill("本周五向所有用户全量发布。\n周航负责整理灰度用户清单。");
    await click("模型核对");
    const review = await send("verify");
    assert.equal(review.result.lines.length, 2);
    assert.notEqual(review.result.lines[0].kind, "aligned");
    await page.locator(".check-item").first().waitFor();
    await capture("live-review");
    const last = await sampleDoc();
    assert.equal(last.recent_jobs.length, 3);
    record.live = last.recent_jobs.map(({ tool, status, model, result }) => ({
      tool,
      status,
      model,
      tokens: result.tokens,
      requests: result.requests,
      scanned_turns: result.scanned_turns,
    }));
    assert.equal((await get("/v1/product/tasks")).length, 3);
    mark(
      "real gateway: preview cancellation, confirmed summary, replay, question and check",
    );
  }
  await page.setViewportSize({ width: 1440, height: 900 });
  const notes =
    "<!doctype html><html><header><h1>发布准备周会</h1><h2>05 November 2026</h2></header>" +
    '<main id="meeting"><h3>交付安排</h3><p class="phone"><cite>Nora:</cite> 我们先把下一步写下来。</p>' +
    '<p class="action">Action: dana: distribute the rollout checklist</p>' +
    '<p class="bot"><cite>&lt;trackbot&gt;</cite> Created ACTION-85 - Distribute the rollout checklist [on Dana Lee - due 2026-11-12].</p>' +
    '<p class="action">Action: ora: prepare the new design brief</p>' +
    '<p class="bot"><cite>&lt;trackbot&gt;</cite> Error creating an ACTION: unavailable</p>' +
    '<p class="phone"><script>document.title="unexpected"</script>Ready.</p></main>' +
    '<div><p class="action">Action: dana: distribute the rollout checklist</p></div></html>';
  await click("导入会议");
  await click("导入文件");
  await dialog()
    .locator("input[type=file]")
    .setInputFiles({
      name: "review.html",
      mimeType: "text/html",
      buffer: Buffer.from(notes),
    });
  await click("预览导入");
  await dialog()
    .getByText(/登记回执仅供核对/)
    .waitFor();
  await click("确认导入");
  await page.getByRole("heading", { name: "发布准备周会", level: 1 }).waitFor();
  assert.equal(await page.locator(".action-row").count(), 2);
  await page.getByText("记录中已登记 · ACTION-85", { exact: true }).waitFor();
  await page.getByText("记录中登记失败", { exact: true }).waitFor();
  const pendingTasks = (await get("/v1/product/tasks")).length;
  await click("核对并创建");
  assert.equal(await dialog().locator(".edit-task").count(), 1);
  assert.equal(await dialog().getByLabel("负责人 1").inputValue(), "ora");
  await click("取消", dialog());
  await click("distribute the rollout checklist");
  const chooseTracked = dialog().getByLabel("行动 1", { exact: true });
  assert.equal(await chooseTracked.isChecked(), false);
  await page.setViewportSize({ width: 360, height: 780 });
  await widthCheck("mobile receipt review");
  await capture("record-mobile");
  await chooseTracked.check();
  const selectedDue = dialog().locator('input[type="date"]');
  assert.equal(await selectedDue.inputValue(), "");
  await click("采用登记期限 2026-11-12", dialog());
  assert.equal(await selectedDue.inputValue(), "2026-11-12");
  await page.setViewportSize({ width: 1440, height: 900 });
  await click("预览任务");
  await button("确认另建任务", dialog()).waitFor();
  assert.equal((await get("/v1/product/tasks")).length, pendingTasks);
  await audit("filing notice");
  await capture("receipt");
  await click("确认另建任务", dialog());
  await waitClosed();
  await page.reload();
  await ready();
  assert.equal((await get("/v1/product/tasks")).length, pendingTasks + 1);
  mark(
    "Scribe HTML, separate receipt state, optional filed date and explicit local approval",
  );
  const pairedPacket = {
    title: "联合验收",
    project_id: oldTask.project_id,
    meeting_date: "2026-11-09",
    parts: [
      {
        content: [
          "Action: anna: review the release notes",
          "trackbot: Created ACTION-10 - Review the release notes [on Anna Chen - due 2026-11-16].",
          "Action: bri: review the release notes",
          "trackbot: Created ACTION-11 - Review the release notes [on Bri Green - due 2026-11-16].",
        ].join("\n"),
      },
    ],
  };
  const pairedPreview = await post("/v1/studio/imports/preview", pairedPacket);
  const pairedMeeting = await post("/v1/studio/imports", {
    ...pairedPacket,
    preview_hash: pairedPreview.preview_hash,
    idempotency_key: "two-reviewers",
  });
  await page.goto(url + "/#/meetings/" + pairedMeeting.meeting_id);
  await click("核对登记记录");
  const priorCount = (await get("/v1/product/tasks")).length;
  for (const label of ["行动 1", "行动 2"])
    await dialog().getByLabel(label, { exact: true }).check();
  await click("预览任务", dialog());
  await click("确认分别创建", dialog());
  await dialog()
    .getByText(/若实际只有一项/)
    .waitFor();
  assert.equal((await get("/v1/product/tasks")).length, priorCount);
  await dialog()
    .getByLabel(/已核对不同的登记编号/)
    .check();
  await widthCheck("separate owners on one title");
  await capture("separate");
  await click("确认分别创建", dialog());
  await waitClosed();
  assert.equal((await get("/v1/product/tasks")).length, priorCount + 2);
  mark("two recorded owners require a separate human confirmation");
  const noticePacket = {
    title: "第二次联合验收",
    project_id: oldTask.project_id,
    meeting_date: "2026-11-14",
    parts: [
      {
        content: [
          "主持：核对上次分工的处理情况。",
          "trackbot: action-10: Anna Chen to review the release notes -- due 2026-11-16 -- OPEN",
          "trackbot: Closed action-10.",
          "trackbot: Closed action-11.",
        ].join("\n"),
      },
    ],
  };
  const noticePlan = await post("/v1/studio/imports/preview", noticePacket);
  const noticeSaved = await post("/v1/studio/imports", {
    ...noticePacket,
    preview_hash: noticePlan.preview_hash,
    idempotency_key: "check-closure",
  });
  await page.goto(url + "/#/meetings/" + noticeSaved.meeting_id);
  await page.getByText(/只找到相同编号/).waitFor();
  assert.equal(await button("核对关闭原因").count(), 1);
  await click("核对关闭原因");
  const resolution = dialog().getByLabel("本地处理结果", { exact: true });
  assert.equal(await resolution.inputValue(), "");
  await click("确认本地结果");
  await dialog()
    .getByText(/请选择已核对的结果/)
    .waitFor();
  const activeReviewers = async () =>
    (await get("/v1/product/tasks")).filter(
      (t) => t.meeting_id === pairedMeeting.meeting_id,
    );
  assert((await activeReviewers()).every((t) => t.status === "open"));
  await resolution.selectOption("completed");
  await widthCheck("manual receipt decision");
  await audit("closure resolution");
  await capture("closure");
  await click("确认本地结果");
  await waitClosed();
  await page.reload();
  await ready();
  const results = await activeReviewers();
  assert.equal(results.length, 2);
  assert.equal(results.find((t) => t.owner === "anna").status, "completed");
  assert.equal(results.find((t) => t.owner === "bri").status, "open");
  mark(
    "closure matching, no preselected outcome and only the verified original task updated",
  );
  if (!live) {
    await click("导入会议");
    await click("导入文件");
    await dialog()
      .locator("input[type=file]")
      .setInputFiles({
        name: "2026-04-21.md",
        mimeType: "text/markdown",
        buffer: Buffer.from(
          "# 研发例会 2026-04-14\n## 会议纪要\n**议题1、样机采购**\n汇报人：测试成员\n会议结论：\n同意小范围采购。",
        ),
      });
    await click("预览导入");
    await text("请核对不同的日期来源", dialog()).waitFor();
    await click("正文第 1 行 · 2026-04-14");
    assert.equal(
      await dialog().locator("input[type=date]").inputValue(),
      "2026-04-14",
    );
    await click("预览导入");
    await dialog().locator(".date-review").waitFor();
    await widthCheck("date conflict");
    await click("关闭", dialog());
    mark("a conflicting filename never overrides a reviewed meeting date");
  }
  if (!live) await writtenJourney();
  if (!live) await spokenJourney();
  if (!live) await historicalBrief(post);
  if (!live) await timeChoice(post);
  if (!live) await agendaJourney();
  if (!live) await collectionJourney();
  if (!live) await audioJourney(withAudio);
  if (withCollection) await collectionJourney(true);
  if (withScribe) {
    usingPublic = true;
    const base = join(root, "data/local/studio-next-20261226/sources");
    record.receipts = [];
    for (const file of [
      "i18n/2021-01-07-i18n-minutes.html",
      "apa/2021-06-30-apa-minutes.html",
    ]) {
      const title = "技术记录 " + record.receipts.length;
      const before = (await get("/v1/product/tasks")).length;
      await click("导入会议");
      await click("导入文件");
      await dialog()
        .locator("input[type=file]")
        .setInputFiles(join(base, file));
      await dialog().getByLabel("会议标题").fill(title);
      await click("预览导入");
      await click("确认导入");
      await page.getByRole("heading", { name: title, level: 1 }).waitFor();
      const doc = await get(
        "/v1/studio/meetings/" + page.url().split("/").at(-1),
      );
      const withRecord = doc.minutes.actions.filter((a) => a.source_record?.id);
      assert(withRecord.length >= 1);
      const index = doc.minutes.actions.indexOf(withRecord[0]);
      await page.locator(".action-body .item-title").nth(index).click();
      assert.equal(
        await dialog().getByLabel("行动 1", { exact: true }).isChecked(),
        false,
      );
      await dialog().locator(".record-notice summary").click();
      await widthCheck("scribe record details");
      await click("取消", dialog());
      assert.equal((await get("/v1/product/tasks")).length, before);
      record.receipts.push({
        file,
        actions: doc.minutes.actions.length,
        linked: withRecord.length,
        previewWrites: 0,
      });
    }
    mark("public Scribe records and retry notices without task creation");
  }
  if (withPublic) {
    usingPublic = true;
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(url + "/#/meetings/sample");
    await ready();
    const sourceDir = join(
      root,
      "data/local/studio-real-20261226/runs/journey",
    );
    record.real = [];
    for (const file of [
      "academic.json",
      "vcsum-raw.json",
      "bank.json",
      "debian.txt",
    ]) {
      const title = "公开验证 · " + file;
      await click("导入会议");
      await click("导入文件");
      await dialog()
        .locator("input[type=file]")
        .setInputFiles(join(sourceDir, file));
      await dialog().getByLabel("会议标题").fill(title);
      await click("预览导入");
      await button("确认导入", dialog()).waitFor();
      if (file === "vcsum-raw.json")
        assert((await dialog().innerText()).includes("逐项对齐"));
      if (file === "academic.json") {
        assert((await dialog().innerText()).includes("空白发言"));
        assert((await dialog().innerText()).includes("其他注释不会导入"));
      }
      await click("确认导入");
      await page
        .getByRole("heading", { level: 1, name: title, exact: true })
        .waitFor({ timeout: 20000 });
      const id = page.url().split("/").at(-1);
      const doc = await get("/v1/studio/meetings/" + id);
      assert.equal(doc.recent_jobs.length, 0);
      assert.equal(doc.title, title);
      if (file === "academic.json") {
        const cues = doc.minutes.review_cues;
        assert(cues.length >= 1 && cues.length <= 6);
        const before = (await get("/v1/product/tasks")).length;
        await page.locator(".speech-review summary").click();
        await page
          .locator(".speech-cue button")
          .filter({ hasText: "回看原文" })
          .first()
          .click();
        await page.locator("#turn-" + cues[0].ref + ".selected").waitFor();
        assert.equal((await get("/v1/product/tasks")).length, before);
        await click("会议纪要");
      }
      assert(doc.chapters.length >= 2);
      assert.equal(
        await page.locator(".chapter-row").count(),
        doc.chapters.length,
      );
      if (!(await page.locator(".chapter-link").last().isVisible()))
        await page
          .locator(".chapter-index:not(.speech-review) summary")
          .click();
      await page.locator(".chapter-link").last().click();
      const last = doc.chapters.at(-1);
      await page.locator("#turn-" + last.first + ".selected").waitFor();
      await widthCheck("public transcript " + file);
      await click("会议纪要");
      if (!(await page.locator(".chapter-link").last().isVisible()))
        await page
          .locator(".chapter-index:not(.speech-review) summary")
          .click();
      await click("仅询问第 " + last.number + " 节");
      await page.getByLabel("输入会议问题").fill("会议摘要");
      await click("发送问题");
      await page.locator(".answer-text .cite").first().waitFor();
      await page.locator(".answer-text .cite").first().click();
      await page.locator(".quote-turn.selected").waitFor();
      await click("查看逐字稿", page.locator(".assistant"));
      const ref = await page
        .locator(".transcript-item.selected")
        .getAttribute("id");
      const refNo = Number(ref.slice("turn-t".length));
      assert(
        refNo >= Number(last.first.slice(1)) &&
          refNo <= Number(last.last.slice(1)),
      );
      await click("会议纪要");
      await click("返回问答");
      await click("查整场");
      if (file === "debian.txt") {
        const index = doc.minutes.actions.findIndex((a) => a.owner);
        assert(index >= 0 && index < 30);
        const before = (await get("/v1/product/tasks")).length;
        await page.locator(".action-body .item-title").nth(index).click();
        await click("预览任务");
        assert.equal((await get("/v1/product/tasks")).length, before);
        await click("确认创建");
        await waitClosed();
        await page.reload();
        await ready();
        assert.equal((await get("/v1/product/tasks")).length, before + 1);
        await page.locator(".action-row .completed").first().waitFor();
      }
      await page.setViewportSize({ width: 360, height: 790 });
      await widthCheck("public mobile " + file);
      await page.setViewportSize({ width: 1440, height: 900 });
      record.real.push({
        file,
        turns: doc.turns.length,
        chapters: doc.chapters.length,
        scopedCitation: true,
      });
    }
    mark(
      "offline public fixtures: raw import, late chapter, scoped evidence, task and reload",
    );
  }
  if (withWord) await wordJourney(true);
  if (withForum) await forumJourney(true);
  if (withHeadings) await headingJourney(true);
  if (withPdf) {
    usingPublic = true;
    await page.setViewportSize({ width: 1440, height: 900 });
    const sources = join(root, "data/local/studio-next-20261226/sources");
    record.documents = [];
    for (const [file, count] of [
      ["ir/1225285331.PDF", 10],
      ["fed/FOMCpresconf20250507.pdf", 25],
    ]) {
      const title = "PDF 回放 " + count;
      const taskCount = (await get("/v1/product/tasks")).length;
      await click("导入会议");
      await click("导入文件");
      await dialog()
        .locator("input[type=file]")
        .setInputFiles(join(sources, file));
      await dialog()
        .getByRole("button", { name: /核对文字/ })
        .waitFor({ timeout: 20000 });
      await dialog().getByLabel("会议标题").fill(title);
      await click("预览导入");
      await dialog().locator(".pdf-notice").waitFor();
      await click("确认导入");
      await page
        .getByRole("heading", { level: 1, name: title, exact: true })
        .waitFor({ timeout: 20000 });
      const id = page.url().split("/").at(-1);
      const doc = await get("/v1/studio/meetings/" + id);
      assert.equal(doc.parts[0].page_count, count);
      assert.equal(doc.recent_jobs.length, 0);
      assert.equal((await get("/v1/product/tasks")).length, taskCount);
      await click("逐字稿");
      await page
        .getByRole("button", { name: /打开来源文件/ })
        .first()
        .click();
      await dialog()
        .getByLabel("选择来源页")
        .selectOption(String(count - 1));
      assert(
        (await dialog().locator(".page-copy").innerText()).trim().length > 10,
      );
      await page.setViewportSize({ width: 360, height: 790 });
      await widthCheck("real PDF source text " + count);
      await click("定位到逐字稿", dialog());
      await waitClosed();
      const target = await page
        .locator(".transcript-item.selected")
        .getAttribute("id");
      assert.equal(
        doc.turns.find((t) => "turn-" + t.id === target).last_page,
        count,
      );
      await page.setViewportSize({ width: 1440, height: 900 });
      await page.reload();
      await ready();
      record.documents.push({
        file,
        pages: count,
        turns: doc.turns.length,
        pageJump: true,
      });
    }
    mark(
      "public PDF import, final source page, mobile jump and immutable reload",
    );
  }
  assert.deepEqual(record.errors, []);
  assert.deepEqual(record.external, []);
  console.log(
    "Accessibility:",
    JSON.stringify(
      record.accessibility.map((a) => [a.name, a.violations.map((v) => v.id)]),
    ),
  );
  console.log("Clicks:", record.clicks);
  assert.deepEqual(
    record.accessibility.flatMap((a) => a.violations),
    [],
  );
} catch (err) {
  if (!usingPublic && page && !page.isClosed()) {
    await capture("failure");
    console.error((await page.locator("body").innerText()).slice(-1100));
  }
  throw err;
} finally {
  if (browser) await browser.close();
  if (server.exitCode === null) server.kill("SIGTERM");
  await writeFile(
    join(out, "journey.json"),
    JSON.stringify(record, null, 2) + "\n",
  );
}
