import { test, expect, type Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

const workspaces = [
  ["/", "Land value intelligence", ".metrics"],
  ["/explore", "Explore the zones", "button:has-text('Inspect ')"],
  ["/compare", "Compare cohorts", "text=Distribution · EUR/m²"],
  ["/data", "Data catalogue", "text=Source provenance"],
  ["/agent", "Agent & reproducibility", "text=Local MCP"],
] as const;

async function settled(page: Page) {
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
}

for (const [path, title, loaded] of workspaces) {
  test(`UI-06: ${title}, all four theme combinations and narrow layout`, async ({
    page,
  }) => {
    test.setTimeout(120000);
    await page.emulateMedia({ reducedMotion: "reduce" });
    await page.goto(path);
    await expect(page.getByRole("heading", { name: title })).toBeVisible();
    await expect(page.locator(loaded).first()).toBeVisible({ timeout: 30000 });
    if (path === "/explore" || path === "/data")
      await expect(
        page.getByRole("button", { name: /^Inspect / }).first(),
      ).toBeVisible();
    if (path === "/explore")
      await expect(
        page.getByRole("button", { name: "Apply visible map area" }),
      ).toBeEnabled({ timeout: 30000 });
    if (path === "/compare" || path === "/")
      await expect(page.locator(".chart svg").first()).toBeVisible({
        timeout: 30000,
      });
    const violations: unknown[] = [];
    for (const [mode, accent] of [
      ["light", "reedwater"],
      ["dark", "reedwater"],
      ["dark", "tidal-blue"],
      ["light", "tidal-blue"],
    ]) {
      const current = await page
        .locator("html")
        .getAttribute("data-marisma-mode");
      if (current !== mode)
        await page
          .getByRole("button", { name: "Toggle light or dark mode" })
          .click();
      if (
        (await page.locator("html").getAttribute("data-marisma-accent")) !==
        accent
      )
        await page.getByRole("button", { name: "Switch colour theme" }).click();
      await expect(page.locator("html")).toHaveAttribute(
        "data-marisma-mode",
        mode,
      );
      await expect(page.locator("html")).toHaveAttribute(
        "data-marisma-accent",
        accent,
      );
      await settled(page);
      const audit = await new AxeBuilder({ page })
        .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
        .analyze();
      for (const v of audit.violations)
        violations.push({
          mode,
          accent,
          id: v.id,
          nodes: v.nodes.map((n) => ({
            target: n.target,
            summary: n.failureSummary,
          })),
        });
    }
    await page.setViewportSize({ width: 360, height: 800 });
    await settled(page);
    // ResponsiveContainer observes layout asynchronously after a viewport resize.
    await expect
      .poll(() => page.evaluate(() => document.documentElement.scrollWidth))
      .toBeLessThanOrEqual(360);
    const nav = page.getByRole("navigation", { name: "Primary" });
    await expect
      .poll(() => nav.evaluate((el) => el.scrollWidth <= el.clientWidth))
      .toBe(true);
    await expect(
      nav.getByRole("link", { name: "Agent", exact: true }),
    ).toBeVisible();
    expect(violations).toEqual([]);
  });
}

test("UI-02/UI-03: keyboard selection, empty cohort and retry", async ({
  page,
}) => {
  test.skip(
    process.env.PM_OFFICIAL === "1",
    "Fictional municipality C is the independent empty oracle",
  );
  await page.setViewportSize({ width: 360, height: 800 });
  await page.goto("/");
  await expect(page.locator(".metrics")).toBeVisible();
  const search = page.getByRole("textbox", {
    name: "Selection municipality search",
  });
  await search.focus();
  await page.keyboard.type("Fictional municipality C");
  await page.keyboard.press("Tab");
  const municipality = page.getByRole("combobox", {
    name: "Selection municipality",
    exact: true,
  });
  await expect(municipality).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(
    page.getByRole("option", { name: /Fictional municipality C/ }),
  ).toBeVisible();
  await expect(
    page.getByRole("option", { name: "All accepted municipalities" }),
  ).toBeFocused();
  await page.keyboard.press("ArrowDown");
  await expect(
    page.getByRole("option", { name: /Fictional municipality C/ }),
  ).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(municipality).toContainText("Fictional municipality C");
  await expect(municipality).toBeFocused();
  const apply = page.getByRole("button", { name: "Apply selection" });
  await page.keyboard.press("Tab");
  await page.keyboard.press("Tab");
  await expect(apply).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(
    page.getByText("No accepted observations match this selection."),
  ).toBeVisible();
  await expect(page.locator(".metric").nth(1)).toHaveText("0");
  await expect(page).toHaveURL(/municipality=00000003/);

  // Fault injection is limited to the first real aggregate request. Retry returns to the actual fixture API.
  let injected = false;
  await page.route("**/api/v1/aggregate", async (route) => {
    const body = route.request().postDataJSON();
    if (!injected && body.reference_dates.length === 1) {
      injected = true;
      await route.fulfill({
        status: 503,
        contentType: "application/json",
        body: JSON.stringify({
          error: {
            code: "not_ready",
            message: "Injected temporary readiness failure.",
          },
        }),
      });
    } else await route.continue();
  });
  await page.reload();
  await expect(
    page.getByText("Injected temporary readiness failure."),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Export CSV + artifact" }),
  ).toHaveCount(0);
  await page.getByRole("button", { name: "Retry" }).click();
  await expect(
    page.getByText("No accepted observations match this selection."),
  ).toBeVisible();
  expect(injected).toBe(true);
});

test("UI-02: superseded aggregate response cannot replace the committed selection", async ({
  page,
}) => {
  test.skip(process.env.PM_OFFICIAL === "1", "Independent fixture A/B medians");
  await page.goto("/");
  await expect(page.locator(".metrics")).toBeVisible();
  let resolveHold!: () => void;
  const hold = new Promise<void>((resolve) => {
    resolveHold = resolve;
  });
  let captured = false,
    delivered = false,
    aborted = false;
  const isA = (request: import("@playwright/test").Request) => {
    const spec = request.postDataJSON();
    return (
      spec?.reference_dates?.length === 1 &&
      spec?.municipality_ids?.[0] === "00000001"
    );
  };
  page.on("requestfailed", (request) => {
    if (request.url().endsWith("/aggregate") && isA(request)) aborted = true;
  });
  await page.route("**/api/v1/aggregate", async (route) => {
    if (!isA(route.request())) return route.continue();
    // Obtain a real server response, but withhold delivery until B is committed.
    const response = await route.fetch();
    expect(response.ok()).toBe(true);
    expect((await response.json()).rows[0].metrics.median_eur_per_m2).toBe(
      "300.00",
    );
    captured = true;
    await hold;
    try {
      await route.fulfill({ response });
    } catch (error) {
      if (!aborted) throw error;
    } finally {
      delivered = true;
    }
  });
  async function applyMunicipality(name: string) {
    await page
      .getByRole("textbox", { name: "Selection municipality search" })
      .fill(name);
    await page
      .getByRole("combobox", { name: "Selection municipality", exact: true })
      .click();
    await page.getByRole("option", { name: new RegExp(name) }).click();
    await page.getByRole("button", { name: "Apply selection" }).click();
  }
  try {
    await applyMunicipality("Fictional municipality A");
    await expect.poll(() => captured).toBe(true);
    await expect(
      page.getByRole("button", { name: "Export CSV + artifact" }),
    ).toHaveCount(0);
    await applyMunicipality("Fictional municipality B");
    await expect(page.locator(".metric").first()).toHaveText("500 €/m²");
    await expect(page).toHaveURL(/municipality=00000002/);
    await expect.poll(() => aborted).toBe(true);
    resolveHold();
    await expect.poll(() => delivered).toBe(true);
    await expect(page.locator(".metric").first()).toHaveText("500 €/m²");
  } finally {
    resolveHold();
  }
});
