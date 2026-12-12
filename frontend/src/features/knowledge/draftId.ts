const maxLength = 64;

export function suggestDraftId(filename: string, existingIds: readonly string[]): string {
  const stem = filename
    .replace(/\.[^.]+$/, "")
    .normalize("NFKD")
    .replace(/\p{M}/gu, "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");
  const base = /^[a-z]/.test(stem) ? stem : stem ? `document-${stem}` : "document";
  const used = new Set(existingIds);
  let candidate = base.slice(0, maxLength).replace(/-+$/, "");
  for (let number = 2; used.has(candidate); number += 1) {
    const suffix = `-${number}`;
    candidate = base.slice(0, maxLength - suffix.length).replace(/-+$/, "") + suffix;
  }
  return candidate;
}
