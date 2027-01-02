import { lazy, Suspense, useCallback, useEffect, useState } from "react";
import { getInvestigationKnowledge, getSavedKnowledgeChecks } from "../../api/history";
import type { EvidenceReferencesRenderer } from "../investigations/ReportView";
import styles from "./History.module.css";
import { useReadResource } from "./useReadResource";

const KnowledgePassageSearch = lazy(() => import("./KnowledgePassageSearch"));
const SavedSuggestedChecks = lazy(() => import("./SavedSuggestedChecks"));
const GENERATION_POLL_INTERVAL_MS = 2000;

export function ApplicableKnowledge({
  investigationId,
  renderEvidenceReferences,
}: {
  investigationId: string;
  renderEvidenceReferences: EvidenceReferencesRenderer;
}) {
  // Keep the request and selection alive when the disclosure is collapsed.
  const [hasOpened, setHasOpened] = useState(false);
  const [open, setOpen] = useState(false);
  return (
    <details
      className={styles.card}
      onToggle={(event) => {
        setOpen(event.currentTarget.open);
        if (event.currentTarget.open) setHasOpened(true);
      }}
    >
      <summary className={styles.knowledgeSummary}>Applicable knowledge</summary>
      {hasOpened && (
        <KnowledgeContent
          investigationId={investigationId}
          open={open}
          renderEvidenceReferences={renderEvidenceReferences}
        />
      )}
    </details>
  );
}

function KnowledgeContent({
  investigationId,
  open,
  renderEvidenceReferences,
}: {
  investigationId: string;
  open: boolean;
  renderEvidenceReferences: EvidenceReferencesRenderer;
}) {
  const load = useCallback(
    (signal: AbortSignal) => getSavedKnowledgeChecks(investigationId, signal),
    [investigationId],
  );
  const saved = useReadResource(investigationId, load);
  const [lastSaved, setLastSaved] = useState<Awaited<ReturnType<typeof getSavedKnowledgeChecks>>>();
  if (saved.status === "success" && saved.data !== lastSaved) {
    setLastSaved(saved.data);
  }
  const latest = saved.status === "success" ? saved.data : lastSaved;
  const snapshot = latest?.snapshot;
  const generationStatus = saved.status !== "error" ? latest?.generationStatus : undefined;
  const generationInProgress = generationStatus === "running";
  const { status, retry } = saved;

  useEffect(() => {
    if (!open || status !== "success" || !generationInProgress) return;
    const timer = window.setTimeout(retry, GENERATION_POLL_INTERVAL_MS);
    return () => window.clearTimeout(timer);
  }, [open, status, generationInProgress, retry]);

  return (
    <>
      <KnowledgeDocuments
        investigationId={investigationId}
        hasSavedChecks={snapshot ? true : saved.status === "success" ? false : undefined}
        savedChecksLoading={saved.status === "loading"}
        savedChecksTag={status === "success" && !generationInProgress ? saved.data.etag : undefined}
        reloadSavedChecks={retry}
      />
      {generationInProgress && (
        <p role="status">Suggested checks are being generated for this investigation.</p>
      )}
      {generationStatus === "failed" && (
        <p role="status">The last generation failed. You can generate suggested checks again.</p>
      )}
      {generationStatus === "expired" && (
        <p role="status">The system stopped waiting for the last generation. You can try again.</p>
      )}
      {status === "loading" && !generationInProgress && (
        <p role="status">Loading saved suggested checks…</p>
      )}
      {saved.status === "error" && (
        <div className={styles.knowledgeSearch}>
          <p role="alert">{saved.error.message}</p>
          <button type="button" onClick={saved.retry}>
            Reload saved checks
          </button>
        </div>
      )}
      {snapshot && (
        <Suspense fallback={<p role="status">Loading saved suggested checks…</p>}>
          <SavedSuggestedChecks
            investigationId={investigationId}
            snapshot={snapshot}
            renderEvidenceReferences={renderEvidenceReferences}
          />
        </Suspense>
      )}
    </>
  );
}

function KnowledgeDocuments({
  investigationId,
  hasSavedChecks,
  savedChecksLoading,
  savedChecksTag,
  reloadSavedChecks,
}: {
  investigationId: string;
  hasSavedChecks: boolean | undefined;
  savedChecksLoading: boolean;
  savedChecksTag: string | null | undefined;
  reloadSavedChecks: () => void;
}) {
  const load = useCallback(
    (signal: AbortSignal) => getInvestigationKnowledge(investigationId, signal),
    [investigationId],
  );
  const result = useReadResource(investigationId, load);
  if (result.status === "loading") return <p role="status">Checking the knowledge catalog…</p>;
  if (result.status === "error") {
    return (
      <>
        <p role="alert">{result.error.message}</p>
        <button type="button" onClick={result.retry}>
          Try again
        </button>
      </>
    );
  }
  if (!result.data.length) {
    return <p role="status">No approved documents matched the saved observations.</p>;
  }
  return (
    <>
      <p className={styles.hint}>
        Matches from the current catalog using this report’s scope and observations.
      </p>
      <ul className={styles.knowledgeDocuments}>
        {result.data.map((document) => (
          <li key={document.id}>
            <strong>{document.title}</strong>
            <span>Version {document.version}</span>
          </li>
        ))}
      </ul>
      <Suspense fallback={<p role="status">Loading passage search…</p>}>
        <KnowledgePassageSearch
          investigationId={investigationId}
          hasSavedChecks={hasSavedChecks}
          savedChecksLoading={savedChecksLoading}
          savedChecksTag={savedChecksTag}
          reloadSavedChecks={reloadSavedChecks}
        />
      </Suspense>
    </>
  );
}
