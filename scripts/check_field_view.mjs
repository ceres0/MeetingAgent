/** Self-contained scorecard. Verify links and use a fresh browser context with no network. */
import { readFile, mkdir, access } from "node:fs/promises";
import { dirname, resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { createHash } from "node:crypto";
import assert from "node:assert/strict";
import { chromium } from "playwright";
import { AxeBuilder } from "@axe-core/playwright";
const file = resolve("docs/studio/field-scorecard.html");
const out = process.env.STUDIO_REPORTS;
if (out) await mkdir(out, { recursive: true });
const source = await readFile(file, "utf8");
const browser = await chromium.launch({
  headless: true,
  executablePath: process.env.PW_EXECUTABLE_PATH || undefined,
});
async function checkExercise(width) {
  const ctx = await browser.newContext({
    viewport: { width, height: 850 },
    locale: "zh-CN",
  });
  const p = await ctx.newPage();
  const problems = [];
  p.setDefaultTimeout(6000);
  p.on("pageerror", (e) => problems.push(e.message));
  await p.route("**/*", (r) => {
    problems.push("unexpected network");
    return r.abort();
  });
  await p.setContent(
    await readFile(resolve("docs/studio/reader-study.html"), "utf8"),
  );
  const click = (name) => p.getByRole("button", { name, exact: true }).click();
  await click("开始阅读");
  await click("退出并清除");
  await click("开始阅读");
  for (let k = 0; k < 16; k++) {
    await p.getByText("第 " + (k + 1) + " / 16 题", { exact: true }).waitFor();
    const rows = await p.locator(".record").allTextContents();
    assert(
      await p.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth + 1,
      ),
    );
    if (k === 0) {
      const audit = await new AxeBuilder({ page: p })
        .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
        .analyze();
      assert.deepEqual(
        audit.violations.map((v) => [v.id, v.nodes[0]?.failureSummary]),
        [],
      );
      if (out)
        await p.screenshot({ path: resolve(out, "reader-" + width + ".png") });
    }
    if (width < 500 && k === 0) {
      await click("跳过");
      continue;
    }
    const values = rows.map((text) =>
      Number(text.match(/第 (\d+) 天通知已(?:关闭|重开)/)?.[1] || 0),
    );
    const latest = Math.max(...values);
    if (latest) await p.locator(".record").nth(values.indexOf(latest)).click();
    else await click("未看到通知");
  }
  const ready = p.waitForEvent("download");
  await click("下载本次结果");
  const download = await ready;
  const data = JSON.parse(await readFile(await download.path(), "utf8"));
  assert.equal(data.trials.length, 16);
  assert.equal(new Set(data.trials.map((v) => v.item)).size, 16);
  assert.deepEqual(
    data.totals.map((v) => v.total),
    [8, 8],
  );
  assert.equal(
    data.trials.filter((v) => v.correct).length,
    width < 500 ? 15 : 16,
  );
  assert(data.trials.every((t) => t.visible_ms >= 0));
  await click("清除并返回");
  await p.getByRole("button", { name: "开始阅读" }).waitFor();
  assert.deepEqual(problems, []);
  await ctx.close();
  console.log(width, "anonymous reading and local scoring passed");
}
async function checkBlindKit(width) {
  const ctx = await browser.newContext({
    viewport: { width, height: 840 },
    locale: "zh-CN",
    colorScheme: width < 500 ? "dark" : "light",
  });
  const p = await ctx.newPage();
  p.setDefaultTimeout(8000);
  const errors = [];
  p.on("pageerror", (e) => errors.push(e.name));
  await p.route("**/*", (r) => {
    errors.push("network");
    return r.abort();
  });
  await p.setContent(
    await readFile(resolve("docs/studio/reading-kit.html"), "utf8"),
  );
  const sample = {
    id: "a".repeat(64),
    pairs: [
      ["原话<em>内容</em>", "简写一", "简写二"],
      ["第二组", "相同", "相同"],
      ["第三组", null, "末尾"],
    ],
  };
  const feed = (key, obj) =>
    p.locator("#" + key).setInputFiles({
      name: "in.json",
      mimeType: "application/json",
      buffer: Buffer.from(JSON.stringify(obj)),
    });
  await feed("open", sample);
  await p.getByText("原话<em>内容</em>", { exact: true }).waitFor();
  assert.equal(await p.locator("#original em").count(), 0);
  const audit = await new AxeBuilder({ page: p })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  assert.deepEqual(
    audit.violations.map((v) => [v.id, v.nodes[0]?.failureSummary]),
    [],
  );
  assert(
    await p.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth + 1,
    ),
  );
  const vote = (name) => p.getByRole("radio", { name, exact: true });
  await vote("有依据").first().check();
  await vote("主体或对象").last().check();
  if (out)
    await p.screenshot({
      path: resolve(out, "reading-kit-" + width + ".png"),
      fullPage: true,
    });
  const download = async (key) => {
    const file = p.waitForEvent("download");
    await p.locator("#" + key).click();
    return JSON.parse(await readFile(await (await file).path(), "utf8"));
  };
  const part = await download("save");
  assert.deepEqual(part, {
    id: sample.id,
    labels: ["A", "T", "", "", "X", ""],
  });
  await p.locator("#close").click();
  assert.equal(await p.locator("#original").textContent(), "");
  await feed("open", sample);
  await feed("resume", { id: "b".repeat(64), labels: part.labels });
  await p.getByText(/无法读取/).waitFor();
  await feed("resume", part);
  await p.getByText("第二组", { exact: true }).waitFor();
  await vote("范围或数字").check();
  await p.locator("#missing").click();
  await vote("难判").check();
  assert.deepEqual(await download("finish"), {
    id: sample.id,
    labels: ["A", "T", "S", "S", "X", "U"],
  });
  assert.deepEqual(errors, []);
  await ctx.close();
  console.log(width, "blind evidence review passed");
}
async function checkExchangeReader(width) {
  const c = await browser.newContext({
    viewport: { width, height: 890 },
    locale: "zh-CN",
    colorScheme: width < 500 ? "dark" : "light",
  });
  const p = await c.newPage(),
    errors = [];
  p.setDefaultTimeout(8000);
  p.on("pageerror", (e) => errors.push(e.name));
  const local = pathToFileURL(resolve("docs/studio/exchange-reader.html")).href;
  await p.route("**/*", (r) => {
    if (r.request().url() === local && r.request().isNavigationRequest())
      return r.continue();
    errors.push("unexpected network");
    return r.abort();
  });
  await p.goto(local);
  const sample = {
    schema: 1,
    fingerprint: "e".repeat(64),
    entries: [
      {
        turns: [
          ["顾问", "设备是谁送达的？"],
          ["运营", "配送组送达了设备。"],
          ["顾问", "客户满意度呢？"],
          ["运营", "满意度上升了。"],
        ],
        refs: [2, 4],
        claim: "设备送达导致满意度上升。",
      },
      {
        turns: [
          ["采购", "何时验收？"],
          ["业务", "下周验收。"],
        ],
        refs: [2],
        claim: "下周验收。",
      },
    ],
  };
  const put = (id, value) =>
    p.locator("#" + id).setInputFiles({
      name: "file.json",
      mimeType: "application/json",
      buffer: Buffer.from(JSON.stringify(value)),
    });
  const download = async (id) => {
    const save = p.waitForEvent("download");
    await p.locator("#" + id).click();
    return JSON.parse(await readFile(await (await save).path(), "utf8"));
  };
  const label = (name) => p.getByRole("radio", { name, exact: true });
  const ref = (n) =>
    p.getByRole("checkbox", { name: "选第 " + n + " 段为判断依据" });
  await p.locator("#practice").click();
  const onlyCited = p.getByRole("checkbox", { name: "只看纪要引用" });
  assert(await p.locator("#files").isHidden());
  assert(await p.locator("#reveal").isDisabled());
  assert.equal(await p.locator("#source .phrase:visible").count(), 3);
  await ref(1).check();
  await onlyCited.check();
  assert.equal(await p.locator("#source .phrase:visible").count(), 1);
  assert.match(await p.locator("#scope").innerText(), /已勾选的上下文 1 段/);
  await onlyCited.uncheck();
  assert(await ref(1).isChecked());
  await ref(1).uncheck();
  const practiceAnswers = [
    ["主体或对象", "换了执行方或对象", "有相反证据或改变原意", [2]],
    ["因果或条件", "新增目的、手段等隐含联系", "有相反证据或改变原意", [1, 3]],
    ["有依据且回应问题", null, null, [2]],
    ["其他错误", null, "没有足够依据", [1, 3]],
    ["主体或对象", "换了发言人", "有相反证据或改变原意", [2, 3]],
    ["因果或条件", "改变或遗漏必要条件", "有相反证据或改变原意", [1, 2]],
    ["范围或时间", null, "有相反证据或改变原意", [2]],
    ["有依据但未回应核心问题", null, null, [1]],
    ["难判", null, null, [1, 2]],
  ];
  for (let i = 0; i < practiceAnswers.length; i++) {
    const [kind, category, reason, refs] = practiceAnswers[i];
    assert(!(await onlyCited.isChecked()));
    assert(await p.locator("#explain").isHidden());
    await label(kind).check();
    if (category) await label(category).check();
    if (reason) await label(reason).check();
    for (const j of refs) await ref(j).check();
    await p.locator("#reveal").click();
    assert.match(await p.locator("#explain").innerText(), /首次分类一致/);
    if (i === 1) {
      const exerciseAudit = await new AxeBuilder({ page: p })
        .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
        .analyze();
      assert.deepEqual(
        exerciseAudit.violations.map((v) => [v.id, v.nodes[0].failureSummary]),
        [],
      );
      assert(
        await p.evaluate(
          () => document.documentElement.scrollWidth <= innerWidth + 1,
        ),
      );
      if (out)
        await p.screenshot({
          path: resolve(out, "practice-reader-" + width + ".png"),
          fullPage: true,
        });
    }
    if (i + 1 < practiceAnswers.length) await p.locator("#next").click();
  }
  assert.match(
    await p.locator("#lesson-count").innerText(),
    /首次分类一致 9 道/,
  );
  await p.locator("#leave").click();
  assert(await p.locator("#intro").isVisible());
  assert.equal(await p.locator("#explain").textContent(), "");
  await p.locator("#practice").click();
  await label("难判").check();
  await ref(1).check();
  await p.locator("#reveal").click();
  assert.match(await p.locator("#explain").innerText(), /请对照示例/);
  assert.match(
    await p.locator("#explain").innerText(),
    /首次判断没有选第 2 段/,
  );
  await label("有依据且回应问题").check();
  assert.match(
    await p.locator("#lesson-count").innerText(),
    /首次分类一致 0 道/,
  );
  await p.locator("#leave").click();
  await put("open", sample);
  await p.locator("#work").waitFor();
  assert(await p.locator("#files").isVisible());
  assert(await p.locator("#reveal").isHidden());
  assert(await p.locator("#lesson-run").isHidden());
  assert.equal(await p.locator("#work input:checked").count(), 0);
  await onlyCited.check();
  assert.equal(await p.locator("#source .phrase:visible").count(), 2);
  await onlyCited.uncheck();
  await label("因果或条件").check();
  await label("有相反证据或改变原意").check();
  await ref(4).check();
  await ref(2).check();
  const audit = await new AxeBuilder({ page: p })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  assert.deepEqual(
    audit.violations.map((v) => [v.id, v.nodes[0]?.failureSummary]),
    [],
  );
  assert(
    await p.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth + 1,
    ),
  );
  if (out)
    await p.screenshot({
      path: resolve(out, "exchange-reader-" + width + ".png"),
      fullPage: true,
    });
  const partial = await download("save");
  assert.deepEqual(partial.marks[0], { basis: "D", code: "C", refs: [2, 4] });
  assert(!JSON.stringify(partial).includes("设备"));
  await p.locator("#exit").click();
  assert.equal(await p.locator("#answer").textContent(), "");
  await put("open", sample);
  // Rehydrating a sheet is asynchronous. Wait for the same visible resume
  // control a person needs, rather than injecting files into a hidden input.
  await p.getByText("第 1 条", { exact: true }).waitFor();
  await put("resume", { ...partial, fingerprint: "0".repeat(64) });
  await p.getByText(/无法读取/).waitFor();
  await put("resume", partial);
  await p.getByText("第 2 条", { exact: true }).waitFor();
  await label("有依据").check();
  assert(await p.locator("#finish").isDisabled());
  await ref(2).check();
  const votes = await download("finish");
  assert.deepEqual(votes, {
    fingerprint: sample.fingerprint,
    marks: [partial.marks[0], { basis: "A", code: "A", refs: [2] }],
  });
  await p.locator("#exit").click();
  await put("open", {
    ...sample,
    fingerprint: "1".repeat(64),
    entries: [
      { ...sample.entries[1], question: "请说明交付时间与验收之间的关系。" },
    ],
  });
  await p.getByText(/本次问题/).waitFor();
  await label("有依据但未回应核心问题").check();
  await ref(1).check();
  assert(await p.locator("#finish").isDisabled());
  await p.getByText(/只能勾选纪要引用/).waitFor();
  await ref(1).uncheck();
  await ref(2).check();
  const partialOnly = await download("finish");
  assert.deepEqual(partialOnly.marks, [{ code: "P", basis: "A", refs: [2] }]);
  assert(!JSON.stringify(partialOnly).includes("验收"));
  await p.locator("#exit").click();
  assert.equal(await p.locator("#intent").textContent(), "");
  const entries = sample.entries.map((v) => ({
    claim: v.claim,
    question: "发言提到的措施和结果有什么联系？",
    refs: v.refs,
    turns: v.turns,
  }));
  const full = {
    schema: 2,
    entries,
    fingerprint: createHash("sha256")
      .update(JSON.stringify([2, entries]))
      .digest("hex"),
  };
  await put("open", {
    ...full,
    entries: [{ ...entries[0], claim: "改动的答案" }, entries[1]],
  });
  await p.getByText(/无法读取/).waitFor();
  assert(await p.locator("#work").isHidden());
  await put("open", full);
  await label("因果或条件").check();
  await ref(2).check();
  await ref(4).check();
  await label("有相反证据或改变原意").check();
  await p.getByText(/请选择一项具体变化/).waitFor();
  await label("新增目的、手段等隐含联系").check();
  await label("主体或对象").check();
  assert(await label("换了执行方或对象").isVisible());
  assert(!(await label("没有足够依据").isChecked()));
  await label("因果或条件").check();
  assert(!(await label("新增目的、手段等隐含联系").isChecked()));
  await label("新增明确的因果关系").focus();
  await p.keyboard.press("Space");
  await label("有相反证据或改变原意").check();
  const detailed = await download("save");
  assert.deepEqual(detailed.marks[0], {
    basis: "D",
    code: "C",
    refs: [2, 4],
    subtype: "显因",
  });
  await p.locator("#exit").click();
  await put("open", full);
  await p.getByText("第 1 条", { exact: true }).waitFor();
  await put("resume", {
    ...detailed,
    marks: [{ ...detailed.marks[0], subtype: "共识" }, detailed.marks[1]],
  });
  await p.getByText(/无法读取/).waitFor();
  await put("resume", detailed);
  await p.getByText("第 2 条", { exact: true }).waitFor();
  await label("有依据且回应问题").check();
  await ref(2).check();
  await p.locator("#back").click();
  await p.getByText("第 1 条", { exact: true }).waitFor();
  assert(await label("新增明确的因果关系").isChecked());
  const detailedAudit = await new AxeBuilder({ page: p })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  assert.deepEqual(
    detailedAudit.violations.map((v) => v.id),
    [],
  );
  assert(
    await p.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth + 1,
    ),
  );
  if (out)
    await p.screenshot({
      path: resolve(out, "exchange-detail-" + width + ".png"),
      fullPage: true,
    });
  const finished = await download("finish");
  assert.deepEqual(finished.marks[1], {
    basis: "A",
    code: "A",
    refs: [2],
    subtype: "",
  });
  assert(!JSON.stringify(finished).includes("设备"));
  await p.locator("#exit").click();
  assert.deepEqual(errors, []);
  await c.close();
  console.log(width, "multi-turn labels and progress verified");
}
async function checkTradeoffs(width, theme) {
  const ctx = await browser.newContext({
    viewport: { width, height: 940 },
    colorScheme: theme,
    locale: "zh-CN",
  });
  const page = await ctx.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.route("**/*", (r) => {
    errors.push("network");
    return r.abort();
  });
  const body = await readFile(
    resolve(dirname(file), "review-lab.html"),
    "utf8",
  );
  await page.setContent(body);
  const chosen = page.locator("#study");
  const check = async () =>
    assert(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth + 1,
      ),
    );
  await check();
  assert.equal(await chosen.locator("option").count(), 13);
  assert.equal(
    await chosen.locator("option").first().textContent(),
    "第十九批 · 39 段",
  );
  assert.equal(await page.locator("#sheet .live").count(), 1);
  if (out)
    await page.screenshot({
      path: resolve(out, "tradeoffs-" + width + ".png"),
      fullPage: width > 600,
    });
  const audit = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  assert.deepEqual(
    audit.violations.map((v) => [v.id, v.nodes[0]?.failureSummary]),
    [],
  );
  const focus = page.getByLabel("额外关注");
  const actual = page.locator("#sheet .live");
  const latestBallot = JSON.parse(
    await readFile(
      resolve(dirname(file), "field-validation/operators-evaluation.json"),
      "utf8",
    ),
  );
  const pairedIntervals = JSON.parse(
    await readFile(
      resolve(dirname(file), "field-validation/operators-intervals.json"),
      "utf8",
    ),
  );
  const block = page.locator("#resampling");
  const inspectBands = async (basis, variant, ref) => {
    const expected = pairedIntervals.paired[basis][variant][ref];
    const [r, a, m, f] = expected.total;
    const text = (x) => (x > 0 ? "+" : "") + x.toFixed(2) + " 个百分点";
    assert.deepEqual(
      await block.locator(".spread-title strong").allTextContents(),
      [text((100 * m) / r), text((100 * f) / a)],
    );
    assert((await block.innerText()).includes(expected.miss_pp[0].toFixed(2)));
    assert((await block.innerText()).includes(expected.false_pp[2].toFixed(2)));
    assert((await block.innerText()).includes("36 个活动组"));
    assert.equal(await block.locator(".zero").count(), 2);
    assert.equal(await block.locator(".threshold").count(), 1);
    assert(
      await block.evaluate((node) => node.scrollWidth <= node.clientWidth + 1),
    );
  };
  assert.equal(await actual.getAttribute("data-key"), latestBallot.selected);
  const activeVariant =
    latestBallot.selected === "previous" ? "reconciled" : latestBallot.selected;
  await inspectBands("scores", activeVariant, "previous");
  if (out)
    await block.screenshot({
      path: resolve(out, "paired-intervals-" + width + ".png"),
    });
  await page
    .getByLabel("候选方案", { exact: true })
    .selectOption("guarded_review");
  await page.getByLabel("比较基准", { exact: true }).selectOption("flat");
  await page.locator("#basis").selectOption("both");
  await inspectBands("shared", "guarded_review", "flat");
  await page.getByLabel("比较基准", { exact: true }).selectOption("mid_fixed");
  await inspectBands("shared", "guarded_review", "mid_fixed");
  assert.match(
    await page.locator("#vsRecent").innerText(),
    /6 → 5 条，-2\.13 个百分点/,
  );
  assert.match(
    await page.locator("#vsFirst").innerText(),
    /至多 4 条，还需少拦 1 条/,
  );
  await page.locator("#cap").press("Home");
  assert((await block.innerText()).includes("+0.0 个百分点"));
  await page.locator("#reset").click();
  await inspectBands("scores", activeVariant, "previous");
  assert.equal(await page.locator("#limit").innerText(), "5 / 50");
  assert.match(
    await page.locator("#vsRecent").innerText(),
    /7 → 6 条，-2\.00 个百分点/,
  );
  assert.match(
    await page.locator("#vsFirst small").innerText(),
    /至多 5 条，还需少拦 1 条/,
  );
  assert.equal(await actual.locator(".pill").textContent(), "超过 2 条");
  await chosen.selectOption({ label: "第十八批 · 52 段" });
  assert((await block.innerText()).includes("40 个活动组"));
  assert.equal(await page.locator("#limit").innerText(), "19 / 99");
  assert.match(
    await page.locator("#vsRecent").innerText(),
    /28 → 33 条，\+5\.05 个百分点/,
  );
  assert.match(
    await page.locator("#vsRecent small").innerText(),
    /至多 29 条，还需少拦 4 条/,
  );
  assert.match(
    await page.locator("#vsFirst small").innerText(),
    /至多 19 条，还需少拦 14 条/,
  );
  assert.equal(await actual.locator(".pill").textContent(), "超过 9 条");
  await chosen.selectOption({ label: "第十七批 · 22 段" });
  assert((await block.innerText()).includes("20 个活动组"));
  assert.equal(await page.locator("#limit").innerText(), "5 / 21");
  assert.equal(await actual.locator(".pill").textContent(), "超过 2 条");
  await chosen.selectOption({ label: "第十六批 · 29 段" });
  assert((await block.innerText()).includes("28 个活动组"));
  assert.equal(await page.locator("#limit").innerText(), "8 / 42");
  assert.equal(await actual.locator(".pill").textContent(), "超过 2 条");
  await chosen.selectOption({ label: "第十五批 · 60 段" });
  assert((await block.innerText()).includes("59 个活动组"));
  assert.equal(await page.locator("#limit").innerText(), "27 / 138");
  await chosen.selectOption({ label: "第十四批 · 36 段" });
  assert(await block.isHidden());
  assert.equal(await actual.getAttribute("data-key"), "previous");
  assert.equal(await page.locator("#limit").innerText(), "6 / 50");
  assert.equal(await actual.locator(".focus small").textContent(), "17 / 26");
  assert.equal(await actual.locator(".pill").textContent(), "超过 1 条");
  const proposed = page.locator('[data-key="investigate"]');
  assert.equal(await proposed.locator(".pill").textContent(), "超过 6 条");
  await page.locator("#basis").selectOption("both");
  assert.equal(await page.locator("#limit").innerText(), "4 / 43");
  await focus.selectOption("implied");
  assert.equal(await actual.locator(".focus small").textContent(), "5 / 6");
  await page.locator("#reset").click();
  await chosen.selectOption({ label: "第十三批 · 43 段" });
  assert.equal(await page.locator("#limit").innerText(), "11 / 50");
  assert.equal(await actual.locator(".focus small").textContent(), "11 / 18");
  assert.equal(await actual.locator(".pill").textContent(), "超过 2 条");
  const first = page.locator('[data-key="attributed"]');
  assert.equal(await first.locator(".pill").textContent(), "超过 1 条");
  await page.locator("#basis").selectOption("both");
  assert.equal(await page.locator("#limit").innerText(), "7 / 44");
  await focus.selectOption("implied");
  assert.equal(await actual.locator(".focus small").textContent(), "2 / 4");
  await page.locator("#reset").click();
  await chosen.selectOption({ label: "第十二批 · 40 段" });
  assert.equal(await page.locator("#limit").innerText(), "10 / 60");
  assert.equal(await actual.locator(".focus small").textContent(), "10 / 14");
  assert.equal(await actual.locator(".pill").textContent(), "超过 1 条");
  await page.locator("#basis").selectOption("both");
  assert.equal(await page.locator("#limit").innerText(), "7 / 50");
  await focus.selectOption("implied");
  assert.equal(await actual.locator(".focus small").textContent(), "1 / 2");
  await page.locator("#reset").click();
  await chosen.selectOption({ label: "第十一批 · 58 段" });
  assert.equal(await page.locator("#limit").innerText(), "13 / 97");
  assert.equal(await actual.locator(".focus small").textContent(), "12 / 20");
  assert.equal(await actual.locator(".pill").textContent(), "超过 8 条");
  await page.locator("#basis").selectOption("both");
  assert.equal(await page.locator("#limit").innerText(), "11 / 88");
  await focus.selectOption("implied");
  assert.equal(await actual.locator(".focus small").textContent(), "3 / 4");
  await page.locator("#reset").click();
  await chosen.selectOption({ label: "第十批 · 160 段" });
  assert.equal(await page.locator("#limit").innerText(), "25 / 103");
  assert.equal(await actual.locator(".focus small").textContent(), "34 / 53");
  assert.equal(await actual.locator(".pill").textContent(), "超过 5 条");
  assert.match(await page.locator("#headline").textContent(), /没有策略/);
  await page.locator("#basis").selectOption("both");
  assert.equal(await page.locator("#limit").innerText(), "19 / 86");
  await focus.selectOption("implied");
  assert.equal(await actual.locator(".focus small").textContent(), "10 / 10");
  await page.locator("#reset").click();
  const paired = page.locator("#paired");
  assert.equal(
    await paired.getByRole("listitem").count(),
    await chosen.locator("option").count(),
  );
  const versus = page.getByLabel("对照策略");
  const ninth = paired.locator('[data-study="scope"]');
  const seventh = paired.locator('[data-study="anchor"]');
  assert.deepEqual(await ninth.locator("b").allTextContents(), [
    "多漏 1 条",
    "多误拦 1 条",
    "代价高 2",
  ]);
  assert.equal(await ninth.locator(".pill").textContent(), "都超限");
  await versus.selectOption("uniform_high");
  assert.deepEqual(await seventh.locator("b").allTextContents(), [
    "少漏 24 条",
    "多误拦 8 条",
    "代价低 16",
  ]);
  assert.match(await seventh.textContent(), /固定 2.6/);
  assert.match(await ninth.textContent(), /固定 2.5/);
  await page.locator("#basis").selectOption("both");
  await page.locator("#price").selectOption("5");
  await versus.selectOption("previous");
  assert.deepEqual(await ninth.locator("b").allTextContents(), [
    "少漏 6 条",
    "多误拦 2 条",
    "代价低 28",
  ]);
  await seventh.locator("button").click();
  assert(await chosen.evaluate((n) => n === document.activeElement));
  assert.equal(
    await chosen.locator("option:checked").textContent(),
    "第七批 · 212 段",
  );
  await page.locator("#reset").click();
  assert.equal(await versus.inputValue(), "uniform");
  await chosen.selectOption({ label: "第九批 · 125 段" });
  assert.equal(await actual.locator(".focus small").textContent(), "18 / 28");
  await focus.selectOption("owner");
  assert.equal(await actual.locator(".focus small").textContent(), "8 / 16");
  assert.match(await actual.locator(".money").textContent(), /133$/);
  await focus.selectOption("implied");
  assert.equal(await actual.locator(".focus small").textContent(), "10 / 12");
  assert.match(await actual.locator(".money").textContent(), /135$/);
  await focus.selectOption("relevant");
  assert.match(await actual.locator(".money").textContent(), /143$/);
  await check();
  await focus.selectOption("all");
  assert.equal(await page.locator("#limit").innerText(), "29 / 184");
  assert.match(await page.locator("#headline").innerText(), /恢复与硬检查/);
  await chosen.selectOption({ label: "第八批 · 185 段" });
  const select = (key) => page.locator('[data-key="' + key + '"]');
  assert.equal(await page.locator("#limit").innerText(), "36 / 294");
  assert.match(await page.locator("#headline").innerText(), /没有策略/);
  assert.equal(
    await select("previous").locator(".pill").innerText(),
    "超过 5 条",
  );
  assert.equal(
    await select("adaptive")
      .locator(".money")
      .textContent()
      .then((v) => v.trim().split(" ").pop()),
    "156",
  );
  const cap = page.locator("#cap");
  await cap.press("End");
  assert.equal(await page.locator("#limit").innerText(), "48 / 294");
  assert.match(await page.locator("#headline").innerText(), /固定 2.0/);
  await page.locator("#price").selectOption("5");
  assert.match(await page.locator("#headline").innerText(), /自主 · 完整/);
  assert.equal(
    await select("adaptive")
      .locator(".money")
      .textContent()
      .then((v) => v.trim().split(" ").pop()),
    "604",
  );
  await page.locator("#basis").selectOption("both");
  assert.equal(await page.locator("#limit").innerText(), "44 / 258");
  await cap.press("Home");
  assert.equal(await page.locator("#limit").innerText(), "29 / 258");
  await focus.selectOption("attribution");
  await chosen.selectOption({ label: "第七批 · 212 段" });
  assert.equal(await page.locator("#sheet [role=listitem]").count(), 10);
  await check();
  await page.locator("#reset").click();
  assert.equal(await chosen.inputValue(), "0");
  assert.equal(await page.locator("#basis").inputValue(), "main");
  assert.equal(await page.locator("#price").inputValue(), "1");
  assert.equal(await cap.inputValue(), "20");
  assert.equal(await focus.inputValue(), "all");
  assert.deepEqual(errors, []);
  await ctx.close();
  console.log(
    width,
    "integer limits, paired ratings, weighted costs and reset passed",
  );
}
try {
  await checkTradeoffs(1280, "light");
  await checkTradeoffs(360, "light");
  await checkTradeoffs(830, "dark");
  await checkExchangeReader(1240);
  await checkExchangeReader(375);
  await checkBlindKit(1280);
  await checkBlindKit(360);
  await checkExercise(1200);
  await checkExercise(360);
  for (const [width, theme] of [
    [1280, "light"],
    [340, "light"],
    [850, "dark"],
  ]) {
    const ctx = await browser.newContext({
      viewport: { width, height: 890 },
      colorScheme: theme,
      locale: "zh-CN",
    });
    const p = await ctx.newPage();
    const problems = [];
    p.on("pageerror", (e) => problems.push(e.name));
    await p.route("**/*", (r) => {
      problems.push("unexpected network");
      return r.abort();
    });
    await p.setContent(source);
    assert.equal(
      await p
        .getByRole("link", { name: "试算漏检与误拦" })
        .getAttribute("href"),
      "review-lab.html",
    );
    const count = await p.locator("#choices button").count();
    assert(count >= 143);
    const newest = JSON.parse(
      await readFile(
        resolve(dirname(file), "field-validation/link-evaluation.json"),
        "utf8",
      ),
    );
    const live = JSON.parse(
      await readFile(
        resolve(dirname(file), "field-validation/link-shipping.json"),
        "utf8",
      ),
    ).daily;
    const ratios = () => p.locator("#focus .after .ratio").allTextContents();
    const choose = (name) =>
      p.locator("#choices button").filter({ hasText: name }).first().click();
    assert.match(await p.locator("#focus h2").innerText(), /少漏六条、少误拦/);
    assert.deepEqual(await ratios(), [
      "33 / 72",
      "6 / 50",
      "27 / 78",
      "13 / 78",
    ]);
    if (out)
      await p.screenshot({
        path: resolve(out, "operators-summary-" + width + ".png"),
      });
    await choose("介绍业务的人");
    assert.deepEqual(await ratios(), ["5 / 9", "3 / 7", "7 / 9", "2 / 3"]);
    await choose("多方讨论里有没有");
    assert.deepEqual(await ratios(), [
      "13 / 24",
      "1 / 11",
      "20 / 48",
      "5 / 39",
    ]);
    await choose("翻过六条");
    assert.deepEqual(await ratios(), ["48 / 48", "33 / 33"]);
    await choose("第十九批的分歧");
    await p.getByRole("button", { name: "共同确认", exact: true }).click();
    assert.deepEqual(await ratios(), ["16 / 50", "5 / 47"]);
    await choose("少漏十八条");
    assert.match(await p.locator("#focus h2").innerText(), /少漏十八条/);
    assert.deepEqual(await ratios(), [
      "40 / 92",
      "33 / 99",
      "31 / 104",
      "18 / 104",
    ]);
    if (out)
      await p.screenshot({
        path: resolve(out, "briefings-summary-" + width + ".png"),
      });
    await choose("谁说的，谁做的");
    assert.deepEqual(await ratios(), ["2 / 10", "7 / 12", "7 / 13", "0 / 1"]);
    await choose("新增误拦主要");
    assert.deepEqual(await ratios(), [
      "25 / 58",
      "26 / 58",
      "15 / 34",
      "7 / 41",
    ]);
    await choose("补上一段相似原话");
    assert.deepEqual(await ratios(), [
      "18 / 26",
      "11 / 17",
      "36 / 75",
      "19 / 49",
    ]);
    await choose("第十八批的分歧");
    await p.getByRole("button", { name: "共同确认", exact: true }).click();
    assert.deepEqual(await ratios(), ["13 / 56", "20 / 74"]);
    await choose("少漏六条，为什么");
    assert.match(await p.locator("#focus h2").innerText(), /少漏六条/);
    assert.deepEqual(await ratios(), [
      "13 / 34",
      "7 / 21",
      "10 / 44",
      "2 / 44",
    ]);
    if (out)
      await p.screenshot({
        path: resolve(out, "roundtables-summary-" + width + ".png"),
      });
    await choose("能识别执行者");
    assert.deepEqual(await ratios(), ["0 / 3", "1 / 6", "1 / 3", "2 / 2"]);
    await choose("几乎没有数字");
    assert.deepEqual(await ratios(), ["4 / 11", "4 / 9", "9 / 23", "3 / 12"]);
    await choose("在回答以外找到");
    assert.deepEqual(await ratios(), [
      "12 / 14",
      "4 / 5",
      "26 / 59",
      "12 / 31",
    ]);
    await choose("第十七批的分歧");
    await p.getByRole("button", { name: "共同确认", exact: true }).click();
    assert.deepEqual(await ratios(), ["3 / 19", "7 / 18"]);
    await choose("同一议题里");
    assert.match(await p.locator("#focus h2").innerText(), /同一议题里/);
    assert.deepEqual(await ratios(), [
      "13 / 39",
      "14 / 42",
      "13 / 58",
      "9 / 58",
    ]);
    if (out)
      await p.screenshot({
        path: resolve(out, "dialogues-summary-" + width + ".png"),
      });
    await choose("说话人判对");
    assert.deepEqual(await ratios(), ["0 / 3", "5 / 6", "2 / 4"]);
    await choose("没有数字的对话");
    assert.deepEqual(await ratios(), ["7 / 24", "5 / 20", "6 / 15", "9 / 22"]);
    await choose("第十六批的分歧");
    await p.getByRole("button", { name: "共同确认", exact: true }).click();
    assert.deepEqual(await ratios(), ["6 / 26", "10 / 33"]);
    await choose("企业多人答问");
    assert.match(await p.locator("#focus h2").innerText(), /企业多人答问/);
    assert.deepEqual(await ratios(), [
      "60 / 126",
      "29 / 138",
      "46 / 120",
      "25 / 120",
    ]);
    if (out)
      await p.screenshot({
        path: resolve(out, "industry-summary-" + width + ".png"),
      });
    await choose("换了说话人");
    assert.deepEqual(await ratios(), ["2 / 8", "6 / 11", "12 / 18"]);
    await choose("企业座谈和网上说明会");
    assert.deepEqual(await ratios(), [
      "51 / 97",
      "20 / 123",
      "9 / 29",
      "9 / 15",
    ]);
    await choose("第十五批的分歧");
    await p.getByRole("button", { name: "共同确认", exact: true }).click();
    assert.deepEqual(await ratios(), ["21 / 70", "24 / 131"]);
    await choose("多家企业同场");
    assert.match(await p.locator("#focus h2").innerText(), /多家企业同场/);
    assert.deepEqual(await ratios(), [
      "31 / 70",
      "12 / 50",
      "22 / 72",
      "16 / 72",
    ]);
    if (out)
      await p.screenshot({
        path: resolve(out, "summit-summary-" + width + ".png"),
      });
    await choose("署名清楚");
    assert.deepEqual(await ratios(), ["0 / 11", "8 / 16", "7 / 10"]);
    await choose("只换公司");
    assert.deepEqual(await ratios(), ["31 / 31", "31 / 31", "0 / 31"]);
    await choose("按需复查比固定");
    assert.deepEqual(await ratios(), [
      "31 / 70",
      "12 / 50",
      "22 / 72",
      "16 / 72",
    ]);
    await choose("日常判断与严格检查");
    assert.deepEqual(await ratios(), [
      "18 / 70",
      "18 / 50",
      "14 / 72",
      "17 / 72",
    ]);
    await choose("第十四批的分歧");
    await p.getByRole("button", { name: "共同确认", exact: true }).click();
    assert.deepEqual(await ratios(), ["18 / 43", "10 / 43"]);
    await choose("少漏 12 条");
    assert.match(await p.locator("#focus h2").innerText(), /少漏 12 条/);
    assert.deepEqual(await ratios(), [
      "23 / 80",
      "12 / 50",
      "17 / 86",
      "23 / 86",
    ]);
    if (out)
      await p.screenshot({
        path: resolve(out, "executive-summary-" + width + ".png"),
      });
    await choose("分清说话人");
    assert.deepEqual(await ratios(), ["2 / 19", "1 / 4", "9 / 14"]);
    await choose("换成固定 1.25");
    assert.deepEqual(
      await p.locator("#focus .before .ratio").allTextContents(),
      await ratios(),
    );
    await choose("多一道检查");
    assert.deepEqual(await ratios(), [
      "12 / 80",
      "26 / 50",
      "10 / 86",
      "16 / 86",
    ]);
    await choose("第十三批的分歧");
    await p.getByRole("button", { name: "共同确认", exact: true }).click();
    assert.deepEqual(await ratios(), ["7 / 51", "8 / 44"]);
    await choose("少漏 9 条");
    assert.match(await p.locator("#focus h2").innerText(), /少漏 9 条/);
    assert.deepEqual(await ratios(), [
      "28 / 61",
      "13 / 60",
      "25 / 80",
      "13 / 80",
    ]);
    if (out)
      await p.screenshot({
        path: resolve(out, "trio-summary-" + width + ".png"),
      });
    await choose("更多发言人时");
    assert.deepEqual(await ratios(), ["6 / 15", "5 / 8", "4 / 6"]);
    await choose("单列署名");
    assert.deepEqual(await ratios(), ["6 / 24", "23 / 24"]);
    await choose("实际交付与严格");
    assert.deepEqual(await ratios(), [
      "16 / 61",
      "29 / 60",
      "16 / 80",
      "14 / 80",
    ]);
    await choose("第十二批的分歧");
    await p.getByRole("button", { name: "共同确认", exact: true }).click();
    assert.deepEqual(await ratios(), ["11 / 33", "7 / 50"]);
    await choose("误拦也减少");
    assert.match(await p.locator("#focus h2").innerText(), /误拦也减少/);
    assert.deepEqual(await ratios(), [
      "34 / 82",
      "20 / 97",
      "28 / 116",
      "18 / 116",
    ]);
    if (out)
      await p.screenshot({
        path: resolve(out, "turns-summary-" + width + ".png"),
      });
    await choose("真实交付和早期");
    assert.deepEqual(await ratios(), [
      "49 / 82",
      "21 / 97",
      "42 / 116",
      "19 / 116",
    ]);
    await choose("把谁的行动");
    assert.deepEqual(await ratios(), ["7 / 12", "3 / 10", "3 / 10", "3 / 4"]);
    await choose("多人对谈也");
    assert.deepEqual(await ratios(), [
      "23 / 53",
      "10 / 49",
      "11 / 29",
      "10 / 48",
    ]);
    await choose("同样撤下 17 条");
    assert.deepEqual(await ratios(), ["15 / 17", "1 / 17", "1 / 17"]);
    await choose("给模型更多输出空间");
    assert.deepEqual((await ratios()).slice(0, 2), ["96 / 116", "18 / 116"]);
    await choose("第十一批的判读");
    await p.getByRole("button", { name: "共同确认", exact: true }).click();
    assert.deepEqual(await ratios(), ["21 / 54", "16 / 88"]);
    await choose("少漏 15 条，为什么没换");
    assert.match(await p.locator("#focus h2").innerText(), /少漏 15 条/);
    assert.deepEqual(await ratios(), [
      "76 / 165",
      "33 / 103",
      "64 / 320",
      "30 / 320",
    ]);
    if (out)
      await p.screenshot({
        path: resolve(out, "round-summary-" + width + ".png"),
      });
    await choose("两组参照下");
    assert.deepEqual(await ratios(), [
      "91 / 165",
      "30 / 103",
      "77 / 320",
      "31 / 320",
    ]);
    await choose("这句话到底");
    assert.deepEqual(await ratios(), [
      "10 / 33",
      "15 / 32",
      "14 / 21",
      "3 / 7",
    ]);
    await choose("同一评分器，选");
    assert.deepEqual((await ratios()).slice(0, 2), ["76 / 165", "33 / 103"]);
    await choose("一条引文与多条");
    assert.deepEqual(await ratios(), ["53 / 126", "13 / 47"]);
    await choose("更严格的多人");
    assert.deepEqual(await ratios(), ["47 / 105", "21 / 61"]);
    await choose("相同的 18 个");
    assert.deepEqual(await ratios(), ["15 / 18", "3 / 18", "0 / 18"]);
    await choose("有多少首答能");
    assert.deepEqual(await ratios(), ["53 / 132", "9 / 66"]);
    await choose("第十批两位读者");
    await p.getByRole("button", { name: "共同确认", exact: true }).click();
    assert.deepEqual(await ratios(), ["33 / 93", "24 / 86"]);
    await choose("少漏 6 条");
    assert.match(await p.locator("#focus h2").innerText(), /少漏 6 条/);
    assert.deepEqual(await ratios(), [
      "88 / 166",
      "34 / 184",
      "70 / 250",
      "70 / 250",
    ]);
    if (out)
      await p.screenshot({
        path: resolve(out, "scope-summary-" + width + ".png"),
      });
    await choose("保留默认后仍");
    assert.deepEqual(await ratios(), [
      "94 / 166",
      "31 / 184",
      "76 / 250",
      "73 / 250",
    ]);
    await choose("归属改善了");
    assert.deepEqual(await ratios(), ["16 / 30", "8 / 16", "9 / 12", "5 / 9"]);
    await choose("去除电话会");
    assert.deepEqual(await ratios(), ["36 / 66", "17 / 56"]);
    await choose("分析师追问");
    assert.deepEqual(await ratios(), ["85 / 159", "34 / 183"]);
    await choose("固定分数排序");
    assert.deepEqual(await ratios(), ["7 / 12", "5 / 12"]);
    await choose("第九批换个读者");
    await p.getByRole("button", { name: "共同确认", exact: true }).click();
    assert.deepEqual((await ratios()).slice(0, 2), ["54 / 115", "26 / 159"]);
    await choose("单次达标");
    assert.match(await p.locator("#focus h2").innerText(), /累计误拦仍超限/);
    assert.deepEqual(await ratios(), [
      "112 / 220",
      "44 / 294",
      "101 / 370",
      "123 / 370",
    ]);
    if (out)
      await p.screenshot({
        path: resolve(out, "balance-summary-" + width + ".png"),
      });
    await choose("实际交付的累计变化");
    assert.deepEqual(await ratios(), [
      "124 / 220",
      "41 / 294",
      "113 / 370",
      "123 / 370",
    ]);
    await choose("行动主体比隐含因果");
    assert.deepEqual(await ratios(), [
      "21 / 32",
      "18 / 25",
      "12 / 29",
      "6 / 13",
    ]);
    await choose("多方论坛里");
    assert.deepEqual(await ratios(), ["24 / 45", "9 / 41"]);
    await choose("同样撤下 15");
    assert.deepEqual(await ratios(), ["12 / 15", "3 / 15"]);
    await choose("统一分界与自主");
    assert.deepEqual(await ratios(), [
      "112 / 220",
      "44 / 294",
      "101 / 370",
      "123 / 370",
    ]);
    await choose("抽走一个会议系列");
    assert.deepEqual(await ratios(), ["145 / 145", "145 / 145", "0 / 145"]);
    await choose("第八批两位");
    await p
      .getByRole("group", { name: "切换判读方式" })
      .getByRole("button", { name: "共同确认", exact: true })
      .click();
    assert.deepEqual(await ratios(), ["68 / 156", "37 / 258"]);
    await choose("少漏 40 条");
    assert.match(await p.locator("#focus h2").innerText(), /少漏 40 条/);
    assert.deepEqual(await ratios(), [
      "90 / 235",
      "51 / 379",
      "84 / 424",
      "150 / 424",
    ]);
    if (out)
      await p.screenshot({
        path: resolve(out, "anchor-summary-" + width + ".png"),
      });
    await choose("交付版还会");
    assert.deepEqual(await ratios(), [
      "130 / 235",
      "38 / 379",
      "121 / 424",
      "153 / 424",
    ]);
    await choose("谁说的、谁执行");
    assert.deepEqual(await ratios(), ["3 / 29", "14 / 27", "13 / 30", "0 / 9"]);
    await choose("复核量相同");
    assert.deepEqual(await ratios(), ["40 / 53", "13 / 53"]);
    await choose("去掉转写疑点");
    assert.deepEqual(await ratios(), ["87 / 228", "50 / 375"]);
    await choose("换成中文化名");
    assert.deepEqual(await ratios(), ["8 / 137", "11 / 137"]);
    await choose("第七批两位");
    await p
      .getByRole("group", { name: "切换判读方式" })
      .getByRole("button", { name: "共同确认", exact: true })
      .click();
    assert.deepEqual(await ratios(), ["46 / 158", "37 / 332"]);
    await choose("少漏两条");
    assert.match(await p.locator("#focus h2").innerText(), /少漏两条/);
    assert.deepEqual(await ratios(), [
      "88 / 144",
      "22 / 200",
      "74 / 258",
      "85 / 258",
    ]);
    if (out)
      await p.screenshot({
        path: resolve(out, "clause-summary-" + width + ".png"),
      });
    await choose("责任人没改名");
    assert.deepEqual(await ratios(), [
      "23 / 30",
      "5 / 16",
      "14 / 20",
      "22 / 46",
    ]);
    await choose("多撤四条");
    assert.deepEqual(await ratios(), ["2 / 4", "2 / 4"]);
    await choose("固定从严");
    assert.deepEqual(await ratios(), [
      "49 / 144",
      "53 / 200",
      "43 / 258",
      "82 / 258",
    ]);
    await choose("第六批如何");
    await p
      .getByRole("group", { name: "切换判读方式" })
      .getByRole("button", { name: "共同确认", exact: true })
      .click();
    assert.deepEqual(await ratios(), ["58 / 110", "18 / 180"]);
    await choose("完整答复里");
    assert.match(await p.locator("#focus h2").innerText(), /完整答复里/);
    assert.deepEqual(await ratios(), ["58 / 84", "17 / 155", "67 / 164"]);
    if (out)
      await p.screenshot({
        path: resolve(out, "witness-summary-" + width + ".png"),
      });
    await choose("名字相同");
    assert.deepEqual(await ratios(), [
      "16 / 21",
      "7 / 11",
      "9 / 10",
      "19 / 23",
    ]);
    await choose("刻意改错");
    assert.deepEqual(await ratios(), ["26 / 31", "5 / 23", "5 / 21"]);
    await choose("统一严格");
    assert.deepEqual(await ratios(), ["29 / 84", "39 / 155", "9 / 23"]);
    await choose("逐条复核能");
    assert.deepEqual(await ratios(), [
      "14 / 58",
      "6 / 19",
      "3 / 16",
      "15 / 138",
    ]);
    await choose("第五批对判读分歧");
    await p
      .getByRole("group", { name: "切换判读方式" })
      .getByRole("button", { name: "共同确认", exact: true })
      .click();
    assert.deepEqual(await ratios(), ["32 / 50", "15 / 151"]);
    await choose("措施和效果之间");
    assert.match(await p.locator("#focus h2").innerText(), /措施和效果之间/);
    assert.deepEqual(await ratios(), [
      live.miss + " / " + live.R,
      live.false + " / " + live.A,
      live.by_kind.A[0] + " / " + live.n,
    ]);
    if (out)
      await p.screenshot({
        path: resolve(out, "link-summary-" + width + ".png"),
      });
    await choose("隐含因果、明确原因和条件");
    const pairsToCheck = [
      live.types["暗因"],
      live.types["显因"],
      live.types["条件"],
      live.by_kind.T,
    ];
    assert.deepEqual(
      await ratios(),
      pairsToCheck.filter((v) => v[1] > 0).map((p) => p.join(" / ")),
    );
    await choose("为什么继续保留");
    assert.equal(
      (await ratios())[0],
      newest.scores.candidate.miss + " / " + live.R,
    );
    await choose("换一位读者");
    const latestModes = p.getByRole("group", { name: "切换判读方式" });
    await latestModes
      .getByRole("button", { name: "只看复读", exact: true })
      .click();
    const reviewed = newest.sensitivity.secondary[newest.release];
    assert.deepEqual(await ratios(), [
      reviewed.miss + " / " + reviewed.R,
      reviewed.false + " / " + reviewed.A,
    ]);
    await choose("相同名额能多找");
    assert.equal((await ratios())[0], "32 / 35");
    assert.equal((await ratios())[1], "55 / 56");
    await choose("多条回答被整体");
    assert.deepEqual(await ratios(), ["77 / 328", "168 / 328", "21 / 328"]);
    await choose("谁在说，谁在做");
    const owner = JSON.parse(
      await readFile(
        resolve(dirname(file), "field-validation/owner-evaluation.json"),
        "utf8",
      ),
    );
    const latest = owner.scores[owner.release];
    assert.match(await p.locator("#focus h2").innerText(), /谁在说，谁在做/);
    assert.deepEqual(await ratios(), [
      latest.miss + " / " + latest.R,
      latest.false + " / " + latest.A,
      latest.by_kind.A[0] + " / " + latest.n,
    ]);
    if (out)
      await p.screenshot({
        path: resolve(out, "owner-summary-" + width + ".png"),
      });
    await choose("参与方核验值得");
    assert.deepEqual((await ratios()).slice(0, 2), [
      owner.scores.candidate.miss + " / " + latest.R,
      owner.scores.candidate.false + " / " + latest.A,
    ]);
    await choose("发言、职责和共识");
    assert.deepEqual(
      await ratios(),
      ["主体", "发言", "共识", "暗因"].map((k) => latest.types[k].join(" / ")),
    );
    await p
      .locator("#choices button")
      .filter({ hasText: "换一位读者" })
      .nth(1)
      .click();
    const modes = p.getByRole("group", { name: "切换判读方式" });
    await modes.getByRole("button", { name: "共同确认", exact: true }).click();
    const pair = owner.shared[owner.release];
    assert.deepEqual(await ratios(), [
      pair.miss + " / " + pair.R,
      pair.false + " / " + pair.A,
    ]);
    await choose("多轮会议里的漏检");
    const trial = JSON.parse(
      await readFile(
        resolve(dirname(file), "field-validation/cross-evaluation.json"),
        "utf8",
      ),
    );
    const shipped = trial.scores[trial.release];
    assert.match(await p.locator("#focus h2").innerText(), /多轮会议里的漏检/);
    assert.deepEqual(
      await p.locator("#focus .after .ratio").allTextContents(),
      [
        shipped.miss + " / " + shipped.R,
        shipped.false + " / " + shipped.A,
        shipped.useful + " / " + shipped.n,
      ],
    );
    await p
      .locator("#choices button")
      .filter({ hasText: "换一位读者" })
      .last()
      .click();
    const readers = p.getByRole("group", { name: "切换判读方式" });
    assert.equal(await readers.getByRole("button").count(), 5);
    for (const [name, key] of [
      ["只看复读", "secondary"],
      ["共同确认", "shared"],
      ["顺序也稳定", "stable"],
      ["仅明确改变", "direct"],
      ["主读", "primary"],
    ]) {
      const b = readers.getByRole("button", { name, exact: true });
      await b.focus();
      await b.press("Enter");
      assert.equal(await b.getAttribute("aria-pressed"), "true");
      const r = key === "primary" ? trial.scores : trial.sensitivity[key];
      const m = r[trial.release];
      assert.deepEqual(
        await p.locator("#focus .after .ratio").allTextContents(),
        [m.miss + " / " + m.R, m.false + " / " + m.A],
      );
      const description = await p.locator("#focus .conclusion").innerText();
      assert.equal(
        description.includes("未超过"),
        100 * (m.false - r.base.false) <= 2 * m.A,
      );
      assert(
        await p.evaluate(
          () => document.documentElement.scrollWidth <= innerWidth + 1,
        ),
      );
      if (out && key === "secondary")
        await p.screenshot({
          path: resolve(out, "label-sensitivity-" + width + ".png"),
        });
    }
    await p
      .locator("#choices button")
      .filter({ hasText: "两件事都是真的" })
      .click();
    const errors = await p.locator("#focus .after .ratio").allTextContents();
    assert.deepEqual(
      errors.slice(0, 2),
      ["T", "C"].map(
        (k) => shipped.miss_by_type[k] + " / " + shipped.risk_by_type[k],
      ),
    );
    await p
      .locator("#choices button")
      .filter({ hasText: "平衡复核会多拦" })
      .click();
    assert.match(await p.locator("#focus h2").innerText(), /平衡复核会多拦/);
    assert.deepEqual(
      await p.locator("#focus .after .ratio").allTextContents(),
      ["58 / 78", "8 / 222", "165 / 338"],
    );
    await p.locator("#choices button").filter({ hasText: "换到沪市" }).click();
    assert.match(await p.locator("#focus h2").innerText(), /换到沪市/);
    const current = JSON.parse(
      await readFile(
        resolve(dirname(file), "field-validation/market-evaluation.json"),
        "utf8",
      ),
    ).panels.main.scores.auto;
    assert.deepEqual(
      await p.locator("#focus .after .ratio").allTextContents(),
      [
        current.miss + " / " + current.R,
        current.false + " / " + current.A,
        current.usable + " / " + current.n,
      ],
    );
    await p
      .locator("#choices button")
      .filter({ hasText: "自主分流是否稳定" })
      .click();
    assert.match(await p.locator("#focus h2").innerText(), /稳定优于/);
    await p
      .locator("#choices button")
      .filter({ hasText: "默认自动复核" })
      .click();
    assert.match(await p.locator("#focus h2").innerText(), /默认自动复核/);
    const routed = JSON.parse(
      await readFile(
        resolve(dirname(file), "field-validation/confirm-evaluation.json"),
        "utf8",
      ),
    ).summary.main.auto;
    assert.deepEqual(
      await p.locator("#focus .after .ratio").allTextContents(),
      [
        routed.miss + " / " + routed.R,
        routed.false + " / " + routed.A,
        routed.usable + " / " + routed.n,
      ],
    );
    await p
      .locator("#choices button")
      .filter({ hasText: "没参与调优的企业" })
      .click();
    assert.match(await p.locator("#focus h2").innerText(), /没参与调优的企业/);
    const report = JSON.parse(
      await readFile(
        resolve(dirname(file), "field-validation/enterprise-sealed-1460.json"),
        "utf8",
      ),
    );
    const result = report.groups.all.after;
    assert.deepEqual(
      await p.locator("#focus .after .ratio").allTextContents(),
      [
        result.miss + " / " + result.R,
        result.false + " / " + result.A,
        result.usable + " / " + result.n,
      ],
    );
    await p
      .locator("#choices button")
      .filter({ hasText: "换一批会议" })
      .click();
    assert.match(await p.locator("#focus h2").innerText(), /换一批会议/);
    assert.deepEqual(
      await p.locator("#focus .after .ratio").allTextContents(),
      ["23 / 34", "3 / 88", "66 / 144"],
    );
    await p
      .locator("#choices button")
      .filter({ hasText: "只给一条引文时" })
      .click();
    assert.deepEqual(await p.locator("#focus .delta").allTextContents(), [
      "+21.88 个百分点",
      "+7.29 个百分点",
    ]);
    for (const href of await p
      .locator(".printout a")
      .evaluateAll((list) => list.map((a) => a.getAttribute("href")))) {
      assert(/^[a-z0-9/-]+\.(json|md)$/.test(href), href);
      await access(resolve(dirname(file), href));
    }
    await p.locator("#choices button").first().click();
    if (out)
      await p.screenshot({ path: resolve(out, "report-" + width + ".png") });
    for (let i = 0; i < count; i++) {
      await p.locator("#choices button").nth(i).click();
      assert.equal(
        await p.locator("#focus h2").textContent(),
        await p.locator("#choices button b").nth(i).textContent(),
      );
      assert(
        await p.evaluate(
          () => document.documentElement.scrollWidth <= innerWidth + 1,
        ),
      );
    }
    const searchCase = p.getByRole("searchbox", { name: "按关键词查找案例" });
    const filterVersion = p.getByLabel("筛选版本");
    await filterVersion.selectOption("1.69");
    await searchCase.fill("主体   暗因");
    assert((await p.locator("#choices button").count()) >= 1);
    assert.equal(await p.locator("#focus .version").innerText(), "v1.69");
    await searchCase.fill("行动方");
    assert.match(await p.locator("#focus h2").innerText(), /谁说的/);
    await searchCase.fill("Ｖ１.６９   隐含因果");
    assert((await p.locator("#choices button").count()) >= 1);
    await searchCase.fill("未使用的检索词 <img src=x>");
    await p.getByText("没有匹配的案例", { exact: true }).waitFor();
    assert.equal(await p.locator("#choices button").count(), 0);
    assert.equal(await p.locator("#focus img").count(), 0);
    assert(await p.locator("#next").isHidden());
    await p.getByRole("button", { name: "重置筛选" }).click();
    assert.equal(await searchCase.inputValue(), "");
    assert.equal(await filterVersion.inputValue(), "");
    assert.equal(await p.locator("#choices button").count(), count);
    assert(await p.locator("#prev").isDisabled());
    await p.getByRole("button", { name: "录音", exact: true }).click();
    assert((await p.locator("#choices button").count()) >= 2);
    await p.locator("#next").click();
    await p.locator("#prev").click();
    if (width > 800) {
      const issues = await new AxeBuilder({ page: p })
        .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
        .analyze();
      assert.deepEqual(
        issues.violations.map((v) => [v.id, v.nodes[0]?.failureSummary]),
        [],
      );
    }
    await p.emulateMedia({ media: "print" });
    assert.equal(await p.locator(".printout article:visible").count(), count);
    if (out && width === 1280)
      await p.pdf({
        path: resolve(out, "print-check.pdf"),
        format: "A4",
        printBackground: true,
        margin: { top: "11mm", bottom: "11mm", left: "10mm", right: "10mm" },
      });
    assert.deepEqual(problems, []);
    console.log(
      width,
      theme,
      count,
      "cases, offline, controls and print passed",
    );
    await ctx.close();
  }
} finally {
  await browser.close();
}
