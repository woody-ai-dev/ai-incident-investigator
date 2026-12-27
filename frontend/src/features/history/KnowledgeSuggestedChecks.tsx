import { useEffect, useRef, useState } from "react";
import { generateInvestigationKnowledgeChecks, type KnowledgePassage } from "../../api/history";
import { sourceLabel } from "../knowledge/sourceLabel";
import styles from "./History.module.css";

type Result = { status: "idle" | "loading" | "saved" } | { status: "error"; message: string };

export default function KnowledgeSuggestedChecks({
  investigationId,
  passages,
  onChecksSaved,
}: {
  investigationId: string;
  passages: KnowledgePassage[];
  onChecksSaved: () => void;
}) {
  const active = useRef<AbortController | null>(null);
  const [result, setResult] = useState<Result>({ status: "idle" });
  const [selected, setSelected] = useState(() => new Set(passages.map((passage) => passage.id)));
  const generating = result.status === "loading";

  useEffect(() => () => active.current?.abort(), []);

  function selectPassage(id: string, checked: boolean) {
    setSelected((current) => {
      const next = new Set(current);
      if (checked) next.add(id);
      else next.delete(id);
      return next;
    });
    setResult({ status: "idle" });
  }

  async function generate() {
    const passageIds = passages.filter((passage) => selected.has(passage.id)).map(({ id }) => id);
    if (active.current || passageIds.length === 0) return;

    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort("timeout"), 30_000);
    active.current = controller;
    setResult({ status: "loading" });
    try {
      await generateInvestigationKnowledgeChecks(investigationId, passageIds, controller.signal);
      if (!controller.signal.aborted) {
        setResult({ status: "saved" });
        onChecksSaved();
      }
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
      <fieldset className={styles.passageSelection} disabled={generating}>
        <legend>Passages for suggested checks</legend>
        <p className={styles.hint} role="status">
          {selected.size} of {passages.length} {passages.length === 1 ? "passage" : "passages"}{" "}
          selected
        </p>
        <ul className={styles.knowledgePassages} role="list">
          {passages.map((passage) => {
            const section = passage.section || "Excerpt";
            const location = sourceLabel(passage.location);
            return (
              <li key={passage.id}>
                <input
                  type="checkbox"
                  aria-label={`Include ${section} from ${passage.title}, ${location}`}
                  checked={selected.has(passage.id)}
                  onChange={(event) => selectPassage(passage.id, event.target.checked)}
                />
                <details>
                  <summary>
                    {section}
                    <small>
                      {passage.title} · Version {passage.version} · {location}
                    </small>
                  </summary>
                  <pre>{passage.content}</pre>
                </details>
              </li>
            );
          })}
        </ul>
      </fieldset>
      <p className={styles.hint}>
        Generating checks sends the saved request, observations, and instructions from the selected
        passages to OpenAI.
      </p>
      <button
        type="button"
        onClick={() => void generate()}
        disabled={generating || selected.size === 0}
      >
        Generate suggested checks
      </button>
      {generating && <p role="status">Generating suggested checks…</p>}
      {result.status === "error" && <p role="alert">{result.message}</p>}
      {result.status === "saved" && <p role="status">Suggested checks saved.</p>}
    </section>
  );
}
