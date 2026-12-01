import { test, expect } from "@playwright/test";

const mapScript = /\/assets\/MapCanvas-[^/]+\.js$/;
const chartScript = /\/assets\/DistributionChart-[^/]+\.js$/;

test("packaged feature code loads only when required by workspace", async ({
  page,
}) => {
  const scripts: string[] = [];
  page.on("request", (r) => {
    if (r.resourceType() === "script") scripts.push(r.url());
  });
  await page.goto("/agent");
  await expect(
    page.getByRole("heading", { name: "Agent & reproducibility" }),
  ).toBeVisible();
  expect(scripts.some((s) => mapScript.test(s) || chartScript.test(s))).toBe(
    false,
  );
  await page.getByRole("link", { name: "Data", exact: true }).click();
  await expect(
    page.getByRole("button", { name: /^Inspect / }).first(),
  ).toBeVisible({ timeout: 30000 });
  expect(scripts.some((s) => mapScript.test(s) || chartScript.test(s))).toBe(
    false,
  );
  await page.getByRole("link", { name: "Overview", exact: true }).click();
  await expect(page.locator(".chart svg").first()).toBeVisible({
    timeout: 30000,
  });
  expect(scripts.some((s) => chartScript.test(s))).toBe(true);
  expect(scripts.some((s) => mapScript.test(s))).toBe(false);
  await page.getByRole("link", { name: "Explore", exact: true }).click();
  await expect(
    page.getByRole("button", { name: "Apply visible map area" }),
  ).toBeEnabled({ timeout: 30000 });
  expect(scripts.some((s) => mapScript.test(s))).toBe(true);
});

test("map chunk unavailable leaves the actual zone table and detail usable", async ({
  page,
}) => {
  await page.route(mapScript, (route) => route.abort());
  await page.goto("/explore");
  await expect(
    page.getByText(
      "Map unavailable. Use the accessible table, or reload the page to retry.",
    ),
  ).toBeVisible({ timeout: 30000 });
  await page
    .getByRole("button", { name: /^Inspect / })
    .first()
    .click({ timeout: 30000 });
  await expect(
    page.getByRole("button", { name: "Close detail" }),
  ).toBeVisible();
  await expect(
    page.getByText(/Geometry: (original|simplified|unavailable)/),
  ).toBeVisible();
});

test("chart chunk unavailable leaves exact bin counts usable", async ({
  page,
}) => {
  await page.route(chartScript, (route) => route.abort());
  await page.goto("/");
  await expect(
    page.getByText(
      "Distribution chart unavailable. Use the accessible table, or reload the page to retry.",
    ),
  ).toBeVisible({ timeout: 30000 });
  await page.getByText("Exact bin counts (table)").click();
  await expect(page.getByRole("columnheader", { name: "Range" })).toBeVisible();
  await expect(page.locator(".metrics")).toBeVisible();
});
