import { useCallback, useEffect, useRef, useState } from "react";
import type { LibraryDocument } from "../../api/knowledge";
import { readDocumentPreview, type DocumentPreview } from "../../api/knowledgePreview";
import workspace from "../../components/Workspace.module.css";
import { useReadResource } from "../history/useReadResource";
import styles from "./DocumentPreviewDialog.module.css";

function sourceLabel(location: DocumentPreview["chunks"][number]["location"]) {
  if (location.kind === "markdown") {
    return location.start_line === location.end_line
      ? `Line ${location.start_line}`
      : `Lines ${location.start_line}–${location.end_line}`;
  }
  if (location.pages.length) {
    return `${location.pages.length === 1 ? "Page" : "Pages"} ${location.pages.join(", ")}`;
  }
  return `HTML element ${location.item_ref}`;
}

export default function DocumentPreviewDialog({
  document,
  onDismiss,
}: {
  document: LibraryDocument;
  onDismiss: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const content = useRef<HTMLDivElement>(null);
  const [page, setPage] = useState(1);
  const load = useCallback(
    (signal: AbortSignal) => readDocumentPreview(document.id, page, signal),
    [document.id, page],
  );
  const result = useReadResource(`${document.id}/${page}`, load);
  const [preview, setPreview] = useState<DocumentPreview | null>(null);
  if (result.status === "success" && result.data !== preview) setPreview(result.data);
  const loading = result.status === "loading";
  const canNavigate = result.status === "success";

  useEffect(() => {
    const element = dialog.current;
    element?.showModal();
    return () => element?.close();
  }, []);

  function dismiss() {
    dialog.current?.close();
    onDismiss();
  }

  function navigate(next: number) {
    if (!canNavigate || !preview || next < 1 || next > preview.page_count) return;
    content.current?.scrollTo(0, 0);
    setPage(next);
  }

  return (
    <dialog
      ref={dialog}
      className={`${workspace.panel} ${styles.dialog}`}
      aria-labelledby="document-preview-title"
      aria-describedby="document-preview-details"
      onCancel={(event) => {
        event.preventDefault();
        dismiss();
      }}
    >
      <header className={styles.header}>
        <div>
          <h2 id="document-preview-title">{preview?.title ?? document.title}</h2>
          <p id="document-preview-details">
            {(preview?.format ?? document.format).toUpperCase()} · Version{" "}
            {preview?.version ?? document.version} ·{" "}
            {(preview?.status ?? document.status) === "approved" ? "Approved" : "Draft"}
          </p>
        </div>
        <button type="button" className={styles.secondaryButton} onClick={dismiss}>
          Close
        </button>
      </header>
      <div ref={content} className={styles.content}>
        {loading && <p role="status">Preparing document preview…</p>}
        {result.status === "error" && (
          <div className={styles.error}>
            <p role="alert">{result.error.message}</p>
            <button type="button" className={styles.secondaryButton} onClick={result.retry}>
              Try again
            </button>
          </div>
        )}
        {preview && (
          <>
            <p className={styles.sourceHash}>
              Source SHA-256 <code>{preview.source_sha256}</code>
            </p>
            {preview.notes.length > 0 && (
              <ul className={styles.notes} aria-label="Extraction notes">
                {preview.notes.map((note) => (
                  <li key={note}>{note}</li>
                ))}
              </ul>
            )}
            <ol
              className={styles.chunks}
              aria-label="Prepared chunks"
              start={(preview.chunks[0]?.ordinal ?? 0) + 1}
            >
              {preview.chunks.map((chunk) => (
                <li key={chunk.ordinal}>
                  <h3>{chunk.section}</h3>
                  <p className={styles.provenance}>{sourceLabel(chunk.location)}</p>
                  <pre>{chunk.content}</pre>
                </li>
              ))}
            </ol>
          </>
        )}
      </div>
      {preview && (
        <footer className={styles.pagination} aria-label="Preview pages">
          <button
            type="button"
            className={styles.secondaryButton}
            aria-disabled={!canNavigate || preview.page === 1}
            onClick={() => navigate(preview.page - 1)}
          >
            Previous
          </button>
          <span aria-live="polite">
            Page {preview.page} of {preview.page_count} · {preview.chunk_count}{" "}
            {preview.chunk_count === 1 ? "chunk" : "chunks"}
          </span>
          <button
            type="button"
            className={styles.secondaryButton}
            aria-disabled={!canNavigate || preview.page === preview.page_count}
            onClick={() => navigate(preview.page + 1)}
          >
            Next
          </button>
        </footer>
      )}
    </dialog>
  );
}
