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
