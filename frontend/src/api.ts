import { currentUser } from "./auth";
import { config } from "./config";
import { mockApi } from "./mock";

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

/** Calls the HTTP API with the Cognito ID token (it carries desk, camp and groups). */
export async function api<T>(method: string, path: string, body?: unknown, auth = true): Promise<T> {
  const user = auth ? await currentUser() : null;
  if (auth && !user) throw new ApiError(401, "Please sign in again");
  if (config.mock) return mockApi<T>(method, path, body, user);
  const r = await fetch(config.apiUrl + path, {
    method,
    headers: { "content-type": "application/json", ...(user ? { authorization: `Bearer ${user.idToken}` } : {}) },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new ApiError(r.status, (data as { error?: string; reason?: string }).error ?? (data as { reason?: string }).reason ?? r.statusText);
  return data as T;
}

/** PUT a blob to a presigned S3 URL. Content-Type must match what the URL was signed with. */
export async function upload(url: string, blob: Blob, contentType: string): Promise<void> {
  if (config.mock) return;
  const r = await fetch(url, { method: "PUT", body: blob, headers: { "content-type": contentType } });
  if (!r.ok) throw new ApiError(r.status, "upload failed; check the connection and retry");
}
