import { useCallback } from "react";
import { getSavedKnowledgeChecks } from "../../api/history";
import { downloadJson } from "../../utils/downloadJson";
import type { EvidenceReferencesRenderer } from "../investigations/ReportView";
import { sourceLabel } from "../knowledge/sourceLabel";
import { LLMUsageSummary } from "../usage/LLMUsageSummary";
import styles from "./History.module.css";
import { savedTime } from "./presentation";
import { useReadResource } from "./useReadResource";

export default function SavedSuggestedChecks({
  investigationId,
  revision,
  renderEvidenceReferences,
}: {
  investigationId: string;
  revision: number;
  renderEvidenceReferences: EvidenceReferencesRenderer;
}) {
  const load = useCallback(
    (signal: AbortSignal) => getSavedKnowledgeChecks(investigationId, signal),
    [investigationId],
  );
  const result = useReadResource(`${investigationId}/${revision}`, load);
  if (result.status === "loading") return <p role="status">Loading saved suggested checks…</p>;
  if (result.status === "error") {
    return (
      <section className={styles.knowledgeSearch} aria-label="Saved suggested checks">
        <p role="alert">{result.error.message}</p>
        <button type="button" onClick={result.retry}>
          Reload saved checks
        </button>
      </section>
    );
  }
  if (!result.data) return null;

  const snapshot = result.data;
  const {
    recommendations,
    passages,
    configured_model,
    generated_at,
    generation_usage,
    input_passages,
  } = snapshot;
  const byId = new Map(passages.map((passage) => [passage.id, passage]));
  return (
    <section className={styles.knowledgeSearch} aria-labelledby="saved-suggested-checks">
      <div className={styles.savedChecksHeader}>
        <h2 id="saved-suggested-checks" className={styles.knowledgeSummary}>
          Saved suggested checks
        </h2>
        <button
          type="button"
          onClick={() =>
            downloadJson(`investigation-${investigationId}-knowledge-checks.json`, {
              ...snapshot,
              investigation_id: investigationId,
            })
          }
        >
          Export checks as JSON
        </button>
      </div>
      <p className={styles.hint}>
        <time dateTime={generated_at}>{savedTime(generated_at)}</time>
        {!generation_usage && ` · ${configured_model}`}
      </p>
      <LLMUsageSummary usage={generation_usage} />
      {input_passages && (
        <details>
          <summary className={styles.knowledgeSummary}>
            Generation context ({input_passages.length}{" "}
            {input_passages.length === 1 ? "passage" : "passages"})
          </summary>
          <ul className={styles.knowledgeCitations}>
            {input_passages.map((source) => (
              <li key={source.id}>
                <strong>{source.title}</strong> · Version {source.version} · {source.section} ·{" "}
                {sourceLabel(source.location)}
                {byId.has(source.id) && " · Cited"}
              </li>
            ))}
          </ul>
        </details>
      )}
      {recommendations.checks.length > 0 ? (
        <ol className={styles.knowledgeChecks}>
          {recommendations.checks.map((check, index) => (
            <li key={index}>
              <strong>{check.action}</strong>
              <p>{check.reason}</p>
              <ul className={styles.knowledgeCitations} aria-label="Source passages">
                {check.knowledge_ids.map((id) => {
                  const passage = byId.get(id);
                  if (!passage) return null;
                  return (
                    <li key={id}>
                      <details>
                        <summary>
                          {passage.title} · Version {passage.version} ·{" "}
                          {sourceLabel(passage.location)}
                        </summary>
                        <p>{passage.section}</p>
                        <pre>{passage.content}</pre>
                      </details>
                    </li>
                  );
                })}
              </ul>
              {check.evidence_ids.length > 0 && renderEvidenceReferences(check.evidence_ids)}
            </li>
          ))}
        </ol>
      ) : (
        <p>No checks were suggested.</p>
      )}
      {recommendations.limitations.length > 0 && (
        <ul aria-label="Limitations" className={styles.knowledgeCitations}>
          {recommendations.limitations.map((limitation, index) => (
            <li key={index}>{limitation}</li>
          ))}
        </ul>
      )}
    </section>
  );
}
