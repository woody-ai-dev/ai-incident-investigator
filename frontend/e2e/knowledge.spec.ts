import { expect, test } from "@playwright/test";

test("uploads the next draft version in the current folder", async ({ page }) => {
  const folder = { id: "00000000-0000-4000-8000-000000000001", name: "Operations" };
  const entry = {
    id: "deployment-notes",
    title: "Deployment notes",
    format: "md",
    version: 2,
    service: "order-service",
    environment: "local",
    status: "approved",
    folder_id: folder.id,
    can_upload_version: true,
  };
  let submitted = 0;
  await page.route("**/api/knowledge/library", (route) =>
    route.fulfill({
      json: {
        folders: [folder],
        documents: [
          entry,
          { ...entry, id: "imported", title: "Imported runbook", can_upload_version: false },
        ],
      },
    }),
  );
  await page.route("**/api/knowledge/documents/deployment-notes/versions", async (route) => {
    submitted += 1;
    expect(route.request().method()).toBe("POST");
    expect(route.request().headers()["x-requested-with"]).toBe("XMLHttpRequest");
    expect(route.request().postData()).toContain(
      '{"expected_version":2,"expected_status":"approved"}',
    );
    expect(route.request().postData()).toContain("Review deployment after the update.");
    await route.fulfill({
      status: 201,
      json: { id: entry.id, format: "md", version: 3, status: "draft" },
    });
  });

  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/knowledge");
  const view = page.getByRole("button", { name: folder.name, exact: true });
  await view.click();
  const trigger = page.getByRole("button", { name: "Upload new version of Deployment notes" });
  await expect(
    page.getByRole("button", { name: "Upload new version of Imported runbook" }),
  ).toHaveCount(0);
  await trigger.click();
  const dialog = page.getByRole("dialog", { name: "Upload new version" });
  await expect(dialog.getByText(/Version 3 will become the current draft/)).toBeVisible();
  await expect(dialog.getByText(/will leave the approved catalog/)).toBeVisible();
  await expect(dialog.getByLabel("Document ID")).toHaveCount(0);
  const upload = dialog.getByRole("button", { name: "Upload new version" });
  await expect(upload).toBeDisabled();
  const chooser = page.waitForEvent("filechooser");
  await dialog.getByRole("button", { name: "Choose file" }).click();
  await (
    await chooser
  ).setFiles({
    name: "updated.md",
    mimeType: "text/markdown",
    buffer: Buffer.from("# Deployment notes\n\nReview deployment after the update.\n"),
  });
  await upload.click();
  await expect(dialog).toBeHidden();
  await expect(view).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByText(/Version 3 · order-service/)).toBeVisible();
  await expect(page.getByText("Draft", { exact: true })).toBeVisible();
  await expect(trigger).toBeFocused();
  expect(submitted).toBe(1);
});

test("checks the approved index on demand without leaving the selected folder", async ({
  page,
}) => {
  const folder = { id: "00000000-0000-4000-8000-000000000001", name: "Operations" };
  await page.route("**/api/knowledge/library", (route) =>
    route.fulfill({ json: { folders: [folder], documents: [] } }),
  );
  let checks = 0;
  const serviceError = "Could not check the index. Check the Qdrant service and credentials.";
  await page.route("**/api/knowledge/index-status", async (route) => {
    expect(route.request().method()).toBe("GET");
    checks += 1;
    if (checks === 1) {
      await route.fulfill({ status: 503, json: { detail: serviceError } });
      return;
    }
    await route.fulfill({
      json: {
        schema_version: 1,
        mode: "approved",
        status: checks === 2 ? "missing" : "ready",
        collection: "knowledge_approved_example",
        chunk_count: 7,
        indexed_point_count: checks === 2 ? null : 7,
        documents: [
          {
            id: "deployment",
            version: 1,
            review_status: "approved",
            source_sha256: "a".repeat(64),
          },
        ],
      },
    });
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/knowledge");
  const folderView = page.getByRole("button", { name: folder.name, exact: true });
  await folderView.click();
  const trigger = page.getByRole("button", { name: "Index status", exact: true });
  await expect(trigger).toBeVisible();
  expect(checks).toBe(0);

  await trigger.click();
  const dialog = page.getByRole("dialog", { name: "Index status" });
  const retry = dialog.getByRole("button", { name: "Check again" });
  await expect(dialog.getByRole("alert")).toHaveText(serviceError);
  await retry.click();
  await expect(dialog.getByText("Missing", { exact: true })).toBeVisible();
  await expect(dialog.getByText("Indexed points")).toHaveCount(0);
  await retry.click();
  await expect(dialog.getByText("Ready", { exact: true })).toBeVisible();
  await expect(dialog.getByText("Indexed points")).toBeVisible();
  expect(checks).toBe(3);

  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await expect(trigger).toBeFocused();
  await expect(folderView).toHaveAttribute("aria-pressed", "true");
});

test("creates a folder, files a document, and restores the folder after reload", async ({
  page,
}) => {
  const folder = {
    id: "00000000-0000-4000-8000-000000000001",
    name: `Operations ${"x".repeat(89)}`,
  };
  const entry = {
    id: "deployment-notes",
    title: "Deployment notes",
    format: "md",
    version: 2,
    service: "order-service",
    environment: "local",
    status: "draft",
    folder_id: null as string | null,
  };
  const folders: (typeof folder)[] = [];

  await page.route("**/api/knowledge/library", (route) =>
    route.fulfill({ json: { folders, documents: [entry] } }),
  );
  await page.route("**/api/knowledge/folders", async (route) => {
    expect(route.request().method()).toBe("POST");
    expect(route.request().postDataJSON()).toEqual({ name: folder.name });
    folders.push(folder);
    await route.fulfill({ status: 201, json: folder });
  });
  await page.route("**/api/knowledge/documents/deployment-notes/folder", async (route) => {
    expect(route.request().method()).toBe("PUT");
    expect(route.request().postDataJSON()).toEqual({ folder_id: folder.id });
    entry.folder_id = folder.id;
    await route.fulfill({ json: entry });
  });

  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  await page.getByRole("link", { name: /Knowledge library/ }).click();
  await expect(page.getByRole("heading", { name: "Knowledge library" })).toBeVisible();
  await expect(page.getByRole("heading", { name: entry.title })).toBeVisible();
  await page.getByLabel("Folder name").fill(folder.name);
  await page.getByRole("button", { name: "Create folder" }).click();
  await expect(page.getByText("This folder is empty.")).toBeVisible();

  const views = page.getByRole("list", { name: "Document views" });
  const savedFolders = page.getByRole("list", { name: "Saved folders" });
  const folderView = savedFolders.getByRole("button", { name: folder.name, exact: true });
  const unfiledView = views.getByRole("button", { name: "Unfiled", exact: true });
  const destination = page.getByRole("combobox", { name: `Folder for ${entry.title}` });
  await expect(folderView).toHaveAttribute("aria-pressed", "true");
  await unfiledView.click();
  await destination.focus();
  await destination.press("Enter");
  await page.getByRole("option", { name: folder.name }).click();
  await expect(page.getByText("No unfiled documents.")).toBeVisible();
  await folderView.click();
  await expect(page.getByRole("heading", { name: entry.title })).toBeVisible();
  await expect(page.getByText("Draft", { exact: true })).toBeVisible();

  await page.reload();
  await folderView.click();
  await expect(destination).toHaveText(folder.name);
  const pageWidth = await page.evaluate(() => ({
    content: document.documentElement.scrollWidth,
    viewport: window.innerWidth,
  }));
  expect(pageWidth.content).toBeLessThanOrEqual(pageWidth.viewport);
});

test("refresh updates documents in the selected folder and keeps them visible on failure", async ({
  page,
}) => {
  const folder = { id: "00000000-0000-4000-8000-000000000001", name: "Service" };
  const entry = {
    id: "deployment-notes",
    title: "Deployment notes",
    format: "md",
    version: 1,
    service: "order-service",
    environment: "local",
    status: "draft",
    folder_id: folder.id,
  };
  let releaseRefresh!: () => void;
  const allowRefresh = new Promise<void>((resolve) => {
    releaseRefresh = resolve;
  });
  let reads = 0;
  await page.route("**/api/knowledge/library", async (route) => {
    reads += 1;
    if (reads === 2) await allowRefresh;
    if (reads === 3) {
      await route.fulfill({ status: 503, json: { detail: "Library is temporarily unavailable." } });
      return;
    }
    await route.fulfill({ json: { folders: [folder], documents: [{ ...entry, version: reads }] } });
  });

  await page.goto("/knowledge");
  const selectedFolder = page.getByRole("button", { name: folder.name, exact: true });
  const refresh = page.getByRole("button", { name: "Refresh" });
  await selectedFolder.click();
  await expect(page.getByText(/Version 1/)).toBeVisible();
  await refresh.click();
  await expect(page.getByText("Refreshing documents…")).toBeVisible();
  await expect(selectedFolder).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByText(/Version 1/)).toBeVisible();
  releaseRefresh();
  await expect(page.getByText(/Version 2/)).toBeVisible();
  await expect(selectedFolder).toHaveAttribute("aria-pressed", "true");

  await refresh.click();
  await expect(page.getByRole("alert")).toHaveText("Library is temporarily unavailable.");
  await expect(selectedFolder).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByText(/Version 2/)).toBeVisible();
});

test("scrolls long folder lists independently and shows an inset keyboard focus ring", async ({
  page,
}) => {
  const folders = Array.from({ length: 30 }, (_, index) => {
    const number = String(30 - index).padStart(2, "0");
    return { id: `00000000-0000-4000-8000-0000000000${number}`, name: `Folder ${number}` };
  });
  await page.route("**/api/knowledge/library", (route) =>
    route.fulfill({ json: { folders, documents: [] } }),
  );
  await page.goto("/knowledge");

  const list = page.getByRole("list", { name: "Saved folders" });
  const allDocuments = page.getByRole("button", { name: "All documents" });
  const createFolder = page.getByRole("button", { name: "Create folder" });
  await expect(list.getByRole("button").first()).toHaveAccessibleName("Folder 01");
  await expect
    .poll(() => list.evaluate((element) => element.scrollHeight - element.clientHeight))
    .toBeGreaterThan(0);
  const pinnedPositions = [await allDocuments.boundingBox(), await createFolder.boundingBox()];

  const last = list.getByRole("button", { name: "Folder 30", exact: true });
  await last.focus();
  await last.press("Enter");

  await expect(last).toBeFocused();
  await expect(last).toHaveAttribute("aria-pressed", "true");
  await expect(last).toHaveCSS("outline-width", "2px");
  await expect(last).toHaveCSS("outline-offset", "-3px");
  await expect.poll(() => list.evaluate((element) => element.scrollTop)).toBeGreaterThan(0);
  expect([await allDocuments.boundingBox(), await createFolder.boundingBox()]).toEqual(
    pinnedPositions,
  );
  await expect(page.getByRole("heading", { name: "Folder 30", exact: true })).toBeVisible();
});

test("confirms folder deletion and moves its documents to Unfiled", async ({ page }) => {
  const folder = { id: "00000000-0000-4000-8000-000000000001", name: "Operations" };
  const entry = {
    id: "deployment-notes",
    title: "Deployment notes",
    format: "md",
    version: 2,
    service: "order-service",
    environment: "local",
    status: "approved",
    folder_id: folder.id as string | null,
  };
  let requests = 0;
  await page.route("**/api/knowledge/library", (route) =>
    route.fulfill({ json: { folders: entry.folder_id ? [folder] : [], documents: [entry] } }),
  );
  await page.route(`**/api/knowledge/folders/${folder.id}`, async (route) => {
    expect(route.request().method()).toBe("DELETE");
    requests += 1;
    if (requests === 1) {
      await route.fulfill({
        status: 503,
        json: { detail: "Could not delete the knowledge folder." },
      });
      return;
    }
    entry.folder_id = null;
    await route.fulfill({ status: 204 });
  });

  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/knowledge");
  const folderView = page.getByRole("button", { name: folder.name, exact: true });
  await folderView.click();
  const trigger = page.getByRole("button", { name: "Delete folder" });
  await trigger.click();
  const dialog = page.getByRole("dialog", { name: "Delete folder?" });
  await expect(dialog.getByRole("button", { name: "Cancel" })).toBeFocused();
  await expect(dialog).toContainText("Its documents will move to Unfiled.");
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await expect(trigger).toBeFocused();
  expect(requests).toBe(0);

  await trigger.click();
  const confirm = dialog.getByRole("button", { name: "Delete folder" });
  await confirm.click();
  await expect(dialog.getByRole("alert")).toHaveText("Could not delete the knowledge folder.");
  await confirm.click();
  await expect(dialog).toBeHidden();
  expect(requests).toBe(2);
  await expect(folderView).toHaveCount(0);
  const unfiled = page.getByRole("button", { name: "Unfiled" });
  await expect(unfiled).toBeFocused();
  await expect(unfiled).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByRole("heading", { name: entry.title })).toBeVisible();
  await expect(page.getByText("Approved", { exact: true })).toBeVisible();
  await expect(page.getByText(/Version 2/)).toBeVisible();
  await page.getByRole("button", { name: "Refresh" }).click();
  await expect(unfiled).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByRole("heading", { name: entry.title })).toBeVisible();
});

for (const placementWorks of [true, false]) {
  test(`uploads a draft and handles ${placementWorks ? "successful" : "failed"} folder placement`, async ({
    page,
  }) => {
    const folder = { id: "00000000-0000-4000-8000-000000000001", name: "Operations" };
    const entry = {
      id: "incident-notes",
      title: "Incident notes",
      format: "md",
      version: 1,
      service: "order-service",
      environment: "local",
      status: "draft",
      folder_id: null,
    };
    await page.route("**/api/knowledge/library", (route) =>
      route.fulfill({ json: { folders: [folder], documents: [] } }),
    );
    await page.route("**/api/knowledge/drafts", async (route) => {
      const request = route.request();
      expect(request.method()).toBe("POST");
      expect(request.headers()["x-requested-with"]).toBe("XMLHttpRequest");
      expect(request.headers()["content-type"]).toMatch(/^multipart\/form-data; boundary=/);
      expect(request.postData()).toContain("# Incident notes");
      await route.fulfill({ status: 201, json: entry });
    });
    await page.route(`**/api/knowledge/documents/${entry.id}/folder`, async (route) => {
      expect(route.request().method()).toBe("PUT");
      expect(route.request().postDataJSON()).toEqual({ folder_id: folder.id });
      if (placementWorks) {
        await route.fulfill({ json: { ...entry, folder_id: folder.id } });
      } else {
        await route.fulfill({ status: 404, json: { detail: "Folder not found." } });
      }
    });

    await page.goto("/knowledge");
    const folderView = page.getByRole("button", { name: folder.name, exact: true });
    await folderView.click();
    await page.getByRole("button", { name: "Upload draft" }).click();
    const dialog = page.getByRole("dialog", { name: "Upload draft" });
    await expect(dialog).toContainText("Destination: Operations.");
    const choosing = page.waitForEvent("filechooser");
    await dialog.getByRole("button", { name: "Choose file" }).click();
    await (
      await choosing
    ).setFiles({
      name: "Incident notes.md",
      mimeType: "text/markdown",
      buffer: Buffer.from("# Incident notes\n"),
    });
    await dialog.getByLabel("Title").fill(entry.title);
    await expect(dialog.getByLabel("Document ID")).toHaveValue(entry.id);
    await dialog.getByLabel("Owner").fill("ops");
    await dialog.getByRole("button", { name: "Upload draft" }).click();

    await expect(dialog).toBeHidden();
    await expect(page.getByRole("heading", { name: entry.title })).toBeVisible();
    await expect(page.getByText("Draft", { exact: true })).toBeVisible();
    if (placementWorks) {
      await expect(folderView).toHaveAttribute("aria-pressed", "true");
    } else {
      await expect(page.getByRole("button", { name: "Unfiled" })).toHaveAttribute(
        "aria-pressed",
        "true",
      );
      await expect(page.getByRole("alert")).toContainText(
        "Folder assignment could not be confirmed.",
      );
    }
  });
}

test("accepts a dropped file, suggests a free ID, and retains a manually edited ID", async ({
  page,
}) => {
  await page.route("**/api/knowledge/library", (route) =>
    route.fulfill({
      json: {
        folders: [],
        documents: [
          {
            id: "incident-notes",
            title: "Existing notes",
            format: "md",
            version: 1,
            service: "order-service",
            environment: "local",
            status: "draft",
            folder_id: null,
          },
        ],
      },
    }),
  );
  await page.goto("/knowledge");
  await page.getByRole("button", { name: "Upload draft" }).click();
  const dialog = page.getByRole("dialog", { name: "Upload draft" });
  const dropZone = dialog.getByRole("group", { name: "Source file" });
  const id = dialog.getByLabel("Document ID");
  const upload = dialog.getByRole("button", { name: "Upload draft" });
  await expect(upload).toBeDisabled();

  async function drop(filename: string) {
    const dataTransfer = await page.evaluateHandle((name) => {
      const transfer = new DataTransfer();
      transfer.items.add(new File(["# Incident notes"], name));
      return transfer;
    }, filename);
    await dropZone.dispatchEvent("drop", { dataTransfer });
    await dataTransfer.dispose();
  }

  await drop("Unsupported.txt");
  await expect(dropZone.getByRole("alert")).toHaveText("Choose a Markdown, HTML, or PDF file.");
  await expect(upload).toBeDisabled();
  await drop("Incident notes.MD");
  await expect(dropZone).toContainText("Incident notes.MD");
  await expect(id).toHaveValue("incident-notes-2");
  await expect(upload).toBeEnabled();

  await id.fill("custom-id");
  await drop("Replacement.md");
  await expect(dropZone).toContainText("Replacement.md");
  await expect(id).toHaveValue("custom-id");
});

test("keeps the upload form open when the system file picker is canceled", async ({ page }) => {
  await page.route("**/api/knowledge/library", (route) =>
    route.fulfill({ json: { folders: [], documents: [] } }),
  );
  await page.goto("/knowledge");
  await page.getByRole("button", { name: "Upload draft" }).click();
  const dialog = page.getByRole("dialog", { name: "Upload draft" });
  const title = dialog.getByLabel("Title");
  const fileInput = dialog.locator('input[type="file"]');
  await title.fill("Keep these details");
  await fileInput.dispatchEvent("cancel", { bubbles: true, cancelable: false });
  await expect(dialog).toBeVisible();
  await expect(title).toHaveValue("Keep these details");

  await fileInput.setInputFiles({
    name: "Draft notes.md",
    mimeType: "text/markdown",
    buffer: Buffer.from("# Draft notes\n"),
  });
  await fileInput.dispatchEvent("cancel", { bubbles: true, cancelable: false });
  await expect(dialog.getByRole("group", { name: "Source file" })).toContainText("Draft notes.md");
  await expect(dialog.getByLabel("Document ID")).toHaveValue("draft-notes");
  await expect(title).toHaveValue("Keep these details");

  const cancel = dialog.getByRole("button", { name: "Cancel" });
  await cancel.hover();
  await expect(cancel).toHaveCSS("background-color", "rgb(237, 243, 255)");
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
});

test("opens a document preview on demand and displays page references as text", async ({
  page,
}) => {
  const entry = {
    id: "deployment-notes",
    title: "Deployment notes",
    format: "md",
    version: 2,
    service: "order-service",
    environment: "local",
    status: "draft",
    folder_id: null,
  };
  await page.route("**/api/knowledge/library", (route) =>
    route.fulfill({ json: { folders: [], documents: [entry] } }),
  );
  const requests: number[] = [];
  const untrustedText = "<img src=x onerror=alert(1)>";
  await page.route(/\/api\/knowledge\/documents\/deployment-notes\/preview\?/, async (route) => {
    const previewPage = Number(new URL(route.request().url()).searchParams.get("page"));
    requests.push(previewPage);
    if (requests.length === 1) {
      await route.fulfill({
        status: 503,
        json: { detail: "The document source could not be prepared." },
      });
      return;
    }
    await route.fulfill({
      json: {
        id: entry.id,
        title: entry.title,
        format: entry.format,
        status: entry.status,
        version: entry.version,
        source_sha256: "a".repeat(64),
        reviewed_by: null,
        review: null,
        notes: [],
        page: previewPage,
        page_count: 2,
        chunk_count: 13,
        chunks: [
          {
            ordinal: previewPage === 1 ? 0 : 12,
            section: previewPage === 1 ? "Introduction" : "Next steps",
            content: previewPage === 1 ? untrustedText : "Inspect the deployment record.",
            location: {
              kind: "markdown",
              start_line: previewPage === 1 ? 1 : 50,
              end_line: previewPage === 1 ? 3 : 50,
            },
          },
        ],
      },
    });
  });

  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/knowledge");
  const trigger = page.getByRole("button", { name: "Preview Deployment notes" });
  await expect(trigger).toBeVisible();
  expect(requests).toEqual([]);
  await trigger.click();
  const dialog = page.getByRole("dialog", { name: entry.title });
  await expect(dialog.getByRole("alert")).toBeVisible();
  await dialog.getByRole("button", { name: "Try again" }).click();
  await expect(dialog.getByText("Lines 1–3")).toBeVisible();
  await expect(dialog.locator("pre")).toHaveText(untrustedText);
  await expect(dialog.locator("img")).toHaveCount(0);
  await expect(dialog.getByText("Page 1 of 2 · 13 chunks")).toBeVisible();
  const next = dialog.getByRole("button", { name: "Next" });
  await next.click();
  await expect(dialog.getByText("Line 50")).toBeVisible();
  await expect(dialog.getByText("Page 2 of 2 · 13 chunks")).toBeVisible();
  await expect(next).toBeDisabled();
  expect(requests).toEqual([1, 1, 2]);
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await expect(trigger).toBeFocused();
});

test("reloads a changed draft before approving it in the selected folder", async ({ page }) => {
  const folder = { id: "00000000-0000-4000-8000-000000000001", name: "Operations" };
  const entry = {
    id: "deployment-notes",
    title: "Deployment notes",
    format: "md",
    version: 2,
    service: "order-service",
    environment: "local",
    status: "draft",
    folder_id: folder.id,
  };
  const review = {
    fingerprint: "a".repeat(64),
    document_type: "deployment",
    owner: "ops",
    service: entry.service,
    environment: entry.environment,
    applicability: [],
    instruction_conditions: null,
  };
  let approved = false;
  const approvals: string[] = [];
  const visits: (string | null)[] = [];
  await page.route("**/api/knowledge/library", (route) =>
    route.fulfill({
      json: {
        folders: [folder],
        documents: [{ ...entry, status: approved ? "approved" : "draft" }],
      },
    }),
  );
  await page.route(/\/api\/knowledge\/documents\/deployment-notes\/preview\?/, async (route) => {
    const query = new URL(route.request().url()).searchParams;
    const page = Number(query.get("page"));
    visits.push(query.get("review_fingerprint"));
    await route.fulfill({
      json: {
        id: entry.id,
        title: entry.title,
        format: entry.format,
        version: entry.version,
        status: approved ? "approved" : "draft",
        source_sha256: "b".repeat(64),
        reviewed_by: approved ? "Alex" : null,
        review: approved ? null : review,
        page,
        page_count: 2,
        chunk_count: 13,
        notes: [],
        chunks: [
          {
            ordinal: page === 1 ? 0 : 12,
            section: "Deployment",
            content: approvals.length
              ? "Review updated deployment notes."
              : "Review the deployment.",
            location: { kind: "markdown", start_line: 1, end_line: 1 },
          },
        ],
      },
    });
  });
  const conflict = "The draft changed or was already approved. Reload the preview.";
  await page.route("**/api/knowledge/documents/deployment-notes/approval", async (route) => {
    expect(route.request().method()).toBe("POST");
    expect(route.request().headers()["x-requested-with"]).toBe("XMLHttpRequest");
    expect(route.request().postDataJSON()).toEqual({
      review_fingerprint: review.fingerprint,
      reviewed_by: "Alex",
    });
    approvals.push(review.fingerprint);
    if (approvals.length === 1) {
      review.fingerprint = "c".repeat(64);
      await route.fulfill({ status: 409, json: { detail: conflict } });
      return;
    }
    approved = true;
    await route.fulfill({
      json: { id: entry.id, title: entry.title, status: "approved", reviewed_by: "Alex" },
    });
  });

  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/knowledge");
  const folderView = page.getByRole("button", { name: folder.name, exact: true });
  await folderView.click();
  const trigger = page.getByRole("button", { name: "Preview Deployment notes" });
  await trigger.click();
  const dialog = page.getByRole("dialog", { name: entry.title });
  const approve = dialog.getByRole("button", { name: "Approve draft" });
  await expect(dialog.getByText("Reference only")).toBeVisible();
  await expect(approve).toBeDisabled();
  await dialog.getByRole("button", { name: "Next" }).click();
  await expect(dialog.getByText(/Page 2 of 2/)).toBeVisible();
  await dialog.getByLabel("Reviewer name").fill(" Alex ");
  await approve.click();
  await expect(dialog.getByRole("alert")).toHaveText(conflict);
  await expect(approve).toHaveCount(0);
  await dialog.getByRole("button", { name: "Reload preview" }).click();
  await expect(dialog.getByText("Review updated deployment notes.")).toBeVisible();
  await expect(dialog.getByText(/Page 1 of 2/)).toBeVisible();
  await approve.click();
  await expect(dialog).toBeHidden();
  await expect(trigger).toBeFocused();
  await expect(folderView).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByText("Approved", { exact: true })).toBeVisible();
  await expect(page.getByRole("status")).toHaveText("Approved Deployment notes.");
  expect(visits).toEqual([null, "a".repeat(64), null]);
  expect(approvals).toEqual(["a".repeat(64), "c".repeat(64)]);

  await trigger.click();
  await expect(dialog.getByText("Reviewed by Alex")).toBeVisible();
  await expect(approve).toHaveCount(0);
});
