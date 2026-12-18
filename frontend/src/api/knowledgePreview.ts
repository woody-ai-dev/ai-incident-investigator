import { z } from "zod";
import { documentSchema, documentTypes, requestKnowledge } from "./knowledge";

const sha256 = z.string().regex(/^[0-9a-f]{64}$/);
const reviewerName = z.string().min(1).max(200);
const draftReviewSchema = z.strictObject({
  ...documentSchema.pick({ service: true, environment: true }).shape,
  fingerprint: sha256,
  document_type: z.enum(documentTypes),
  owner: reviewerName,
  applicability: z
    .array(
      z.discriminatedUnion("kind", [
        z.strictObject({ kind: z.literal("log_prefix"), prefix: z.string() }),
        z.strictObject({ kind: z.literal("metric"), evidence_id: z.string() }),
        z.strictObject({ kind: z.literal("collection_gap") }),
      ]),
    )
    .nullable(),
  instruction_conditions: z
    .array(
      z.strictObject({
        prefix: z.string(),
        statuses: z.array(z.string()),
        allow_evidence_ids: z.boolean().default(true),
      }),
    )
    .nullable(),
});

export const sourceLocationSchema = z.discriminatedUnion("kind", [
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
export type SourceLocation = z.infer<typeof sourceLocationSchema>;
const previewSchema = z.strictObject({
  ...documentSchema.pick({ id: true, title: true, version: true, format: true, status: true })
    .shape,
  source_sha256: sha256,
  reviewed_by: reviewerName.nullable(),
  review: draftReviewSchema.nullable(),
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
export type DraftReview = z.infer<typeof draftReviewSchema>;

export function readDocumentPreview(
  id: string,
  page: number,
  fingerprint: string | undefined,
  signal: AbortSignal,
): Promise<DocumentPreview> {
  const query = new URLSearchParams({ page: String(page) });
  if (fingerprint) query.set("review_fingerprint", fingerprint);
  return requestKnowledge(`/documents/${encodeURIComponent(id)}/preview?${query}`, previewSchema, {
    headers: { Accept: "application/json" },
    signal,
  });
}

const approvalSchema = z.strictObject({
  ...documentSchema.pick({ id: true, title: true }).shape,
  status: z.literal("approved"),
  reviewed_by: reviewerName,
});

export type DraftApproval = z.infer<typeof approvalSchema>;

export function approveDraft(id: string, fingerprint: string, reviewer: string) {
  return requestKnowledge(`/documents/${encodeURIComponent(id)}/approval`, approvalSchema, {
    method: "POST",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      "X-Requested-With": "XMLHttpRequest",
    },
    body: JSON.stringify({ review_fingerprint: fingerprint, reviewed_by: reviewer }),
    signal: AbortSignal.timeout(30_000),
  });
}
