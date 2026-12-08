import { z } from "zod";

/** Error returned by the backend, with a message that is safe to show to the user. */
export class ApiError extends Error {
  constructor(
    public readonly status: number,
    message: string,
    public readonly code?: string,
  ) {
    super(message);
  }
}

const appErrorSchema = z.object({ error: z.object({ code: z.string(), message: z.string() }) });
const validationErrorSchema = z.object({
  detail: z.array(z.object({ loc: z.array(z.union([z.string(), z.number()])), msg: z.string() })),
});

async function toApiError(res: Response): Promise<ApiError> {
  const body: unknown = await res.json().catch(() => null);
  const appError = appErrorSchema.safeParse(body);
  if (appError.success) {
    return new ApiError(res.status, appError.data.error.message, appError.data.error.code);
  }
  const validation = validationErrorSchema.safeParse(body);
  if (validation.success) {
    const first = validation.data.detail[0];
    const field = first?.loc.at(-1);
    return new ApiError(res.status, field ? `${field}: ${first.msg}` : "Invalid input.");
  }
  return new ApiError(res.status, `Request failed (${res.status}).`);
}

// One shared in-flight refresh, so parallel 401s trigger a single refresh call.
let refreshing: Promise<boolean> | null = null;

function refreshSession(): Promise<boolean> {
  refreshing ??= fetch("/api/v1/auth/refresh", { method: "POST", credentials: "include" })
    .then((r) => r.ok)
    .catch(() => false)
    .finally(() => {
      refreshing = null;
    });
  return refreshing;
}

type RequestOptions = {
  method?: "GET" | "POST" | "PATCH" | "PUT" | "DELETE";
  body?: unknown;
  /** Non-2xx statuses that still carry a body matching the schema (e.g. 503 health). */
  acceptStatuses?: number[];
  /** Set false for auth endpoints themselves, to avoid refresh loops. */
  retryOnUnauthorized?: boolean;
};

async function send(path: string, opts: RequestOptions): Promise<Response> {
  return fetch(`/api/v1${path}`, {
    method: opts.method ?? "GET",
    credentials: "include",
    headers: opts.body === undefined ? undefined : { "Content-Type": "application/json" },
    body: opts.body === undefined ? undefined : JSON.stringify(opts.body),
  });
}

export async function apiRequest<T>(
  path: string,
  schema: z.ZodType<T>,
  opts: RequestOptions = {},
): Promise<T> {
  let res = await send(path, opts);
  if (res.status === 401 && opts.retryOnUnauthorized !== false && (await refreshSession())) {
    res = await send(path, opts);
  }
  if (!res.ok && !(opts.acceptStatuses ?? []).includes(res.status)) {
    throw await toApiError(res);
  }
  if (res.status === 204) {
    return schema.parse(undefined);
  }
  return schema.parse(await res.json());
}

export function apiGet<T>(
  path: string,
  schema: z.ZodType<T>,
  opts: Omit<RequestOptions, "method" | "body"> = {},
): Promise<T> {
  return apiRequest(path, schema, { ...opts, method: "GET" });
}

export const noContent = z.undefined();

/** multipart/form-data upload (the browser sets the boundary header itself). */
export async function apiUpload<T>(path: string, form: FormData, schema: z.ZodType<T>): Promise<T> {
  const post = () => fetch(`/api/v1${path}`, { method: "POST", credentials: "include", body: form });
  let res = await post();
  if (res.status === 401 && (await refreshSession())) {
    res = await post();
  }
  if (!res.ok) {
    throw await toApiError(res);
  }
  return schema.parse(await res.json());
}

/** User-facing message for any error thrown by the API helpers. */
export function errorMessage(error: unknown, fallback = "Something went wrong."): string {
  return error instanceof ApiError ? error.message : fallback;
}
