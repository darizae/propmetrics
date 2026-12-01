import { test, expect } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";
import { createHash } from "node:crypto";
import { readFile, mkdir } from "node:fs/promises";
const official = process.env.PM_OFFICIAL === "1";
const evidence = process.env.PM_SCREENSHOTS;
// The pinned official demo must reproduce the independently executed CLI/MCP receipt.
async function officialParity() {
  return JSON.parse(
    await readFile(
      new URL(
        "../../docs/testing/evidence/worker4/official-agent-parity.json",
        import.meta.url,
      ),
      "utf8",
    ),
  );
}
test.beforeEach(async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  (page as any).__errors = errors;
});
test.afterEach(async ({ page }) => expect((page as any).__errors).toEqual([]));
async function screenshot(page: any, name: string) {
  if (evidence) {
    await mkdir(evidence, { recursive: true });
    await page.screenshot({
      path: evidence + "/" + name + ".png",
      fullPage: true,
    });
  }
}
async function select(page: any, label: string, option: RegExp | string) {
  await page.getByRole("combobox", { name: label, exact: true }).click();
  await page.getByRole("option", { name: option }).click();
}
test("overview, committed URL, export and exact replay", async ({ page }) => {
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "Land value intelligence" }),
  ).toBeVisible();
  await expect(page.getByText("Reference-date observations")).toBeVisible();
  await expect(page.locator(".metrics")).toBeVisible();
  await expect(page.locator(".topline")).toContainText(
    official ? "OFFICIAL SOURCE" : "SYNTHETIC DEMO",
  );
  await select(page, "Selection reference date", "2023-01-01");
  await page
    .getByRole("textbox", { name: "Selection municipality search" })
    .fill(official ? "Düsseldorf" : "Fictional municipality A");
  await select(
    page,
    "Selection municipality",
    official ? /Düsseldorf/ : /Fictional municipality A/,
  );
  const loaded = page.waitForResponse(
    (r) =>
      r.url().endsWith("/aggregate") &&
      r.request().method() === "POST" &&
      r.request().postDataJSON().reference_dates.length === 1 &&
      r.request().postDataJSON().municipality_ids?.length === 1,
  );
  await page.getByRole("button", { name: "Apply selection" }).click();
  const response = await loaded;
  expect(response.ok()).toBeTruthy();
  const data = await response.json();
  if (official) {
    const parity = await officialParity();
    expect(data.snapshot_id).toBe(parity.snapshot_id);
    expect(data.analysis_id).toBe(parity.results.aggregate.analysis_id);
    expect(data.normalized_spec).toEqual(parity.results.aggregate.spec);
  }
  expect(data.rows[0].metrics.median_eur_per_m2).toBe(
    official ? "1200.00" : "200.00",
  );
  await expect(page.locator(".metric").first()).toHaveText(
    official ? "1,200 €/m²" : "200 €/m²",
  );
  await expect(page).toHaveURL(/date=2023-01-01/);
  await screenshot(page, "overview");
  await page.reload();
  await expect(page.locator(".metric").first()).toHaveText(
    official ? "1,200 €/m²" : "200 €/m²",
  );
  const download = page.waitForEvent("download");
  const csvResponse = page.waitForResponse((r) => r.url().endsWith("/export"));
  await page.getByRole("button", { name: "Export CSV + artifact" }).click();
  const file = await download;
  const wire = await csvResponse;
  expect(wire.ok()).toBeTruthy();
  const bytes = await readFile((await file.path())!);
  expect(createHash("sha256").update(bytes).digest("hex")).toBe(
    wire.headers()["x-csv-sha256"],
  );
  expect(bytes.toString()).toContain(data.analysis_id);
  await expect(
    page.getByText("CSV and analysis artifact verified and downloaded."),
  ).toBeVisible();
  await page.getByRole("button", { name: "Reopen / share" }).click();
  await expect(page).toHaveURL(/\/analysis\?state=/);
  await expect(
    page.getByText("Exact analysis identity verified."),
  ).toBeVisible();
  await page.goBack();
  await expect(page.locator(".metric").first()).toHaveText(
    official ? "1,200 €/m²" : "200 €/m²",
  );
});
test("map and exact zone detail, bounds, accessible table", async ({
  page,
}) => {
  await page.goto("/explore");
  await expect(
    page.getByRole("heading", { name: "Explore the zones" }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Apply visible map area" }),
  ).toBeEnabled({ timeout: 20000 });
  if (!official) {
    await page
      .getByRole("textbox", { name: "Viewport (west, south, east, north)" })
      .fill("7.001,51.001,7.009,51.009");
    await page.getByRole("button", { name: "Apply coordinates" }).click();
    await expect(
      page.getByText("1 matching observations; 1 on this page."),
    ).toBeVisible();
  }
  const btn = page.getByRole("button", { name: /^Inspect / }).first();
  await expect(btn).toBeVisible({ timeout: 20000 });
  await btn.click();
  await expect(
    page.getByRole("button", { name: "Close detail" }),
  ).toBeVisible();
  await expect(
    page.getByText(/Geometry: (original|simplified|unavailable)/),
  ).toBeVisible();
  await screenshot(page, "explore");
  await page.getByRole("button", { name: "Close detail" }).click();
  await page.getByRole("button", { name: "Reopen / share" }).click();
  await expect(
    page.getByText("Exact analysis identity verified."),
  ).toBeVisible();
  await page
    .getByRole("button", { name: /^Inspect / })
    .first()
    .click();
  await expect(
    page.getByText(/Geometry: (original|simplified|unavailable)/),
  ).toBeVisible();
  await expect(page).toHaveURL(/\/analysis\?state=/);
  await page.goBack();

  await page.getByRole("button", { name: "Entire cohort table" }).click();
  await expect(
    page.getByRole("button", { name: "Use map area" }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: /^Inspect / }).first(),
  ).toBeVisible();
  await page.getByRole("button", { name: "Use map area" }).click();
  await page
    .getByRole("textbox", { name: "Viewport (west, south, east, north)" })
    .fill("0,0,180,90");
  await page.getByRole("button", { name: "Apply coordinates" }).click();
  await expect(
    page.getByText("Enter a valid bounding box of at most one square degree."),
  ).toBeVisible();
});
test("comparison, aligned histogram, themes, mobile and automated accessibility", async ({
  page,
}) => {
  await page.goto("/compare");
  await expect(
    page.getByRole("heading", { name: "Compare cohorts" }),
  ).toBeVisible();
  await expect(page.getByText("Comparability: unknown")).toBeVisible({
    timeout: 20000,
  });
  if (!official) {
    await select(page, "Cohort A municipality", /Fictional municipality A/);
    await page.getByRole("button", { name: "Apply cohort a" }).click();
    await select(page, "Cohort B municipality", /Fictional municipality A/);
    await page.getByRole("button", { name: "Apply cohort b" }).click();
    await expect(page.getByText("Comparability: confirmed")).toBeVisible({
      timeout: 20000,
    });
    await expect(page.getByText(/Median difference: 50%/)).toBeVisible();
  }
  if (official) {
    await select(page, "Cohort A municipality", /Düsseldorf/);
    await page.getByRole("button", { name: "Apply cohort a" }).click();
    await select(page, "Cohort B municipality", /Düsseldorf/);
    await page.getByRole("button", { name: "Apply cohort b" }).click();
    await expect(page.getByText("Comparability: unknown")).toBeVisible();
    await expect(
      page.getByText("No percentage change is asserted."),
    ).toBeVisible();
    await expect(
      page.getByRole("cell", { name: "1,200 €/m²", exact: true }),
    ).toBeVisible();
    await expect(
      page.getByRole("cell", { name: "960 €/m²", exact: true }),
    ).toBeVisible();
  }
  const exportResponse = page.waitForResponse((r) =>
    r.url().endsWith("/export"),
  );
  const downloads: any[] = [];
  page.on("download", (d) => downloads.push(d));
  await page.getByRole("button", { name: "Export CSV + artifact" }).click();
  const wire = await exportResponse;
  expect(wire.ok()).toBeTruthy();
  await expect.poll(() => downloads.length).toBe(2);
  const csv = downloads.find((d) => d.suggestedFilename().endsWith(".csv"));
  const sidecar = downloads.find((d) =>
    d.suggestedFilename().endsWith(".json"),
  );
  const csvBytes = await readFile((await csv.path())!);
  const artifactBytes = await readFile((await sidecar.path())!);
  const a = JSON.parse(artifactBytes.toString());
  expect(a.operation).toBe("compare");
  expect(a.csv_sha256).toBe(
    createHash("sha256").update(csvBytes).digest("hex"),
  );
  expect(a.analysis_id).toBe(wire.headers()["x-analysis-id"]);
  if (official) {
    const parity = await officialParity();
    expect(a.analysis_id).toBe(parity.results.compare.analysis_id);
    expect(a.spec).toEqual(parity.results.compare.spec);
    expect(a.csv_sha256).toBe(parity.results.compare_export.sha256);
    expect(a).toEqual(parity.results.compare_export.artifact);
  }
  await page.goto("/agent");
  await page.locator('input[type="file"]').setInputFiles({
    name: "analysis.json",
    mimeType: "application/json",
    buffer: artifactBytes,
  });
  await expect(
    page.getByText("Exact analysis identity verified."),
  ).toBeVisible();
  await page.goBack();
  await page.goBack();
  await expect(page.getByText("Distribution · EUR/m²")).toBeVisible({
    timeout: 20000,
  });
  await page.getByText("Exact bin counts (table)").click();
  await screenshot(page, "compare");
  await page.getByRole("button", { name: "Toggle light or dark mode" }).click();
  await page.getByRole("button", { name: "Switch colour theme" }).click();
  await expect(page.locator("html")).toHaveAttribute(
    "data-marisma-mode",
    "dark",
  );
  await expect(page.locator("html")).toHaveAttribute(
    "data-marisma-accent",
    "tidal-blue",
  );
  await screenshot(page, "compare-dark-blue");
  // Audit the settled theme rather than an intermediate CSS color transition.
  await page.evaluate(async () => {
    await new Promise<void>((resolve) =>
      requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
    );
    await Promise.allSettled(
      document
        .getAnimations()
        .filter((a) => Number.isFinite(a.effect?.getComputedTiming().endTime))
        .map((a) => a.finished),
    );
  });
  const audit = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(
    audit.violations.map((v) => ({
      id: v.id,
      impact: v.impact,
      nodes: v.nodes.map((n) => n.target),
    })),
  ).toEqual([]);
  await page.setViewportSize({ width: 360, height: 800 });
  // Recharts observes the resized container asynchronously. Require the
  // document to converge to the same width limit before capturing it.
  await expect
    .poll(() => page.evaluate(() => document.documentElement.scrollWidth))
    .toBeLessThanOrEqual(360);
  await screenshot(page, "compare-mobile");
});
test("agent import and typed invalid share", async ({ page }) => {
  await page.goto("/agent");
  await expect(
    page.getByRole("heading", { name: "Agent & reproducibility" }),
  ).toBeVisible();
  await screenshot(page, "agent");
  await page.goto("/analysis?state=bad");
  await expect(page.getByText(/Invalid|unsupported|SyntaxError/)).toBeVisible();
  await page.goto("/?snapshot=s1-" + "0".repeat(64));
  await expect(page.getByText("Snapshot is not retained.")).toBeVisible();
});
