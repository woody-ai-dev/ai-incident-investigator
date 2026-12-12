import { z } from "zod";
import { documentSchema, requestKnowledge } from "./knowledge";

const sourceLocationSchema = z.discriminatedUnion("kind", [
  z.strictObject({
    kind: z.literal("markdown"),
    start_line: z.number().int().positive(),
    end_line: z.number().int().positive(),
  }),
  z.strictObject({
    kind: z.literal("docling"),
    item_ref: z.string(),
    pages: z.array(z.number().int().positive()),
  }),
]);
const previewSchema = z.strictObject({
  ...documentSchema.pick({ id: true, title: true, version: true, format: true, status: true })
    .shape,
  source_sha256: z.string().regex(/^[0-9a-f]{64}$/),
  notes: z.array(z.string()),
  page: z.number().int().positive(),
  page_count: z.number().int().positive(),
  chunk_count: z.number().int().positive(),
  chunks: z.array(
    z.strictObject({
      ordinal: z.number().int().nonnegative(),
      section: z.string(),
      content: z.string(),
      location: sourceLocationSchema,
    }),
  ),
});

export type DocumentPreview = z.infer<typeof previewSchema>;

export function readDocumentPreview(
  id: string,
  page: number,
  signal: AbortSignal,
): Promise<DocumentPreview> {
  const query = new URLSearchParams({ page: String(page) });
  return requestKnowledge(`/documents/${encodeURIComponent(id)}/preview?${query}`, previewSchema, {
    headers: { Accept: "application/json" },
    signal,
  });
}
