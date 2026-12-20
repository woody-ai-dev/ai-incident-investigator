import { useEffect, useRef, useState } from "react";
import { generateInvestigationKnowledgeChecks, type KnowledgePassage } from "../../api/history";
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

  useEffect(() => () => active.current?.abort(), []);

  async function generate() {
    if (active.current) return;

    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort("timeout"), 30_000);
    active.current = controller;
    setResult({ status: "loading" });
    try {
      await generateInvestigationKnowledgeChecks(
        investigationId,
        passages.map((passage) => passage.id),
        controller.signal,
      );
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
      <p className={styles.hint}>
        Generating checks sends the saved request, observations, and instructions from these
        passages to OpenAI.
      </p>
      <button type="button" onClick={() => void generate()} disabled={result.status === "loading"}>
        Generate suggested checks
      </button>
      {result.status === "loading" && <p role="status">Generating suggested checks…</p>}
      {result.status === "error" && <p role="alert">{result.message}</p>}
      {result.status === "saved" && <p role="status">Suggested checks saved.</p>}
    </section>
  );
}
