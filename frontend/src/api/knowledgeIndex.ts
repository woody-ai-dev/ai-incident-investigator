import { z } from "zod";
import { identifier } from "./contracts";
import { requestKnowledge } from "./knowledge";

const indexStatusSchema = z.strictObject({
  schema_version: z.literal(1),
  mode: z.literal("approved"),
  status: z.enum(["empty", "missing", "incompatible", "incomplete", "ready"]),
  collection: z.string().nullable(),
  chunk_count: z.number().int().nonnegative(),
  indexed_point_count: z.number().int().nonnegative().nullable(),
  documents: z.array(
    z.strictObject({
      id: identifier,
      version: z.number().int().positive(),
      review_status: z.literal("approved"),
      source_sha256: z.string().regex(/^[0-9a-f]{64}$/),
    }),
  ),
});

export type IndexStatus = z.infer<typeof indexStatusSchema>;

export function readIndexStatus(signal: AbortSignal): Promise<IndexStatus> {
  return requestKnowledge("/index-status", indexStatusSchema, {
    headers: { Accept: "application/json" },
    signal,
  });
}
