/** Self-contained scorecard. Verify links and use a fresh browser context with no network. */
import { readFile, mkdir, access } from "node:fs/promises";
import { dirname, resolve } from "node:path";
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
try {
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
    const count = await p.locator("#choices button").count();
    assert(count >= 29);
    for (const href of await p
      .locator(".printout a")
      .evaluateAll((list) => list.map((a) => a.getAttribute("href")))) {
      assert(/^[a-z0-9/-]+\.(json|md)$/.test(href), href);
      await access(resolve(dirname(file), href));
    }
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
