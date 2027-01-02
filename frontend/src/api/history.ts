import { z } from "zod";
import { ApiError, readJson, fetchApi } from "./client";
import { reportSchema, requestSchema, timestamp, identifier, reportText } from "./contracts";
import { sourceLocationSchema } from "./knowledgePreview";
import { llmUsageSchema } from "./llmUsage";

const analysisStatus = z.enum(["not_requested", "skipped", "completed", "failed"]);
export const storedInvestigationSchema = z.strictObject({
  id: z.uuid(),
  created_at: timestamp,
  schema_version: z.literal(1),
  duration_ms: z.number().int().nonnegative(),
  configured_model: z.string().nullable(),
  prompt_sha256: z
    .string()
    .regex(/^[a-f0-9]{64}$/)
    .nullable(),
  request: requestSchema,
  report: reportSchema,
});
const summarySchema = z.strictObject({
  id: z.uuid(),
  created_at: timestamp,
  service: identifier,
  environment: identifier,
  duration_ms: z.number().int().nonnegative(),
  configured_model: z.string().nullable(),
  analysis_status: analysisStatus,
  summary: reportText,
});
export const historyPageSchema = z.strictObject({
  items: z.array(summarySchema).max(100),
  next_cursor: z.string().min(1).max(512).nullable(),
});
export type StoredInvestigation = z.infer<typeof storedInvestigationSchema>;
export type HistoryPage = z.infer<typeof historyPageSchema>;

const applicableKnowledgeSchema = z
  .array(
    z.strictObject({
      id: identifier,
      title: z.string().min(1).max(200),
      version: z.number().int().positive(),
    }),
  )
  .max(100);
const errorDetailSchema = z.object({ detail: z.string() });
const knowledgePassageId = z.string().regex(/^chunk-[a-f0-9]{64}$/);
const knowledgePassageSourceSchema = z.strictObject({
  id: knowledgePassageId,
  document_id: identifier,
  title: z.string().min(1).max(200),
  version: z.number().int().positive(),
  section: z.string().min(1).max(1000),
  location: sourceLocationSchema,
});
const knowledgePassageSchema = knowledgePassageSourceSchema.extend({
  content: z.string().min(1).max(6000),
});
const knowledgePassagesSchema = z.array(knowledgePassageSchema).max(20);
export type KnowledgePassage = z.infer<typeof knowledgePassageSchema>;
const knowledgeRecommendationsSchema = z.strictObject({
  checks: z
    .array(
      z.strictObject({
        action: reportText,
        reason: reportText,
        evidence_ids: z.array(identifier).max(10),
        knowledge_ids: z.array(knowledgePassageId).min(1).max(5),
      }),
    )
    .max(5),
  limitations: z.array(reportText).max(5),
});
export type KnowledgeRecommendations = z.infer<typeof knowledgeRecommendationsSchema>;
const savedKnowledgeChecksSchema = z.strictObject({
  schema_version: z.literal(1),
  generated_at: timestamp,
  configured_model: z.string().min(1),
  recommendations: knowledgeRecommendationsSchema,
  passages: knowledgePassagesSchema,
  generation_usage: llmUsageSchema.optional(),
  input_passages: z.array(knowledgePassageSourceSchema).min(1).max(20).optional(),
});
export type SavedKnowledgeChecks = z.infer<typeof savedKnowledgeChecksSchema>;

export async function getSavedKnowledgeChecks(id: string, signal: AbortSignal) {
  const response = await requestHistoryResponse(
    `/api/investigations/${encodeURIComponent(id)}/knowledge-checks`,
    signal,
    "Could not load saved suggested checks.",
  );
  return {
    snapshot: await parseHistoryResponse(response, savedKnowledgeChecksSchema.nullable()),
    etag: response.headers.get("ETag"),
    generationStatus:
      response.headers.get("X-Knowledge-Generation-Status") ??
      (response.headers.get("X-Knowledge-Generation-In-Progress") === "true" ? "running" : "idle"),
  };
}

async function requestHistory<T>(
  path: string,
  schema: z.ZodType<T>,
  signal: AbortSignal,
  errorMessage?: string,
  options?: RequestInit,
): Promise<T> {
  const response = await requestHistoryResponse(path, signal, errorMessage, options);
  return parseHistoryResponse(response, schema);
}

async function requestHistoryResponse(
  path: string,
  signal: AbortSignal,
  errorMessage?: string,
  options?: RequestInit,
): Promise<Response> {
  const response = await fetchApi(path, {
    headers: { Accept: "application/json" },
    ...options,
    signal,
  });
  if (!response.ok) {
    if (errorMessage) {
      const body = await readJson(response).catch(() => null);
      const detail = errorDetailSchema.safeParse(body);
      throw new ApiError(detail.success ? detail.data.detail : errorMessage, response.status);
    }
    const message =
      response.status === 503
        ? "History is unavailable. Check that PostgreSQL storage is configured and running."
        : response.status === 404
          ? "This saved investigation was not found."
          : response.status === 422
            ? "The history filters or page link are invalid. Reset the filters and try again."
            : `Could not load saved investigations (HTTP ${response.status}).`;
    throw new ApiError(message, response.status);
  }
  return response;
}

async function parseHistoryResponse<T>(response: Response, schema: z.ZodType<T>): Promise<T> {
  const parsed = schema.safeParse(await readJson(response));
  if (!parsed.success)
    throw new ApiError("The API returned invalid saved investigation data.", response.status);
  return parsed.data;
}

export function listInvestigations(query: string, signal: AbortSignal): Promise<HistoryPage> {
  return requestHistory(
    `/api/investigations${query ? `?${query}` : ""}`,
    historyPageSchema,
    signal,
  );
}

export function getInvestigation(id: string, signal: AbortSignal): Promise<StoredInvestigation> {
  if (!z.uuid().safeParse(id).success) {
    return Promise.reject(new ApiError("This saved investigation link is invalid.", 422));
  }
  return requestHistory(`/api/investigations/${id}`, storedInvestigationSchema, signal);
}

export function getInvestigationKnowledge(id: string, signal: AbortSignal) {
  return requestHistory(
    `/api/investigations/${encodeURIComponent(id)}/knowledge-documents`,
    applicableKnowledgeSchema,
    signal,
    "Could not check applicable knowledge.",
  );
}

function knowledgePost(body: object, etag: string | null = null): RequestInit {
  return {
    method: "POST",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      "X-Requested-With": "XMLHttpRequest",
      ...(etag !== null && { "If-Match": etag }),
    },
    body: JSON.stringify(body),
  };
}

export function searchInvestigationKnowledge(id: string, query: string, signal: AbortSignal) {
  return requestHistory(
    `/api/investigations/${encodeURIComponent(id)}/knowledge-passages/search`,
    knowledgePassagesSchema,
    signal,
    "Could not search knowledge passages.",
    knowledgePost({ query }),
  );
}

export async function generateInvestigationKnowledgeChecks(
  id: string,
  passageIds: string[],
  signal: AbortSignal,
  etag: string | null = null,
): Promise<KnowledgeRecommendations> {
  const result = await requestHistory(
    `/api/investigations/${encodeURIComponent(id)}/knowledge-checks`,
    knowledgeRecommendationsSchema,
    signal,
    "Could not generate suggested checks.",
    knowledgePost({ passage_ids: passageIds }, etag),
  );
  const available = new Set(passageIds);
  if (result.checks.some((check) => check.knowledge_ids.some((id) => !available.has(id)))) {
    throw new ApiError("The API returned a citation outside the search results.");
  }
  return result;
}
