import { z } from "zod";

export class ApiError extends Error {
  constructor(
    public readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

/** Fetch a JSON endpoint on the backend (proxied via /api) and validate it with a Zod schema. */
export async function apiGet<T>(
  path: string,
  schema: z.ZodType<T>,
  { acceptStatuses = [] }: { acceptStatuses?: number[] } = {},
): Promise<T> {
  const res = await fetch(`/api/v1${path}`, { credentials: "include" });
  if (!res.ok && !acceptStatuses.includes(res.status)) {
    throw new ApiError(res.status, `Request failed (${res.status})`);
  }
  return schema.parse(await res.json());
}
