import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import { ApiError } from "../../api/client";
import {
  generateInvestigationKnowledgeChecks,
  searchInvestigationKnowledge,
  type KnowledgePassage,
} from "../../api/history";
import controls from "../../components/FormControls.module.css";
import styles from "./History.module.css";
import KnowledgeSuggestedChecks from "./KnowledgeSuggestedChecks";
import { RegenerateChecksDialog } from "./RegenerateChecksDialog";

type SearchResult =
  | { status: "idle" | "loading" }
  | { status: "error"; message: string }
  | { status: "success"; passages: KnowledgePassage[]; selected: ReadonlySet<string> };

type GenerationResult =
  { status: "idle" | "loading" | "saved" } | { status: "error"; message: string };

export default function KnowledgePassageSearch({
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
  const id = useId();
  const active = useRef<AbortController | null>(null);
  const [query, setQuery] = useState("");
  const [result, setResult] = useState<SearchResult>({ status: "idle" });
  const [generation, setGeneration] = useState<GenerationResult>({ status: "idle" });
  const [confirmation, setConfirmation] = useState<{ etag: string | null } | null>(null);
  const generating = generation.status === "loading";

  useEffect(() => () => active.current?.abort(), []);

  async function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const text = query.trim();
    if (!text || active.current) return;

    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort("timeout"), 30_000);
    active.current = controller;
    setResult({ status: "loading" });
    setGeneration({ status: "idle" });
    try {
      const passages = await searchInvestigationKnowledge(investigationId, text, controller.signal);
      if (!controller.signal.aborted) {
        setResult({
          status: "success",
          passages,
          selected: new Set(passages.map((passage) => passage.id)),
        });
      }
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

  function selectPassage(id: string, checked: boolean) {
    if (active.current) return;
    setResult((current) => {
      if (current.status !== "success") return current;
      const selected = new Set(current.selected);
      if (checked) selected.add(id);
      else selected.delete(id);
      return { ...current, selected };
    });
    setGeneration({ status: "idle" });
  }

  async function generate(etag: string | null) {
    if (active.current || result.status !== "success" || result.selected.size === 0) return;
    const passageIds = result.passages
      .filter((passage) => result.selected.has(passage.id))
      .map(({ id }) => id);

    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort("timeout"), 30_000);
    active.current = controller;
    setGeneration({ status: "loading" });
    try {
      await generateInvestigationKnowledgeChecks(
        investigationId,
        passageIds,
        controller.signal,
        etag,
      );
      if (!controller.signal.aborted) {
        setGeneration({ status: "saved" });
        reloadSavedChecks();
      }
    } catch (cause) {
      if (!controller.signal.aborted || controller.signal.reason === "timeout") {
        setGeneration({
          status: "error",
          message: generationErrorMessage(cause, controller.signal.reason === "timeout"),
        });
        if (cause instanceof ApiError && cause.status === 409) reloadSavedChecks();
      }
    } finally {
      window.clearTimeout(timeout);
      active.current = null;
    }
  }

  function requestGeneration() {
    if (active.current || savedChecksTag === undefined) return;
    if (hasSavedChecks === false) {
      void generate(savedChecksTag);
    } else {
      setConfirmation({ etag: savedChecksTag });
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
          <button
            type="submit"
            disabled={!query.trim() || result.status === "loading" || generating}
          >
            Search passages
          </button>
        </div>
      </form>
      {result.status === "loading" && <p role="status">Searching approved passages…</p>}
      {result.status === "error" && <p role="alert">{result.message}</p>}
      {result.status === "success" &&
        (result.passages.length ? (
          <KnowledgeSuggestedChecks
            passages={result.passages}
            selected={result.selected}
            generating={generating}
            hasSavedChecks={hasSavedChecks === true}
            generationReady={savedChecksTag !== undefined}
            onSelect={selectPassage}
            onGenerate={requestGeneration}
          />
        ) : (
          <p role="status">No matching passages were found.</p>
        ))}
      {generating && <p role="status">Generating suggested checks…</p>}
      {generation.status === "error" && (
        <>
          <p role="alert">{generation.message}</p>
          <button type="button" disabled={savedChecksLoading} onClick={reloadSavedChecks}>
            {savedChecksLoading ? "Checking saved result…" : "Check saved result"}
          </button>
        </>
      )}
      {generation.status === "saved" && <p role="status">Suggested checks saved.</p>}
      {confirmation && (
        <RegenerateChecksDialog
          onDismiss={() => setConfirmation(null)}
          onConfirm={() => {
            setConfirmation(null);
            void generate(confirmation.etag);
          }}
        />
      )}
    </>
  );
}

function generationErrorMessage(error: unknown, timedOut: boolean) {
  if (timedOut) {
    return "The generation request timed out. Check the saved result before trying again.";
  }
  if (error instanceof ApiError && error.status === null) {
    return "The request ended before the result was confirmed. Check the saved result before trying again.";
  }
  return error instanceof Error ? error.message : "Could not generate suggested checks.";
}
