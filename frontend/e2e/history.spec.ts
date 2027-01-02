import { readFile } from "node:fs/promises";
import { expect, test } from "@playwright/test";
import { historyItem, investigationReport, savedId, savedInvestigation } from "./fixtures";

test("checks applicable knowledge on demand and keeps the saved report visible", async ({
  page,
}) => {
  let knowledgeReads = 0;
  await page.route(`**/api/investigations/${savedId}`, (route) =>
    route.fulfill({ json: savedInvestigation }),
  );
  await page.route(`**/api/investigations/${savedId}/knowledge-checks`, (route) =>
    route.fulfill({ body: "null", contentType: "application/json" }),
  );
  await page.route(`**/api/investigations/${savedId}/knowledge-documents`, (route) => {
    expect(route.request().method()).toBe("GET");
    knowledgeReads++;
    if (knowledgeReads === 1) {
      return route.fulfill({ status: 503, json: { detail: "Knowledge catalog is unavailable." } });
    }
    return route.fulfill({
      json: [{ id: "payment-guide", title: "Payment timeout guide", version: 3 }],
    });
  });

  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(`/investigations/${savedId}`);
  const disclosure = page.getByText("Applicable knowledge", { exact: true });
  await expect(disclosure).toBeVisible();
  expect(knowledgeReads).toBe(0);
  await disclosure.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("alert")).toHaveText("Knowledge catalog is unavailable.");
  await expect(page.getByRole("region", { name: "Investigation report" })).toBeVisible();
  await page.getByRole("button", { name: "Try again" }).click();
  const match = page.getByRole("listitem").filter({ hasText: "Payment timeout guide" });
  await expect(match).toContainText("Version 3");
  expect(knowledgeReads).toBe(2);
});

test("inspects and exports the saved checks and citations after reload", async ({
  page,
}, testInfo) => {
  let searches = 0;
  let generations = 0;
  let savedReads = 0;
  let generationSaved = false;
  let releaseGeneration!: () => void;
  const generationResponse = new Promise<void>((resolve) => {
    releaseGeneration = resolve;
  });
  const passageId = `chunk-${"a".repeat(64)}`;
  const passage = {
    id: passageId,
    document_id: "payment-guide",
    title: "Payment timeout guide",
    version: 3,
    section: "Retained logs",
    content: "<img src=x>\nInspect the timeout logs.",
    location: { kind: "markdown", start_line: 3, end_line: 4 },
  };
  const configuration = {
    ...passage,
    id: `chunk-${"b".repeat(64)}`,
    section: "Timeout configuration",
    content: "Review retained timeout settings.",
    location: { kind: "markdown", start_line: 8, end_line: 8 },
  };
  const escalation = {
    ...passage,
    id: `chunk-${"c".repeat(64)}`,
    section: "Escalation policy",
    content: "Check the escalation schedule.",
    location: { kind: "markdown", start_line: 12, end_line: 12 },
  };
  const recommendations = {
    checks: [
      {
        action: "Inspect retained timeout logs.",
        reason: "The report records a timeout.",
        evidence_ids: ["log-timeout"],
        knowledge_ids: [passageId],
      },
    ],
    limitations: ["The report lacks configuration records."],
  };
  const snapshot = {
    schema_version: 1,
    generated_at: "2026-12-19T10:00:00Z",
    configured_model: "fixture-model",
    recommendations,
    passages: [passage],
    input_passages: [passage, escalation].map(
      ({ id, document_id, title, version, section, location }) => ({
        id,
        document_id,
        title,
        version,
        section,
        location,
      }),
    ),
    generation_usage: {
      provider: "openai",
      requested_model: "fixture-model",
      response_model: "fixture-response-model",
      service_tier: null,
      started_at: "2026-12-19T09:59:58.500Z",
      duration_ms: 1500,
      tokens: {
        input_tokens: 800,
        cached_input_tokens: 100,
        output_tokens: 200,
        total_tokens: 1000,
      },
      pricing: {
        catalog_version: "fixture-pricing",
        currency: "USD",
        input_per_million: "1",
        cached_input_per_million: "0.5",
        output_per_million: "4",
      },
      estimated_cost_usd: "0.00155",
    },
  };
  await page.route(`**/api/investigations/${savedId}`, (route) =>
    route.fulfill({ json: savedInvestigation }),
  );
  await page.route(`**/api/investigations/${savedId}/knowledge-documents`, (route) =>
    generations > 0
      ? route.fulfill({ status: 503, json: { detail: "Knowledge catalog is unavailable." } })
      : route.fulfill({
          json: [{ id: "payment-guide", title: "Payment timeout guide", version: 3 }],
        }),
  );
  await page.route(`**/api/investigations/${savedId}/knowledge-passages/search`, (route) => {
    searches += 1;
    expect(route.request().method()).toBe("POST");
    expect(route.request().headers()["x-requested-with"]).toBe("XMLHttpRequest");
    expect(route.request().postDataJSON()).toEqual({ query: "timeout" });
    return route.fulfill({ json: [passage, configuration, escalation] });
  });
  await page.route(`**/api/investigations/${savedId}/knowledge-checks`, async (route) => {
    if (route.request().method() === "GET") {
      savedReads += 1;
      return generationSaved
        ? route.fulfill({ json: snapshot })
        : route.fulfill({ body: "null", contentType: "application/json" });
    }
    generations += 1;
    expect(route.request().method()).toBe("POST");
    expect(route.request().postDataJSON()).toEqual({ passage_ids: [passageId, escalation.id] });
    await generationResponse;
    generationSaved = true;
    return route.fulfill({ json: recommendations });
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(`/investigations/${savedId}`);
  const disclosure = page.getByText("Applicable knowledge", { exact: true });
  await disclosure.click();
  const submit = page.getByRole("button", { name: "Search passages" });
  await expect(submit).toBeDisabled();
  await expect(page.getByRole("button", { name: "Export checks as JSON" })).toHaveCount(0);
  const query = page.getByRole("textbox", { name: "Search query" });
  await query.fill("  timeout  ");
  expect(searches).toBe(0);
  await submit.click();
  const generate = page.getByRole("button", { name: "Generate suggested checks" });
  const logs = page.getByRole("checkbox", { name: /Include Retained logs from/ });
  const config = page.getByRole("checkbox", { name: /Include Timeout configuration from/ });
  const policy = page.getByRole("checkbox", { name: /Include Escalation policy from/ });
  await expect(logs).toBeChecked();
  await expect(config).toBeChecked();
  await expect(page.getByText("3 of 3 passages selected")).toBeVisible();
  await config.press("Space");
  await expect(config).not.toBeChecked();
  await page.getByText("Timeout configuration", { exact: false }).filter({ visible: true }).click();
  await expect(page.getByText(configuration.content)).toBeVisible();
  await expect(config).not.toBeChecked();
  await logs.uncheck();
  await policy.uncheck();
  await expect(page.getByText("0 of 3 passages selected")).toBeVisible();
  await expect(generate).toBeDisabled();
  expect(generations).toBe(0);
  await logs.check();
  await policy.check();
  await expect(page.getByText("2 of 3 passages selected")).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await expect.poll(() => savedReads).toBeGreaterThan(0);
  const readsBeforeGeneration = savedReads;
  try {
    await generate.click();
    await expect.poll(() => generations).toBe(1);
    await expect(submit).toBeDisabled();
    await query.press("Enter");
    expect(searches).toBe(1);
    await disclosure.click();
    await expect(submit).toBeHidden();
    await disclosure.click();
    await expect(page.getByText("Generating suggested checks…")).toBeVisible();
    await expect(submit).toBeDisabled();
    await expect(generate).toBeDisabled();
    await expect(logs).toBeChecked();
    await expect(config).toBeDisabled();
    await expect(config).not.toBeChecked();
    await disclosure.click();
    await expect(submit).toBeHidden();
  } finally {
    releaseGeneration();
  }
  await expect.poll(() => savedReads).toBeGreaterThan(readsBeforeGeneration);
  await disclosure.click();
  await expect(submit).toBeEnabled();
  await expect(
    page.getByRole("button", { name: "Regenerate suggested checks", exact: true }),
  ).toBeEnabled();
  await expect(config).toBeEnabled();
  await expect(config).not.toBeChecked();
  const saved = page.getByRole("region", { name: "Saved suggested checks" });
  await expect(saved.getByText("Inspect retained timeout logs.", { exact: true })).toBeVisible();
  await expect(saved.getByText("The report lacks configuration records.")).toBeVisible();
  await page.reload();
  await page.getByText("Applicable knowledge", { exact: true }).click();
  await expect(page.getByRole("alert")).toHaveText("Knowledge catalog is unavailable.");
  await expect(saved.getByText("fixture-response-model")).toBeVisible();
  await expect(saved.getByText("1,000 tokens")).toBeVisible();
  await expect(saved.getByText("$0.00155 estimated")).toBeVisible();
  await expect(saved.getByText("1.5 s")).toBeVisible();
  await saved.getByText("Generation context (2 passages)").click();
  await expect(saved.getByText(/Lines 3–4 · Cited/)).toBeVisible();
  await expect(saved.getByText(/Escalation policy/)).toBeVisible();
  await expect(saved.getByText(/Timeout configuration/)).toHaveCount(0);
  await expect(saved.getByText(escalation.content)).toHaveCount(0);
  await saved.getByText(/Payment timeout guide · Version 3 · Lines 3–4/).click();
  await expect(saved.getByText(/<img src=x>/)).toBeVisible();
  const readsBeforeReview = savedReads;
  const evidenceReference = saved.getByRole("button", { name: "log-timeout", exact: true });
  const details = page.getByRole("complementary", { name: "Evidence details" });
  await evidenceReference.press("Enter");
  await expect(details).toBeFocused();
  await expect(details.getByText("local-jsonl:line:42", { exact: true })).toBeVisible();
  await expect(evidenceReference).toHaveAttribute("aria-pressed", "true");
  await details.getByRole("button", { name: "Close" }).click();
  await expect(evidenceReference).toBeFocused();
  await expect(evidenceReference).toHaveAttribute("aria-pressed", "false");
  const downloadEvent = page.waitForEvent("download");
  await saved.getByRole("button", { name: "Export checks as JSON" }).click();
  const download = await downloadEvent;
  expect(download.suggestedFilename()).toBe(`investigation-${savedId}-knowledge-checks.json`);
  const exportPath = testInfo.outputPath("saved-knowledge-checks.json");
  await download.saveAs(exportPath);
  expect(JSON.parse(await readFile(exportPath, "utf8"))).toEqual({
    ...snapshot,
    investigation_id: savedId,
  });
  expect(savedReads).toBe(readsBeforeReview);
  expect(generations).toBe(1);
  expect(searches).toBe(1);
});

test("confirms regeneration before replacing the saved checks", async ({ page }) => {
  const passage = {
    id: `chunk-${"a".repeat(64)}`,
    document_id: "payment-guide",
    title: "Payment timeout guide",
    version: 3,
    section: "Retained logs",
    content: "Inspect the retained timeout logs.",
    location: { kind: "markdown", start_line: 3, end_line: 4 },
  };
  const previous = { checks: [], limitations: ["Previous saved result."] };
  const replacement = { checks: [], limitations: ["New saved result."] };
  const recovered = { checks: [], limitations: ["Saved before the connection closed."] };
  const newer = { checks: [], limitations: ["Saved in another tab."] };
  let recommendations = previous;
  let requests = 0;
  let revision = 1;
  let releaseRead!: () => void;
  const savedRead = new Promise<void>((resolve) => {
    releaseRead = resolve;
  });
  await page.route(`**/api/investigations/${savedId}`, (route) =>
    route.fulfill({ json: savedInvestigation }),
  );
  await page.route(`**/api/investigations/${savedId}/knowledge-documents`, (route) =>
    route.fulfill({
      json: [{ id: passage.document_id, title: passage.title, version: passage.version }],
    }),
  );
  await page.route(`**/api/investigations/${savedId}/knowledge-passages/search`, (route) =>
    route.fulfill({ json: [passage] }),
  );
  await page.route(`**/api/investigations/${savedId}/knowledge-checks`, async (route) => {
    if (route.request().method() === "GET") {
      if (recommendations === recovered) await savedRead;
      return route.fulfill({
        headers: { ETag: `"${revision}"` },
        json: {
          schema_version: 1,
          generated_at: "2026-12-19T10:00:00Z",
          configured_model: "fixture-model",
          recommendations,
          passages: [],
        },
      });
    }
    expect(route.request().method()).toBe("POST");
    expect(route.request().postDataJSON()).toEqual({ passage_ids: [passage.id] });
    const etag = route.request().headers()["if-match"];
    expect(etag).toBeDefined();
    if (etag !== `"${revision}"`) {
      return route.fulfill({
        status: 412,
        json: { detail: "Saved suggested checks changed." },
      });
    }
    requests += 1;
    if (requests === 1) {
      return route.fulfill({ status: 502, json: { detail: "Model request failed." } });
    }
    revision += 1;
    if (requests === 3) {
      recommendations = recovered;
      return route.abort();
    }
    recommendations = replacement;
    return route.fulfill({ json: recommendations });
  });

  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(`/investigations/${savedId}`);
  await page.getByText("Applicable knowledge", { exact: true }).click();
  const saved = page.getByRole("region", { name: "Saved suggested checks" });
  await expect(saved.getByText(previous.limitations[0]!)).toBeVisible();
  await page.getByRole("textbox", { name: "Search query" }).fill("timeout");
  await page.getByRole("button", { name: "Search passages" }).click();

  const regenerate = page.getByRole("button", { name: "Regenerate suggested checks", exact: true });
  const dialog = page.getByRole("dialog", { name: "Generate new suggested checks?" });
  await regenerate.click();
  await expect(dialog.getByRole("button", { name: "Cancel" })).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await expect(regenerate).toBeFocused();
  await expect(page.getByRole("checkbox", { name: /Include Retained logs/ })).toBeChecked();
  await expect(saved.getByText(previous.limitations[0]!)).toBeVisible();
  expect(requests).toBe(0);

  await regenerate.click();
  await dialog.getByRole("button", { name: "Generate new checks" }).click();
  await expect(page.getByRole("alert")).toHaveText("Model request failed.");
  await expect(saved.getByText(previous.limitations[0]!)).toBeVisible();
  expect(requests).toBe(1);

  await regenerate.click();
  await dialog.getByRole("button", { name: "Generate new checks" }).click();
  await expect(saved.getByText(replacement.limitations[0]!)).toBeVisible();
  expect(requests).toBe(2);

  try {
    await regenerate.click();
    await dialog.getByRole("button", { name: "Generate new checks" }).click();
    await expect(page.getByRole("alert")).toContainText("before the result was confirmed");
    await page.getByRole("button", { name: "Check saved result", exact: true }).click();
    await expect(page.getByRole("button", { name: "Checking saved result…" })).toBeDisabled();
    await expect(saved.getByText(replacement.limitations[0]!)).toBeVisible();
    await expect(saved.getByRole("button", { name: "Export checks as JSON" })).toBeEnabled();
  } finally {
    releaseRead();
  }
  await expect(saved.getByText(recovered.limitations[0]!)).toBeVisible();
  expect(requests).toBe(3);

  await regenerate.click();
  await expect(dialog).toBeVisible();
  recommendations = newer;
  revision += 1;
  await dialog.getByRole("button", { name: "Generate new checks" }).click();
  await expect(page.getByRole("alert")).toHaveText("Saved suggested checks changed.");
  await expect(saved.getByText(recovered.limitations[0]!)).toBeVisible();
  await page.getByRole("button", { name: "Check saved result", exact: true }).click();
  await expect(saved.getByText(newer.limitations[0]!)).toBeVisible();
  await expect(page.getByRole("checkbox", { name: /Include Retained logs/ })).toBeChecked();
  expect(requests).toBe(3);
});

for (const outcome of ["success", "failed", "expired"] as const) {
  test(`shows the ${outcome} outcome of a generation in another tab`, async ({ page }) => {
    const passage = {
      id: `chunk-${"a".repeat(64)}`,
      document_id: "payment-guide",
      title: "Payment timeout guide",
      version: 3,
      section: "Retained logs",
      content: "Inspect the retained timeout logs.",
      location: { kind: "markdown", start_line: 3, end_line: 4 },
    };
    let remoteGeneration = true;
    await page.route(`**/api/investigations/${savedId}`, (route) =>
      route.fulfill({ json: savedInvestigation }),
    );
    await page.route(`**/api/investigations/${savedId}/knowledge-documents`, (route) =>
      route.fulfill({
        json: [{ id: passage.document_id, title: passage.title, version: passage.version }],
      }),
    );
    await page.route(`**/api/investigations/${savedId}/knowledge-passages/search`, (route) =>
      route.fulfill({ json: [passage] }),
    );
    await page.route(`**/api/investigations/${savedId}/knowledge-checks`, (route) => {
      expect(route.request().method()).toBe("GET");
      const newResult = !remoteGeneration && outcome === "success";
      return route.fulfill({
        headers: {
          ETag: newResult ? '"2"' : '"1"',
          "X-Knowledge-Generation-In-Progress": String(remoteGeneration),
          "X-Knowledge-Generation-Status": remoteGeneration
            ? "running"
            : newResult
              ? "idle"
              : outcome,
        },
        json: {
          schema_version: 1,
          generated_at: "2026-12-19T10:00:00Z",
          configured_model: "fixture-model",
          recommendations: {
            checks: [],
            limitations: [newResult ? "Result from the other tab." : "Previous result."],
          },
          passages: [],
        },
      });
    });

    await page.goto(`/investigations/${savedId}`);
    await page.getByText("Applicable knowledge", { exact: true }).click();
    const pending = page.getByText("Suggested checks are being generated for this investigation.");
    await expect(pending).toBeVisible();
    await expect(page.getByText("Previous result.")).toBeVisible();
    await page.getByRole("textbox", { name: "Search query" }).fill("timeout");
    await page.getByRole("button", { name: "Search passages" }).click();
    const regenerate = page.getByRole("button", { name: "Regenerate suggested checks" });
    await expect(regenerate).toBeDisabled();

    remoteGeneration = false;
    await expect(pending).toBeHidden();
    if (outcome === "success") {
      await expect(page.getByText("Result from the other tab.")).toBeVisible();
    } else {
      const notice =
        outcome === "failed" ? /The last generation failed/ : /The system stopped waiting/;
      await expect(page.getByRole("status").filter({ hasText: notice })).toBeVisible();
      await expect(page.getByText("Previous result.")).toBeVisible();
      await expect(page.getByRole("button", { name: "Export checks as JSON" })).toBeEnabled();
    }
    await expect(regenerate).toBeEnabled();
    await expect(page.getByRole("checkbox", { name: /Include Retained logs/ })).toBeChecked();
  });
}

test("opens a saved report after creation, reloads its URL and never repeats analysis", async ({
  page,
}) => {
  let posts = 0;
  await page.route("**/api/investigations", (route) => {
    expect(route.request().method()).toBe("POST");
    posts++;
    return route.fulfill({ json: investigationReport, headers: { "X-Investigation-ID": savedId } });
  });
  await page.route(`**/api/investigations/${savedId}`, (route) =>
    route.fulfill({ json: savedInvestigation }),
  );
  await page.goto("/");
  await page.getByRole("button", { name: "Investigate", exact: true }).click();
  await page.getByRole("link", { name: "Open saved investigation →" }).click();
  await expect(page).toHaveURL(new RegExp(`/investigations/${savedId}$`));
  await expect(
    page.getByRole("heading", { name: "Saved investigation", exact: true }),
  ).toBeVisible();
  await expect(page.getByRole("region", { name: "Saved metadata" })).toContainText("fixture-model");
  await expect(page.getByRole("region", { name: "Investigation report" })).toContainText(
    investigationReport.summary,
  );
  await expect(page.getByRole("region", { name: "Summary" })).toContainText(
    investigationReport.summary,
  );
  await expect(
    page.getByRole("button", { name: "Analysis & checks", exact: true }),
  ).toHaveAttribute("aria-pressed", "true");
  const back = await page.getByRole("link", { name: "← Back to investigations" }).boundingBox();
  const title = await page
    .getByRole("heading", { name: "Saved investigation", exact: true })
    .boundingBox();
  expect(back).not.toBeNull();
  expect(title).not.toBeNull();
  expect(title!.y - (back!.y + back!.height)).toBeGreaterThanOrEqual(16);
  await page.reload();
  await expect(
    page.getByRole("button", { name: "Analysis & checks", exact: true }),
  ).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByRole("region", { name: "Saved metadata" })).toContainText(savedId);
  await expect(page.getByRole("button", { name: /^Logs:/ })).toContainText("Not recorded");
  await page.getByRole("button", { name: "Copy report link" }).click();
  await expect(
    page.getByRole("status").filter({ hasText: /Link copied|Copy the address/ }),
  ).toBeVisible();
  expect(posts).toBe(1);
});

test("preserves recorded collection durations when reopening a saved report", async ({ page }) => {
  const report: typeof investigationReport = {
    ...investigationReport,
    source_collections: [
      {
        source: "log",
        status: "collected",
        evidence_count: 1,
        duration_ms: 42,
        issues: [],
      },
      {
        source: "metric",
        status: "partial",
        evidence_count: 1,
        duration_ms: 1300,
        issues: ["Some queries failed."],
      },
      {
        source: "actuator",
        status: "collected",
        evidence_count: 1,
        duration_ms: 7,
        issues: ["Actuator is a current snapshot."],
      },
    ],
  };
  let reads = 0;
  await page.route("**/api/**", (route) => {
    expect(route.request().method()).toBe("GET");
    expect(new URL(route.request().url()).pathname).toBe(`/api/investigations/${savedId}`);
    reads++;
    return route.fulfill({ json: { ...savedInvestigation, report } });
  });
  await page.goto(`/investigations/${savedId}`);
  await expect(page.getByRole("button", { name: /^Logs:/ })).toContainText("Collected · 42 ms");
  await expect(page.getByRole("button", { name: /^Metrics:/ })).toContainText("Partial · 1,300 ms");
  await page.reload();
  await expect(page.getByRole("button", { name: /^Logs:/ })).toContainText("Collected · 42 ms");
  expect(reads).toBe(2);
});

for (const width of [1400, 390]) {
  test(`keeps summary, findings and checks visible in current and saved reports at ${width}px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 1000 });
    const report = { ...investigationReport, hypotheses: [] };
    let analyses = 0;
    await page.route("**/api/investigations", (route) => {
      analyses++;
      return route.fulfill({ json: report, headers: { "X-Investigation-ID": savedId } });
    });
    await page.route(`**/api/investigations/${savedId}`, (route) =>
      route.fulfill({ json: { ...savedInvestigation, report } }),
    );
    await page.goto("/");
    await page.getByRole("button", { name: "Investigate", exact: true }).click();
    const view = page.getByRole("region", { name: "Investigation report" });
    for (const saved of [false, true]) {
      if (saved) {
        await page.getByRole("link", { name: "Open saved investigation →" }).click();
        await expect(page).toHaveURL(new RegExp(`/investigations/${savedId}$`));
        await expect(page.getByRole("region", { name: "Saved metadata" })).toContainText(savedId);
      }
      await expect(view.getByRole("region", { name: "Summary" })).toContainText(report.summary);
      await expect(
        view.getByRole("button", { name: "Analysis & checks", exact: true }),
      ).toHaveAttribute("aria-pressed", "true");
      await expect(view.getByRole("heading", { name: "Findings", exact: true })).toBeVisible();
      await expect(view.getByText("Inspect payment latency.", { exact: true })).toBeVisible();
      await expect(view.getByRole("heading", { name: "Hypotheses", exact: true })).toHaveCount(0);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
        true,
      );
      await view.getByRole("button", { name: "log-timeout", exact: true }).click();
      await expect(view.getByRole("complementary", { name: "Evidence details" })).toContainText(
        "local-jsonl:line:42",
      );
    }
    expect(analyses).toBe(1);
  });
}

test("keeps filters and pages in URLs, restores them on return and validates date ranges", async ({
  page,
}) => {
  const queries: string[] = [];
  await page.route(/\/api\/investigations(?:\?.*)?$/, (route) => {
    const url = new URL(route.request().url());
    queries.push(url.search);
    const older = url.searchParams.has("cursor");
    return route.fulfill({
      json: {
        items: [{ ...historyItem, summary: older ? "Older report" : "Newest report" }],
        next_cursor: older ? null : "opaque-cursor",
      },
    });
  });
  await page.route(`**/api/investigations/${savedId}`, (route) =>
    route.fulfill({ json: savedInvestigation }),
  );
  await page.goto("/investigations?service=order-service&environment=local");
  await expect(page.getByText("Newest report", { exact: true })).toBeVisible();
  await page.getByRole("link", { name: "Older investigations →" }).click();
  await expect(page.getByText("Older report", { exact: true })).toBeVisible();
  await expect(page).toHaveURL(/cursor=opaque-cursor/);
  await page.getByRole("link", { name: `Open investigation ${savedId}` }).click();
  await expect(page.getByRole("region", { name: "Investigation report" })).toBeVisible();
  await page.getByRole("link", { name: "← Back to investigations" }).click();
  await expect(page.getByText("Older report", { exact: true })).toBeVisible();
  await page.getByRole("link", { name: "Newest results" }).click();
  await expect(page.getByText("Newest report", { exact: true })).toBeVisible();
  await page.getByLabel("Created from", { exact: true }).fill("2026-10-20T12:00");
  await page.getByLabel("Created until (excluded)", { exact: true }).fill("2026-10-20T11:00");
  const before = queries.length;
  await page.getByRole("button", { name: "Apply filters" }).click();
  await expect(page.getByRole("alert")).toContainText("must be after");
  expect(queries).toHaveLength(before);
  await page.getByLabel("Created until (excluded)", { exact: true }).fill("2026-10-21T12:00");
  await page.getByRole("button", { name: "Apply filters" }).click();
  await expect(page).toHaveURL(/created_from=2026-10-20T12%3A00%3A00.000Z/);
  await expect.poll(() => queries.at(-1)).toContain("created_from=");
  await expect(page.getByText("Newest report", { exact: true })).toBeVisible();
  expect(queries.at(-1)).not.toContain("cursor");
  await page.goBack();
  await expect(page).not.toHaveURL(/created_from=/);
  await expect(page.getByLabel("Created from", { exact: true })).toHaveValue("");
  await page.getByRole("link", { name: "Reset filters" }).click();
  await expect(page.getByText("Newest report", { exact: true })).toBeVisible();
  await expect(page.getByRole("combobox", { name: "Service", exact: true })).toHaveText(
    "All services",
  );
  await page.getByRole("combobox", { name: "Service", exact: true }).click();
  await page.getByRole("option", { name: "order-service", exact: true }).click();
  await page.getByRole("link", { name: "Reset filters" }).click();
  await expect(page.getByRole("combobox", { name: "Service", exact: true })).toHaveText(
    "All services",
  );
});

test("offers retry for unavailable storage and a useful empty history", async ({ page }) => {
  let calls = 0;
  await page.route("**/api/investigations", (route) => {
    calls++;
    return calls === 1
      ? route.fulfill({ status: 503, json: { detail: "private DB error" } })
      : route.fulfill({ json: { items: [], next_cursor: null } });
  });
  await page.goto("/investigations");
  await expect(page.getByRole("alert")).toContainText("PostgreSQL");
  await expect(page.getByRole("alert")).not.toContainText("private");
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByRole("heading", { name: "No saved investigations" })).toBeVisible();
  await page.getByRole("link", { name: "New investigation", exact: true }).last().click();
  await expect(page.getByRole("button", { name: "Investigate", exact: true })).toBeVisible();
});

test("handles a missing saved report, invalid UUID and unknown page without a crash", async ({
  page,
}) => {
  await page.route(`**/api/investigations/${savedId}`, (route) =>
    route.fulfill({ status: 404, json: { detail: "Not found" } }),
  );
  await page.goto(`/investigations/${savedId}`);
  await expect(page.getByRole("alert")).toHaveText("This saved investigation was not found.");
  await page.goto("/investigations/not-a-uuid");
  await expect(page.getByRole("alert")).toHaveText("This saved investigation link is invalid.");
  await page.goto("/unknown-page");
  await expect(page.getByRole("heading", { name: "Page not found" })).toBeVisible();
});

test("renders small-screen history without body overflow and escapes report text", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.route("**/api/investigations", (route) =>
    route.fulfill({
      json: {
        items: [{ ...historyItem, summary: '<script>alert("unsafe")</script>' }],
        next_cursor: null,
      },
    }),
  );
  await page.goto("/investigations");
  await expect(page.getByRole("table")).toContainText('<script>alert("unsafe")</script>');
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(
    true,
  );
  await expect(
    page
      .getByRole("navigation", { name: "Main navigation" })
      .getByRole("link", { name: "≡ Investigations" }),
  ).toHaveAttribute("aria-current", "page");
});

test("history selectors float above the form, keep one menu open and apply selected filters", async ({
  page,
}) => {
  const queries: string[] = [];
  await page.route(/\/api\/investigations(?:\?.*)?$/, (route) => {
    queries.push(new URL(route.request().url()).search);
    return route.fulfill({
      json: {
        items: [
          historyItem,
          {
            ...historyItem,
            id: "de6351fb-ce43-435f-bb61-b489c234a132",
            service: "payment-service",
            environment: "staging",
          },
        ],
        next_cursor: null,
      },
    });
  });
  await page.goto("/investigations");
  await expect(page.getByRole("table")).toBeVisible();
  const service = page.getByRole("combobox", { name: "Service", exact: true });
  const environment = page.getByRole("combobox", { name: "Environment", exact: true });
  const dates = page.getByLabel("Created from", { exact: true });
  const before = await dates.boundingBox();
  await service.press("Enter");
  await expect(page.getByRole("listbox")).toHaveCount(1);
  await expect(
    page.getByRole("combobox", { name: "Environment", exact: true, includeHidden: true }),
  ).toBeDisabled();
  await expect(page.getByRole("option", { name: "All services", exact: true })).toBeVisible();
  await expect(page.getByRole("option", { name: "payment-service", exact: true })).toBeVisible();
  expect(await dates.boundingBox()).toEqual(before);
  await page.keyboard.press("Escape");
  await expect(service).toBeFocused();
  await expect(service).toHaveText("All services");
  await service.click();
  await page.getByRole("option", { name: "payment-service", exact: true }).click();
  await environment.click();
  await page.getByRole("option", { name: "staging", exact: true }).click();
  await page.getByRole("button", { name: "Apply filters" }).click();
  await expect.poll(() => queries.at(-1)).toContain("service=payment-service&environment=staging");
  await expect(service).toHaveText("payment-service");
  await page.reload();
  await expect(service).toHaveText("payment-service");
  await expect(environment).toHaveText("staging");
  const style = await dates.evaluate((input) => {
    const css = getComputedStyle(input);
    return {
      height: css.height,
      fontSize: css.fontSize,
      fontWeight: css.fontWeight,
      padding: css.padding,
      borderRadius: css.borderRadius,
      background: css.backgroundColor,
    };
  });
  expect(style.fontWeight).toBe("400");
  expect(await service.evaluate((element) => getComputedStyle(element).fontWeight)).toBe("400");
  await page.goto("/");
  const mainStyle = await page.getByLabel("From", { exact: true }).evaluate((input) => {
    const css = getComputedStyle(input);
    return {
      height: css.height,
      fontSize: css.fontSize,
      fontWeight: css.fontWeight,
      padding: css.padding,
      borderRadius: css.borderRadius,
      background: css.backgroundColor,
    };
  });
  expect(style).toEqual(mainStyle);
});
