import { lazy, Suspense, useCallback, useState } from "react";
import {
  getInvestigationKnowledge,
  getSavedKnowledgeChecks,
  type SavedKnowledgeChecks,
} from "../../api/history";
import type { EvidenceReferencesRenderer } from "../investigations/ReportView";
import styles from "./History.module.css";
import { useReadResource } from "./useReadResource";

const KnowledgePassageSearch = lazy(() => import("./KnowledgePassageSearch"));
const SavedSuggestedChecks = lazy(() => import("./SavedSuggestedChecks"));

export function ApplicableKnowledge({
  investigationId,
  renderEvidenceReferences,
}: {
  investigationId: string;
  renderEvidenceReferences: EvidenceReferencesRenderer;
}) {
  // Keep the request and selection alive when the disclosure is collapsed.
  const [hasOpened, setHasOpened] = useState(false);
  return (
    <details
      className={styles.card}
      onToggle={(event) => {
        if (event.currentTarget.open) setHasOpened(true);
      }}
    >
      <summary className={styles.knowledgeSummary}>Applicable knowledge</summary>
      {hasOpened && (
        <KnowledgeContent
          investigationId={investigationId}
          renderEvidenceReferences={renderEvidenceReferences}
        />
      )}
    </details>
  );
}

function KnowledgeContent({
  investigationId,
  renderEvidenceReferences,
}: {
  investigationId: string;
  renderEvidenceReferences: EvidenceReferencesRenderer;
}) {
  const load = useCallback(
    (signal: AbortSignal) => getSavedKnowledgeChecks(investigationId, signal),
    [investigationId],
  );
  const saved = useReadResource(investigationId, load);
  const [lastSnapshot, setLastSnapshot] = useState<SavedKnowledgeChecks | null>(null);
  if (saved.status === "success" && saved.data !== lastSnapshot) {
    setLastSnapshot(saved.data);
  }
  const snapshot = saved.status === "success" ? saved.data : lastSnapshot;

  return (
    <>
      <KnowledgeDocuments
        investigationId={investigationId}
        hasSavedChecks={snapshot ? true : saved.status === "success" ? false : undefined}
        savedChecksLoading={saved.status === "loading"}
        reloadSavedChecks={saved.retry}
      />
      {saved.status === "loading" && <p role="status">Loading saved suggested checks…</p>}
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
  reloadSavedChecks,
}: {
  investigationId: string;
  hasSavedChecks: boolean | undefined;
  savedChecksLoading: boolean;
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
          reloadSavedChecks={reloadSavedChecks}
        />
      </Suspense>
    </>
  );
}
