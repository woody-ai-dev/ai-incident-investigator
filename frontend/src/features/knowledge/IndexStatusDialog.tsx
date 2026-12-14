import { useEffect, useRef } from "react";
import { readIndexStatus, type IndexStatus } from "../../api/knowledgeIndex";
import workspace from "../../components/Workspace.module.css";
import { useReadResource } from "../history/useReadResource";
import styles from "./KnowledgeLibrary.module.css";

const statusDetails = {
  empty: ["Empty", "There are no approved documents to index."],
  missing: ["Missing", "Build the index for the current approved documents from the CLI."],
  incompatible: ["Incompatible", "The collection uses a different vector configuration."],
  incomplete: ["Incomplete", "The number of indexed points differs from the expected chunk count."],
  ready: ["Ready", "The collection configuration and point count match the current snapshot."],
} satisfies Record<IndexStatus["status"], [string, string]>;

export function IndexStatusDialog({ onDismiss }: { onDismiss: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const result = useReadResource("knowledge-index-status", readIndexStatus);

  useEffect(() => {
    const element = dialog.current;
    element?.showModal();
    return () => element?.close();
  }, []);

  function dismiss() {
    dialog.current?.close();
    onDismiss();
  }

  return (
    <dialog
      ref={dialog}
      className={`${workspace.panel} ${styles.indexStatusDialog}`}
      aria-labelledby="knowledge-index-title"
      aria-describedby="knowledge-index-description"
      onCancel={(event) => {
        event.preventDefault();
        dismiss();
      }}
    >
      <h2 className={styles.panelTitle} id="knowledge-index-title">
        Index status
      </h2>
      <p className={styles.dialogDescription} id="knowledge-index-description">
        Checks the searchable index for approved documents across all folders.
      </p>
      {result.status === "loading" && <p role="status">Checking index…</p>}
      {result.status === "error" && (
        <p className={styles.error} role="alert">
          {result.error.message}
        </p>
      )}
      {result.status === "success" && (
        <div role="status">
          <strong>{statusDetails[result.data.status][0]}</strong>
          <p className={styles.indexStatusDetail}>{statusDetails[result.data.status][1]}</p>
          <dl className={styles.indexStatusCounts}>
            <dt>Approved documents</dt>
            <dd>{result.data.documents.length}</dd>
            <dt>Expected chunks</dt>
            <dd>{result.data.chunk_count}</dd>
            {result.data.indexed_point_count !== null && (
              <>
                <dt>Indexed points</dt>
                <dd>{result.data.indexed_point_count}</dd>
              </>
            )}
          </dl>
        </div>
      )}
      <div className={styles.dialogActions}>
        <button
          type="button"
          className={`${workspace.textButton} ${styles.dialogCancel}`}
          onClick={dismiss}
        >
          Close
        </button>
        <button
          type="button"
          className={`${workspace.textButton} ${styles.dialogCancel}`}
          aria-disabled={result.status === "loading"}
          onClick={() => {
            if (result.status !== "loading") result.retry();
          }}
        >
          Check again
        </button>
      </div>
    </dialog>
  );
}
