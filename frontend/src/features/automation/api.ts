import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";

import { apiGet, apiRequest } from "@/lib/api";

export const ACTIONS = [
  ["require_approval", "Ask me first"],
  ["auto_send", "Send automatically"],
  ["draft", "Save as Gmail draft"],
  ["ignore", "Don't reply"],
] as const;

const settings = z.object({
  processing_paused: z.boolean(),
  auto_send_enabled: z.boolean(),
  daily_send_cap: z.number(),
  thread_cooldown_hours: z.number(),
  send_delay_seconds: z.number(),
  min_auto_send_confidence: z.number(),
  max_injection_score: z.number(),
});
export type AutomationSettings = z.infer<typeof settings>;

const rule = z.object({
  category_key: z.string(),
  category_name: z.string(),
  enabled: z.boolean(),
  action: z.string(),
  auto_send_allowed: z.boolean(),
});
export type CategoryRule = z.infer<typeof rule>;

const automation = z.object({ settings, rules: z.array(rule) });
export type Automation = z.infer<typeof automation>;

const auditPage = z.object({
  items: z.array(
    z.object({
      id: z.string(),
      actor: z.string(),
      action: z.string(),
      entity_type: z.string().nullable(),
      details: z.record(z.string(), z.unknown()),
      created_at: z.string(),
    }),
  ),
  total: z.number(),
});

const key = ["automation"];

export function useAutomation() {
  return useQuery({ queryKey: key, queryFn: () => apiGet("/automation", automation) });
}

export function useSaveAutomation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (data: Automation) =>
      apiRequest("/automation", automation, {
        method: "PUT",
        body: {
          settings: data.settings,
          rules: data.rules.map((r) => ({ category_key: r.category_key, action: r.action })),
        },
      }),
    onSuccess: (data) => {
      qc.setQueryData(key, data);
      void qc.invalidateQueries({ queryKey: ["audit"] });
    },
  });
}

export function useAuditLog() {
  return useQuery({ queryKey: ["audit"], queryFn: () => apiGet("/audit-logs?limit=30", auditPage) });
}
