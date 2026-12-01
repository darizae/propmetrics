// Reproducible, non-narrated 16:9 local demonstration with real API and agents.
import { chromium, expect } from "@playwright/test";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { createHash } from "node:crypto";
import { execFile } from "node:child_process";
import { promisify } from "node:util";
import { fileURLToPath } from "node:url";
import { resolve, join } from "node:path";
import { performance } from "node:perf_hooks";

const base = new URL(process.env.PM_BROWSER_URL || "http://127.0.0.1:8000");
if (base.protocol !== "http:" || base.hostname !== "127.0.0.1")
  throw Error("The rehearsal requires an HTTP loopback service.");
const root = fileURLToPath(new URL("../../", import.meta.url));
const output = resolve(process.env.PM_DEMO_OUTPUT || "test-results/demo-16x9");
await mkdir(output, { recursive: true });
const sha = (bytes) => createHash("sha256").update(bytes).digest("hex");
const ready = await (await fetch(new URL("/health/ready", base))).json();
const parity = JSON.parse(
  await readFile(
    join(root, "docs/testing/evidence/worker4/official-agent-parity.json"),
    "utf8",
  ),
);
if (ready.status !== "ready" || ready.snapshot_id !== parity.snapshot_id)
  throw Error("Rehearsal requires the pinned reviewed official snapshot.");

const browser = await chromium.launch({
  headless: true,
  args: [
    "--enable-webgl",
    "--use-angle=swiftshader",
    "--enable-unsafe-swiftshader",
  ],
});
const page = await browser.newPage({
  viewport: { width: 1920, height: 1080 },
  reducedMotion: "reduce",
});
const errors = [];
const external = [];
page.on("pageerror", (e) => errors.push(String(e)));
page.on("request", (r) => {
  if (/^https?:/.test(r.url()) && new URL(r.url()).origin !== base.origin)
    external.push(r.url());
});
const start = performance.now();
const steps = [];
const files = {};
async function stage(name, action) {
  const before = performance.now();
  await action();
  steps.push({ name, elapsed_seconds: (performance.now() - before) / 1000 });
}
async function shot(name) {
  const filename = name + ".png";
  await page.screenshot({
    path: join(output, filename),
    animations: "disabled",
  });
  const bytes = await readFile(join(output, filename));
  files[filename] = {
    sha256: sha(bytes),
    bytes: bytes.length,
    viewport: page.viewportSize(),
  };
}
async function choose(label, option) {
  await page.getByRole("combobox", { name: label, exact: true }).click();
  await page.getByRole("option", { name: option }).click();
}
async function municipality(label) {
  await page
    .getByRole("textbox", { name: label + " municipality search" })
    .fill("Düsseldorf");
  await choose(label + " municipality", /Düsseldorf/);
}
let artifact;
try {
  await stage("Overview: 2023 Düsseldorf W, exact median", async () => {
    await page.goto(base.href);
    await expect(
      page.getByRole("heading", { name: "Land value intelligence" }),
    ).toBeVisible();
    await choose("Selection reference date", "2023-01-01");
    await municipality("Selection");
    await page.getByRole("button", { name: "Apply selection" }).click();
    await expect(page.locator(".metric").first()).toHaveText("1,200 €/m²", {
      timeout: 30000,
    });
    await expect(page.locator(".chart svg").first()).toBeVisible({
      timeout: 30000,
    });
    await page.evaluate(() => scrollTo(0, 0));
    await shot("01-overview");
  });
  await stage("Explore: bounded map and keyboard zone retrieval", async () => {
    await page.getByRole("link", { name: "Explore", exact: true }).click();
    await choose("Selection reference date", "2023-01-01");
    await municipality("Selection");
    await page.getByRole("button", { name: "Apply selection" }).click();
    await page
      .getByRole("textbox", { name: "Viewport (west, south, east, north)" })
      .fill("6.75,51.20,6.85,51.30");
    await page.getByRole("button", { name: "Apply coordinates" }).click();
    await expect(
      page.getByRole("button", { name: "Apply visible map area" }),
    ).toBeEnabled({ timeout: 30000 });
    const inspect = page.getByRole("button", { name: /^Inspect / }).first();
    await expect(inspect).toBeVisible({ timeout: 30000 });
    await page.locator(".map-frame").scrollIntoViewIfNeeded();
    await shot("02-map");
    await inspect.focus();
    await page.keyboard.press("Enter");
    await expect(
      page.getByText(/Geometry: (original|simplified|unavailable)/),
    ).toBeVisible({ timeout: 30000 });
    await page
      .getByRole("button", { name: "Close detail" })
      .scrollIntoViewIfNeeded();
    await shot("03-zone");
    await page.getByRole("button", { name: "Close detail" }).click();
  });
  await stage(
    "Compare: reviewed cross-sections, export exact artifact",
    async () => {
      await page.getByRole("link", { name: "Compare", exact: true }).click();
      await municipality("Cohort A");
      await page.getByRole("button", { name: "Apply cohort a" }).click();
      await municipality("Cohort B");
      await page.getByRole("button", { name: "Apply cohort b" }).click();
      await expect(
        page.getByRole("cell", { name: "1,200 €/m²", exact: true }),
      ).toBeVisible({ timeout: 30000 });
      await expect(
        page.getByRole("cell", { name: "960 €/m²", exact: true }),
      ).toBeVisible({ timeout: 30000 });
      await expect(
        page.getByText("No percentage change is asserted."),
      ).toBeVisible();
      await expect(page.locator(".chart svg").first()).toBeVisible({
        timeout: 30000,
      });
      const downloads = [];
      const onDownload = (d) => downloads.push(d);
      page.on("download", onDownload);
      await page.getByRole("button", { name: "Export CSV + artifact" }).click();
      await expect.poll(() => downloads.length, { timeout: 30000 }).toBe(2);
      page.off("download", onDownload);
      const csv = await readFile(
        await downloads
          .find((d) => d.suggestedFilename().endsWith(".csv"))
          .path(),
      );
      artifact = await readFile(
        await downloads
          .find((d) => d.suggestedFilename().endsWith(".json"))
          .path(),
      );
      expect(sha(csv)).toBe(parity.results.compare_export.sha256);
      expect(JSON.parse(artifact.toString())).toEqual(
        parity.results.compare_export.artifact,
      );
      await page.evaluate(() => scrollTo(0, 0));
      await shot("04-compare");
    },
  );
  await stage(
    "External deterministic SDK/CLI/HTTP parity (no model)",
    async () => {
      const receipt = join(output, "agent-parity.json");
      await promisify(execFile)(
        join(root, ".venv/bin/python"),
        [
          "-m",
          "scripts.agent_smoke_v2",
          "--url",
          base.origin,
          "--output",
          receipt,
        ],
        { cwd: root, timeout: 120000 },
      );
      const data = JSON.parse(await readFile(receipt, "utf8"));
      expect(data.results.compare_export.artifact).toEqual(
        JSON.parse(artifact.toString()),
      );
      await page.getByRole("link", { name: "Agent", exact: true }).click();
      await expect(
        page.getByRole("heading", { name: "Agent & reproducibility" }),
      ).toBeVisible();
      await shot("05-agent");
    },
  );
  await stage("Import: exact identity, theme and mobile", async () => {
    await page.locator('input[type="file"]').setInputFiles({
      name: "analysis.json",
      mimeType: "application/json",
      buffer: artifact,
    });
    await expect(
      page.getByText("Exact analysis identity verified."),
    ).toBeVisible({ timeout: 30000 });
    await shot("06-replay");
    await page
      .getByRole("button", { name: "Toggle light or dark mode" })
      .click();
    await page.getByRole("button", { name: "Switch colour theme" }).click();
    await expect(page.locator("html")).toHaveAttribute(
      "data-marisma-mode",
      "dark",
    );
    await expect(page.locator("html")).toHaveAttribute(
      "data-marisma-accent",
      "tidal-blue",
    );
    await shot("07-dark-blue");
    await page.setViewportSize({ width: 360, height: 800 });
    await expect
      .poll(() => page.evaluate(() => document.documentElement.scrollWidth))
      .toBeLessThanOrEqual(360);
    await shot("08-mobile");
  });
  await stage(
    "Reset: new browser session defaults and pinned snapshot",
    async () => {
      const reset = await browser.newPage({
        viewport: { width: 1920, height: 1080 },
      });
      try {
        await reset.goto(base.href);
        await expect(reset.locator(".metrics")).toBeVisible({ timeout: 30000 });
        await expect(reset.locator("html")).toHaveAttribute(
          "data-marisma-mode",
          "light",
        );
        await expect(reset.locator("html")).toHaveAttribute(
          "data-marisma-accent",
          "reedwater",
        );
        expect(new URL(reset.url()).searchParams.get("snapshot")).toBe(
          ready.snapshot_id,
        );
      } finally {
        await reset.close();
      }
    },
  );
  expect(errors).toEqual([]);
  expect(external).toEqual([]);
  const report = {
    snapshot_id: ready.snapshot_id,
    browser: browser.version(),
    renderer: "headless Chromium SwiftShader",
    total_seconds: (performance.now() - start) / 1000,
    narration: "none; technical walkthrough timing only",
    steps,
    files,
    comparison_analysis_id: parity.results.compare.analysis_id,
    csv_sha256: parity.results.compare_export.sha256,
    page_errors: errors,
    external_requests: external,
  };
  await writeFile(
    join(output, "manifest.json"),
    JSON.stringify(report, null, 2) + "\n",
  );
  console.log(JSON.stringify(report, null, 2));
} finally {
  await browser.close();
}
