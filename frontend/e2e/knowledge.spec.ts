import { expect, test } from "@playwright/test";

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
