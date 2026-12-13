import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import type { LibraryDocument } from "../../api/knowledge";
import {
  approveDraft,
  readDocumentPreview,
  type DocumentPreview,
  type DraftApproval,
  type DraftReview,
} from "../../api/knowledgePreview";
import controls from "../../components/FormControls.module.css";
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

function ReviewDetails({ review }: { review: DraftReview }) {
  return (
    <dl className={styles.reviewDetails}>
      <dt>Type</dt>
      <dd>{review.document_type}</dd>
      <dt>Owner</dt>
      <dd>{review.owner}</dd>
      <dt>Scope</dt>
      <dd>
        {review.service} / {review.environment}
      </dd>
      <dt>Applicability</dt>
      <dd>
        {review.applicability === null ? (
          "No evidence conditions"
        ) : review.applicability.length === 0 ? (
          "Reference only"
        ) : (
          <ul>
            {review.applicability.map((rule, index) => (
              <li key={index}>
                {rule.kind === "log_prefix"
                  ? `Log starts with ${rule.prefix}`
                  : rule.kind === "metric"
                    ? `Metric evidence ${rule.evidence_id}`
                    : "Evidence collection gap"}
              </li>
            ))}
          </ul>
        )}
      </dd>
      {!!review.instruction_conditions?.length && (
        <>
          <dt>Instruction conditions</dt>
          <dd>
            <ul>
              {review.instruction_conditions.map((condition, index) => (
                <li key={index}>
                  {condition.prefix} · {condition.statuses.join(", ")} · Evidence IDs{" "}
                  {condition.allow_evidence_ids ? "allowed" : "excluded"}
                </li>
              ))}
            </ul>
          </dd>
        </>
      )}
    </dl>
  );
}

export default function DocumentPreviewDialog({
  document,
  onDismiss,
  onApproved,
}: {
  document: LibraryDocument;
  onDismiss: (refreshLibrary: boolean) => void;
  onApproved: (approval: DraftApproval) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const content = useRef<HTMLDivElement>(null);
  const [position, setPosition] = useState<{ page: number; fingerprint: string | undefined }>({
    page: 1,
    fingerprint: undefined,
  });
  const [pending, setPending] = useState(false);
  const [reviewer, setReviewer] = useState("");
  const [approvalError, setApprovalError] = useState("");
  const load = useCallback(
    (signal: AbortSignal) =>
      readDocumentPreview(document.id, position.page, position.fingerprint, signal),
    [document.id, position.page, position.fingerprint],
  );
  const result = useReadResource(
    `${document.id}/${position.page}/${position.fingerprint ?? ""}`,
    load,
  );
  const [preview, setPreview] = useState<DocumentPreview | null>(null);
  if (result.status === "success" && result.data !== preview) setPreview(result.data);
  const loading = result.status === "loading";
  const canNavigate = result.status === "success" && !pending && !approvalError;
  const stalePreview = result.status === "error" && result.error.status === 409;

  useEffect(() => {
    const element = dialog.current;
    element?.showModal();
    return () => element?.close();
  }, []);

  function dismiss() {
    if (pending) return;
    dialog.current?.close();
    onDismiss(
      Boolean(
        approvalError ||
        stalePreview ||
        (preview && (preview.status !== document.status || preview.version !== document.version)),
      ),
    );
  }

  function navigate(next: number) {
    if (!canNavigate || !preview || next < 1 || next > preview.page_count) return;
    content.current?.scrollTo(0, 0);
    setPosition({ page: next, fingerprint: preview.review?.fingerprint });
  }

  function reload() {
    setApprovalError("");
    setPreview(null);
    setPosition({ page: 1, fingerprint: undefined });
    result.retry();
    content.current?.scrollTo(0, 0);
    content.current?.focus();
  }

  async function approve(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!canNavigate || !preview?.review || !reviewer.trim()) return;
    setPending(true);
    let approval: DraftApproval;
    try {
      approval = await approveDraft(document.id, preview.review.fingerprint, reviewer.trim());
    } catch (cause) {
      setApprovalError(cause instanceof Error ? cause.message : "Could not approve the draft.");
      setPending(false);
      return;
    }
    dialog.current?.close();
    onApproved(approval);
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
        <button
          type="button"
          className={styles.secondaryButton}
          disabled={pending}
          onClick={dismiss}
        >
          Close
        </button>
      </header>
      <div ref={content} className={styles.content} tabIndex={-1}>
        {loading && <p role="status">Preparing document preview…</p>}
        {result.status === "error" && (
          <div className={styles.error}>
            <p role="alert">{result.error.message}</p>
            <button
              type="button"
              className={styles.secondaryButton}
              onClick={stalePreview ? reload : result.retry}
            >
              {stalePreview ? "Reload preview" : "Try again"}
            </button>
          </div>
        )}
        {preview && (
          <>
            {preview.review && <ReviewDetails review={preview.review} />}
            {preview.reviewed_by && (
              <p className={styles.sourceHash}>Reviewed by {preview.reviewed_by}</p>
            )}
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
        {approvalError ? (
          <div className={styles.approval}>
            <p className={styles.error} role="alert">
              {approvalError}
            </p>
            <button type="button" className={styles.secondaryButton} onClick={reload}>
              Reload preview
            </button>
          </div>
        ) : (
          preview?.review &&
          result.status === "success" && (
            <form className={styles.approval} onSubmit={(event) => void approve(event)}>
              <p id="approval-description">
                Approve this version after reviewing its text and scope. Indexing is a separate
                step.
              </p>
              <div className={styles.approvalFields}>
                <label>
                  Reviewer name
                  <input
                    className={controls.text}
                    value={reviewer}
                    onChange={(event) => setReviewer(event.target.value)}
                    required
                    maxLength={200}
                    disabled={pending}
                  />
                </label>
                <button
                  type="submit"
                  className={workspace.primaryButton}
                  aria-describedby="approval-description"
                  disabled={pending || !reviewer.trim()}
                >
                  {pending ? "Approving…" : "Approve draft"}
                </button>
              </div>
            </form>
          )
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
