import { useEffect, useRef, useState } from "react";
import {
  generateInvestigationKnowledgeChecks,
  type KnowledgePassage,
  type KnowledgeRecommendations,
} from "../../api/history";
import { sourceLabel } from "../knowledge/sourceLabel";
import styles from "./History.module.css";

type Result =
  | { status: "idle" | "loading" }
  | { status: "error"; message: string }
  | { status: "success"; data: KnowledgeRecommendations };

export default function KnowledgeSuggestedChecks({
  investigationId,
  passages,
}: {
  investigationId: string;
  passages: KnowledgePassage[];
}) {
  const active = useRef<AbortController | null>(null);
  const [result, setResult] = useState<Result>({ status: "idle" });
  const byId = new Map(passages.map((passage) => [passage.id, passage]));

  useEffect(() => () => active.current?.abort(), []);

  async function generate() {
    if (active.current) return;

    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort("timeout"), 30_000);
    active.current = controller;
    setResult({ status: "loading" });
    try {
      const data = await generateInvestigationKnowledgeChecks(
        investigationId,
        [...byId.keys()],
        controller.signal,
      );
      if (!controller.signal.aborted) setResult({ status: "success", data });
    } catch (cause) {
      if (!controller.signal.aborted || controller.signal.reason === "timeout") {
        setResult({
          status: "error",
          message:
            controller.signal.reason === "timeout"
              ? "Check generation timed out."
              : cause instanceof Error
                ? cause.message
                : "Could not generate suggested checks.",
        });
      }
    } finally {
      window.clearTimeout(timeout);
      active.current = null;
    }
  }

  return (
    <section className={styles.knowledgeSearch} aria-label="Suggested checks">
      <p className={styles.hint}>
        Generating checks sends the saved request, observations, and instructions from these
        passages to OpenAI.
      </p>
      <button type="button" onClick={() => void generate()} disabled={result.status === "loading"}>
        Generate suggested checks
      </button>
      {result.status === "loading" && <p role="status">Generating suggested checks…</p>}
      {result.status === "error" && <p role="alert">{result.message}</p>}
      {result.status === "success" && (
        <>
          <p role="status">
            {result.data.checks.length > 0
              ? "Suggested checks ready."
              : "No checks were suggested."}
          </p>
          {result.data.checks.length > 0 && (
            <ol className={styles.knowledgeChecks}>
              {result.data.checks.map((check, index) => (
                <li key={index}>
                  <strong>{check.action}</strong>
                  <p>{check.reason}</p>
                  <ul className={styles.knowledgeCitations} aria-label="Source passages">
                    {check.knowledge_ids.map((id) => {
                      const passage = byId.get(id);
                      if (!passage) return null;
                      const anchor = `passage-${id}`;
                      return (
                        <li key={id}>
                          <a
                            href={`#${anchor}`}
                            onClick={() => {
                              const target = document.getElementById(anchor);
                              if (target instanceof HTMLDetailsElement) target.open = true;
                            }}
                          >
                            {passage.title} · Version {passage.version} ·{" "}
                            {sourceLabel(passage.location)}
                          </a>
                        </li>
                      );
                    })}
                  </ul>
                  {check.evidence_ids.length > 0 && (
                    <p className={styles.hint}>Evidence {check.evidence_ids.join(", ")}</p>
                  )}
                </li>
              ))}
            </ol>
          )}
          {result.data.limitations.length > 0 && (
            <ul aria-label="Limitations" className={styles.knowledgeCitations}>
              {result.data.limitations.map((limitation, index) => (
                <li key={index}>{limitation}</li>
              ))}
            </ul>
          )}
        </>
      )}
    </section>
  );
}
