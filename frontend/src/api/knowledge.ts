import { z } from "zod";
import { ApiError, fetchApi, readJson } from "./client";
import { identifier } from "./contracts";

const folderSchema = z.strictObject({
  id: z.uuid(),
  name: z.string().min(1).max(100),
});
export const documentSchema = z.strictObject({
  id: identifier,
  title: z.string().min(1).max(200),
  format: z.enum(["md", "html", "pdf"]),
  version: z.number().int().positive(),
  service: identifier,
  environment: identifier,
  status: z.enum(["draft", "approved"]),
  folder_id: z.uuid().nullable(),
});
const librarySchema = z.strictObject({
  folders: z.array(folderSchema).max(100),
  documents: z.array(documentSchema).max(100),
});
const detailSchema = z.object({ detail: z.string() });

export type Library = z.infer<typeof librarySchema>;
export type LibraryDocument = z.infer<typeof documentSchema>;
export type Folder = z.infer<typeof folderSchema>;
export const documentTypes = [
  "runbook",
  "architecture",
  "configuration",
  "deployment",
  "postmortem",
] as const;
export type DraftUploadFields = {
  id: string;
  title: string;
  document_type: string;
  service: string;
  environment: string;
  owner: string;
};

async function libraryResponse(path: string, options: RequestInit): Promise<Response> {
  const response = await fetchApi(`/api/knowledge${path}`, options);
  if (!response.ok) {
    const body = await readJson(response).catch(() => undefined);
    const error = detailSchema.safeParse(body);
    throw new ApiError(
      error.success
        ? error.data.detail
        : `Knowledge library request failed (HTTP ${response.status}).`,
      response.status,
    );
  }
  return response;
}

export async function requestKnowledge<T>(
  path: string,
  schema: z.ZodType<T>,
  options: RequestInit,
): Promise<T> {
  const response = await libraryResponse(path, options);
  const result = schema.safeParse(await readJson(response));
  if (!result.success) {
    throw new ApiError("The API returned invalid knowledge library data.", response.status);
  }
  return result.data;
}

export function readLibrary(signal: AbortSignal): Promise<Library> {
  return requestKnowledge("/library", librarySchema, {
    headers: { Accept: "application/json" },
    signal,
  });
}

const jsonHeaders = { Accept: "application/json", "Content-Type": "application/json" };

export function createFolder(name: string) {
  return requestKnowledge("/folders", folderSchema, {
    method: "POST",
    headers: jsonHeaders,
    body: JSON.stringify({ name }),
  });
}

export async function deleteFolder(id: string): Promise<void> {
  await libraryResponse(`/folders/${encodeURIComponent(id)}`, { method: "DELETE" });
}

export function uploadDraft(file: File, metadata: DraftUploadFields) {
  const body = new FormData();
  body.set("file", file);
  body.set("metadata", JSON.stringify(metadata));
  return requestKnowledge("/drafts", documentSchema, {
    method: "POST",
    headers: { Accept: "application/json", "X-Requested-With": "XMLHttpRequest" },
    body,
  });
}

export function setDocumentFolder(id: string, folderId: string | null) {
  return requestKnowledge(`/documents/${encodeURIComponent(id)}/folder`, documentSchema, {
    method: "PUT",
    headers: jsonHeaders,
    body: JSON.stringify({ folder_id: folderId }),
  });
}
