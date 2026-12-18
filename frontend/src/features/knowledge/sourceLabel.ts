import type { SourceLocation } from "../../api/knowledgePreview";

export function sourceLabel(location: SourceLocation): string {
  if (location.kind === "markdown") {
    return location.start_line === location.end_line
      ? `Line ${location.start_line}`
      : `Lines ${location.start_line}–${location.end_line}`;
  }
  if (location.pages.length) {
    return `${location.pages.length === 1 ? "Page" : "Pages"} ${location.pages.join(", ")}`;
  }
  return `HTML element ${location.item_ref}`;
}
