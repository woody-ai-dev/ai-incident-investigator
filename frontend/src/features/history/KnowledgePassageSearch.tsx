import { lazy, Suspense, useEffect, useId, useRef, useState, type FormEvent } from "react";
import { searchInvestigationKnowledge, type KnowledgePassage } from "../../api/history";
import controls from "../../components/FormControls.module.css";
import { sourceLabel } from "../knowledge/sourceLabel";
import styles from "./History.module.css";

const KnowledgeSuggestedChecks = lazy(() => import("./KnowledgeSuggestedChecks"));

type Result =
  | { status: "idle" | "loading" }
  | { status: "error"; message: string }
  | { status: "success"; passages: KnowledgePassage[] };

export function KnowledgePassageSearch({
  investigationId,
  onChecksSaved,
}: {
  investigationId: string;
  onChecksSaved: () => void;
}) {
  const id = useId();
  const active = useRef<AbortController | null>(null);
  const [query, setQuery] = useState("");
  const [result, setResult] = useState<Result>({ status: "idle" });

  useEffect(() => () => active.current?.abort(), []);

  async function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const text = query.trim();
    if (!text || active.current) return;

    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort("timeout"), 30_000);
    active.current = controller;
    setResult({ status: "loading" });
    try {
      const passages = await searchInvestigationKnowledge(investigationId, text, controller.signal);
      if (!controller.signal.aborted) setResult({ status: "success", passages });
    } catch (cause) {
      if (!controller.signal.aborted || controller.signal.reason === "timeout") {
        setResult({
          status: "error",
          message:
            controller.signal.reason === "timeout"
              ? "Knowledge search timed out."
              : cause instanceof Error
                ? cause.message
                : "Could not search knowledge passages.",
        });
      }
    } finally {
      window.clearTimeout(timeout);
      active.current = null;
    }
  }

  return (
    <>
      <form className={styles.knowledgeSearch} onSubmit={(event) => void search(event)}>
        <label htmlFor={id}>Search query</label>
        <p className={styles.hint} id={`${id}-hint`}>
          Search sends your query to OpenAI to create an embedding.
        </p>
        <div className={styles.knowledgeSearchControls}>
          <input
            id={id}
            className={controls.text}
            aria-describedby={`${id}-hint`}
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            maxLength={4000}
            required
          />
          <button type="submit" disabled={!query.trim() || result.status === "loading"}>
            Search passages
          </button>
        </div>
      </form>
      {result.status === "loading" && <p role="status">Searching approved passages…</p>}
      {result.status === "error" && <p role="alert">{result.message}</p>}
      {result.status === "success" && (
        <>
          <p role="status">
            {result.passages.length > 0
              ? `Found ${result.passages.length} ${result.passages.length === 1 ? "passage" : "passages"}.`
              : "No matching passages were found."}
          </p>
          <ul className={styles.knowledgePassages}>
            {result.passages.map((passage) => (
              <li key={passage.id}>
                <details>
                  <summary>{passage.section}</summary>
                  <p className={styles.hint}>
                    {passage.title} · Version {passage.version} · {sourceLabel(passage.location)}
                  </p>
                  <pre>{passage.content}</pre>
                </details>
              </li>
            ))}
          </ul>
          {result.passages.length > 0 && (
            <Suspense fallback={<p role="status">Loading check controls…</p>}>
              <KnowledgeSuggestedChecks
                investigationId={investigationId}
                passages={result.passages}
                onChecksSaved={onChecksSaved}
              />
            </Suspense>
          )}
        </>
      )}
    </>
  );
}
