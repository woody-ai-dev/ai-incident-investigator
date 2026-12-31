import type { KnowledgePassage } from "../../api/history";
import { sourceLabel } from "../knowledge/sourceLabel";
import styles from "./History.module.css";

export default function KnowledgeSuggestedChecks({
  passages,
  selected,
  generating,
  hasSavedChecks,
  generationReady,
  onSelect,
  onGenerate,
}: {
  passages: KnowledgePassage[];
  selected: ReadonlySet<string>;
  generating: boolean;
  hasSavedChecks: boolean;
  generationReady: boolean;
  onSelect: (id: string, checked: boolean) => void;
  onGenerate: () => void;
}) {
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
                  onChange={(event) => onSelect(passage.id, event.target.checked)}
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
        onClick={onGenerate}
        disabled={generating || !generationReady || selected.size === 0}
      >
        {hasSavedChecks ? "Regenerate suggested checks" : "Generate suggested checks"}
      </button>
    </section>
  );
}
