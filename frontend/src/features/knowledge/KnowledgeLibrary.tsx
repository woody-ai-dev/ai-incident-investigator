import { lazy, Suspense, useRef, useState, type FormEvent } from "react";
import {
  createFolder,
  readLibrary,
  setDocumentFolder,
  type DraftVersion,
  type Folder,
  type Library,
  type LibraryDocument,
} from "../../api/knowledge";
import type { DraftApproval } from "../../api/knowledgePreview";
import { SelectField } from "../../components/SelectField";
import controls from "../../components/FormControls.module.css";
import workspace from "../../components/Workspace.module.css";
import { useReadResource } from "../history/useReadResource";
import { DeleteFolderDialog } from "./DeleteFolderDialog";
import { IndexStatusDialog } from "./IndexStatusDialog";
import styles from "./KnowledgeLibrary.module.css";

const UploadDraftDialog = lazy(() => import("./UploadDraftDialog"));
const DocumentPreviewDialog = lazy(() => import("./DocumentPreviewDialog"));

function LibraryContents({
  library,
  updateLibrary,
  refresh,
  refreshing,
  refreshError,
}: {
  library: Library;
  updateLibrary: (update: (current: Library) => Library) => void;
  refresh: () => void;
  refreshing: boolean;
  refreshError: string;
}) {
  const [selection, setSelection] = useState("all");
  const [name, setName] = useState("");
  const [pending, setPending] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [folderToDelete, setFolderToDelete] = useState<Folder | null>(null);
  const [uploadTarget, setUploadTarget] = useState<LibraryDocument | "draft" | null>(null);
  const [indexStatusOpen, setIndexStatusOpen] = useState(false);
  const [previewDocument, setPreviewDocument] = useState<LibraryDocument | null>(null);
  const unfiledButton = useRef<HTMLButtonElement>(null);
  const busy = pending || refreshing;
  const folders = [...library.folders].sort((a, b) => a.name.localeCompare(b.name));
  const documentCounts = new Map<string | null, number>();
  for (const document of library.documents) {
    const folderId = document.folder_id;
    documentCounts.set(folderId, (documentCounts.get(folderId) ?? 0) + 1);
  }
  const allDocuments = { id: "all", name: "All documents", count: library.documents.length };
  const views = [
    allDocuments,
    { id: "unfiled", name: "Unfiled", count: documentCounts.get(null) ?? 0 },
  ];
  const folderViews = folders.map((folder) => ({
    ...folder,
    count: documentCounts.get(folder.id) ?? 0,
  }));
  const selectedView =
    [...views, ...folderViews].find((view) => view.id === selection) ?? allDocuments;
  const activeView = selectedView.id;
  const selectedFolder = folders.find((folder) => folder.id === activeView);
  const folderOptions = folders.map((folder) => ({ value: folder.id, label: folder.name }));
  const documents = library.documents.filter(
    (document) =>
      activeView === "all" || document.folder_id === (activeView === "unfiled" ? null : activeView),
  );

  async function save(change: () => Promise<void>) {
    setPending(true);
    setMessage("");
    setError("");
    try {
      await change();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not save the folder change.");
    } finally {
      setPending(false);
    }
  }

  function addFolder(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || !name.trim()) return;
    void save(async () => {
      const folder = await createFolder(name.trim());
      updateLibrary((current) => ({ ...current, folders: [...current.folders, folder] }));
      setName("");
      setSelection(folder.id);
      setMessage(`Created folder ${folder.name}.`);
    });
  }

  function moveDocument(id: string, folderId: string) {
    if (busy) return;
    void save(async () => {
      const document = await setDocumentFolder(id, folderId || null);
      updateLibrary((current) => ({
        ...current,
        documents: current.documents.map((item) => (item.id === id ? document : item)),
      }));
      const destination = folders.find((folder) => folder.id === document.folder_id);
      setMessage(`${document.title} moved to ${destination?.name ?? "Unfiled"}.`);
    });
  }

  function renderView(view: typeof allDocuments) {
    return (
      <li key={view.id}>
        <button
          ref={view.id === "unfiled" ? unfiledButton : undefined}
          type="button"
          className={styles.view}
          aria-pressed={activeView === view.id}
          onClick={() => setSelection(view.id)}
        >
          <span>{view.name}</span>
          <span className={styles.viewCount} aria-hidden="true">
            {view.count}
          </span>
        </button>
      </li>
    );
  }

  function handleFolderDeleted(folder: Folder) {
    updateLibrary((current) => ({
      folders: current.folders.filter((item) => item.id !== folder.id),
      documents: current.documents.map((document) =>
        document.folder_id === folder.id ? { ...document, folder_id: null } : document,
      ),
    }));
    setFolderToDelete(null);
    setSelection("unfiled");
    setMessage(`Deleted folder ${folder.name}. Its documents are in Unfiled.`);
    setError("");
    unfiledButton.current?.focus();
  }

  function handleUploaded(document: LibraryDocument, placementIssue: string) {
    updateLibrary((current) => ({ ...current, documents: [...current.documents, document] }));
    setUploadTarget(null);
    setSelection(document.folder_id ?? "unfiled");
    setMessage(`Uploaded ${document.title} as a draft.`);
    setError(placementIssue);
  }

  function handleVersionUploaded(version: DraftVersion) {
    updateLibrary((current) => ({
      ...current,
      documents: current.documents.map((document) =>
        document.id === version.id ? { ...document, ...version } : document,
      ),
    }));
    setUploadTarget(null);
    setMessage(`Version ${version.version} uploaded as a draft.`);
    setError("");
  }

  function handleApproved(approval: DraftApproval) {
    updateLibrary((current) => ({
      ...current,
      documents: current.documents.map((document) =>
        document.id === approval.id ? { ...document, status: approval.status } : document,
      ),
    }));
    setPreviewDocument(null);
    setMessage(`Approved ${approval.title}.`);
    setError("");
  }

  return (
    <div className={styles.layout}>
      <section className={workspace.panel} aria-labelledby="library-folders">
        <h2 className={styles.panelTitle} id="library-folders">
          Folders
        </h2>
        <ul className={`${styles.views} ${styles.documentViews}`} aria-label="Document views">
          {views.map(renderView)}
        </ul>
        {folderViews.length > 0 && (
          <ul className={`${styles.views} ${styles.folderViews}`} aria-label="Saved folders">
            {folderViews.map(renderView)}
          </ul>
        )}
        <form className={styles.createFolder} onSubmit={addFolder}>
          <div className={styles.field}>
            <label htmlFor="folder-name">Folder name</label>
            <input
              id="folder-name"
              className={controls.text}
              value={name}
              onChange={(event) => setName(event.target.value)}
              required
              maxLength={100}
            />
          </div>
          <button type="submit" className={workspace.primaryButton} disabled={busy || !name.trim()}>
            Create folder
          </button>
        </form>
      </section>
      <section className={workspace.panel} aria-labelledby="library-documents">
        <header className={styles.documentHeading}>
          <div>
            <h2 className={styles.panelTitle} id="library-documents">
              {selectedView.name}
            </h2>
            <p className={styles.documentCount}>
              {documents.length} {documents.length === 1 ? "document" : "documents"}
            </p>
          </div>
          <div className={styles.folderActions}>
            <button
              type="button"
              className={`${workspace.primaryButton} ${styles.uploadAction}`}
              disabled={busy}
              onClick={() => setUploadTarget("draft")}
            >
              Upload draft
            </button>
            <button
              type="button"
              className={workspace.textButton}
              aria-disabled={busy}
              onClick={() => {
                if (busy) return;
                setMessage("");
                setError("");
                refresh();
              }}
            >
              Refresh
            </button>
            <button
              type="button"
              className={workspace.textButton}
              disabled={busy}
              onClick={() => setIndexStatusOpen(true)}
            >
              Index status
            </button>
            {selectedFolder && (
              <button
                type="button"
                className={`${workspace.textButton} ${styles.deleteAction}`}
                disabled={busy}
                onClick={() => setFolderToDelete(selectedFolder)}
              >
                Delete folder
              </button>
            )}
          </div>
        </header>
        <p className={styles.feedback} role="status">
          {refreshing ? "Refreshing documents…" : pending ? "Saving…" : message}
        </p>
        {(error || refreshError) && (
          <p className={styles.error} role="alert">
            {error || refreshError}
          </p>
        )}
        {documents.length === 0 ? (
          <div className={workspace.emptyState}>
            {activeView === "all" ? (
              <p>No documents in the catalog.</p>
            ) : activeView === "unfiled" ? (
              <p>No unfiled documents.</p>
            ) : (
              <>
                <h3>This folder is empty.</h3>
                <p>Open All documents and use a document’s Folder menu to move it here.</p>
              </>
            )}
          </div>
        ) : (
          <ul className={styles.documents} aria-label="Documents">
            {documents.map((document) => {
              const controlId = `folder-for-${document.id}`;
              return (
                <li key={document.id} className={styles.document}>
                  <div className={styles.details}>
                    <h3>{document.title}</h3>
                    <p>
                      {document.format.toUpperCase()} · Version {document.version} ·{" "}
                      {document.service} / {document.environment}
                    </p>
                    <div className={styles.documentActions}>
                      <button
                        type="button"
                        className={workspace.textButton}
                        disabled={busy}
                        onClick={() => setPreviewDocument(document)}
                      >
                        Preview<span className={styles.srOnly}> {document.title}</span>
                      </button>
                      {document.can_upload_version && (
                        <button
                          type="button"
                          className={workspace.textButton}
                          disabled={busy}
                          onClick={() => setUploadTarget(document)}
                        >
                          Upload new version
                          <span className={styles.srOnly}> of {document.title}</span>
                        </button>
                      )}
                    </div>
                  </div>
                  <span className={styles.status} data-status={document.status}>
                    {document.status === "approved" ? "Approved" : "Draft"}
                  </span>
                  <div className={`${styles.field} ${styles.folderField}`}>
                    <label htmlFor={controlId}>
                      Folder<span className={styles.srOnly}> for {document.title}</span>
                    </label>
                    <SelectField
                      id={controlId}
                      name={controlId}
                      value={document.folder_id ?? ""}
                      emptyLabel="Unfiled"
                      options={folderOptions}
                      disabled={busy}
                      onValueChange={(folderId) => moveDocument(document.id, folderId)}
                    />
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </section>
      {folderToDelete && (
        <DeleteFolderDialog
          folder={folderToDelete}
          onDismiss={() => setFolderToDelete(null)}
          onDeleted={() => handleFolderDeleted(folderToDelete)}
        />
      )}
      {indexStatusOpen && <IndexStatusDialog onDismiss={() => setIndexStatusOpen(false)} />}
      {uploadTarget && (
        <Suspense fallback={<p role="status">Loading upload form…</p>}>
          {uploadTarget === "draft" ? (
            <UploadDraftDialog
              kind="draft"
              folder={selectedFolder}
              existingIds={library.documents.map((document) => document.id)}
              onDismiss={() => setUploadTarget(null)}
              onUploaded={handleUploaded}
            />
          ) : (
            <UploadDraftDialog
              kind="version"
              document={uploadTarget}
              onDismiss={() => setUploadTarget(null)}
              onUploaded={handleVersionUploaded}
            />
          )}
        </Suspense>
      )}
      {previewDocument && (
        <Suspense fallback={<p role="status">Loading preview…</p>}>
          <DocumentPreviewDialog
            document={previewDocument}
            onDismiss={(refreshLibrary) => {
              setPreviewDocument(null);
              if (refreshLibrary) refresh();
            }}
            onApproved={handleApproved}
          />
        </Suspense>
      )}
    </div>
  );
}

export default function KnowledgeLibrary() {
  const result = useReadResource("knowledge-library", readLibrary);
  const [snapshot, setSnapshot] = useState<{ source: Library; current: Library } | null>(null);
  if (result.status === "success" && result.data !== snapshot?.source) {
    setSnapshot({ source: result.data, current: result.data });
  }

  return (
    <section aria-labelledby="knowledge-library-heading">
      <div className={workspace.title}>
        <h1 id="knowledge-library-heading">Knowledge library</h1>
        <span>Browse reviewed documents and drafts, and organize them into folders.</span>
      </div>
      {snapshot === null && result.status === "loading" && (
        <div className={workspace.emptyState}>
          <p role="status">Loading documents…</p>
        </div>
      )}
      {snapshot === null && result.status === "error" && (
        <div className={workspace.emptyState}>
          <p role="alert">{result.error.message}</p>
          <button type="button" className={workspace.textButton} onClick={result.retry}>
            Try again
          </button>
        </div>
      )}
      {snapshot !== null && (
        <LibraryContents
          library={snapshot.current}
          updateLibrary={(update) =>
            setSnapshot(
              (previous) => previous && { ...previous, current: update(previous.current) },
            )
          }
          refresh={result.retry}
          refreshing={result.status === "loading"}
          refreshError={result.status === "error" ? result.error.message : ""}
        />
      )}
    </section>
  );
}
