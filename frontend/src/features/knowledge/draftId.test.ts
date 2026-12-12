import { describe, expect, it } from "vitest";
import { suggestDraftId } from "./draftId";

describe("suggestDraftId", () => {
  it("makes a valid ID from the filename and skips IDs already in use", () => {
    expect(suggestDraftId("Payment Incident.MD", ["payment-incident", "payment-incident-2"])).toBe(
      "payment-incident-3",
    );
    expect(suggestDraftId("2026 – Résumé.pdf", [])).toBe("document-2026-resume");
    expect(suggestDraftId("Отчёт.pdf", [])).toBe("document");
  });

  it("leaves room for a suffix on long filenames", () => {
    const filename = `${"a".repeat(90)}.md`;
    const first = suggestDraftId(filename, []);
    expect(first).toHaveLength(64);
    expect(suggestDraftId(filename, [first])).toBe(`${"a".repeat(62)}-2`);
  });
});
