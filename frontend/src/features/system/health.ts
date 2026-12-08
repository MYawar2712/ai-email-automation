import { useQuery } from "@tanstack/react-query";
import { z } from "zod";

import { apiGet } from "@/lib/api";

export const readinessSchema = z.object({
  status: z.enum(["ok", "degraded"]),
  components: z.record(z.string(), z.object({ ok: z.boolean(), detail: z.string() })),
});

export type Readiness = z.infer<typeof readinessSchema>;

export function useReadiness() {
  return useQuery({
    queryKey: ["system", "readiness"],
    // 503 still carries a valid body describing which component is down.
    queryFn: () => apiGet("/health/ready", readinessSchema, { acceptStatuses: [503] }),
    refetchInterval: 10_000,
  });
}
