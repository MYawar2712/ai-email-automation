import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";

import { apiGet, apiRequest } from "@/lib/api";

const field = z.object({
  path: z.string(),
  label: z.string(),
  value: z.unknown(),
  set: z.boolean(),
  source: z.string().nullable().optional(),
  locked: z.boolean(),
  confidence: z.number().nullable().optional(),
  evidence: z.number().nullable().optional(),
  from_ai_settings: z.boolean(),
});
export type ProfileField = z.infer<typeof field>;

const trendPoint = z.object({
  week: z.string(),
  sent: z.number(),
  unedited_share: z.number().nullable(),
  avg_edit_size: z.number().nullable(),
});

const overview = z.object({
  account: z.object({ id: z.string(), email: z.string() }),
  settings: z.object({
    enabled: z.boolean(),
    paused: z.boolean(),
    consent_at: z.string().nullable(),
    status: z.string(),
    status_detail: z.string().nullable(),
    last_built_at: z.string().nullable(),
    lookback_days: z.number(),
    max_backfill: z.number(),
    excluded_domains: z.array(z.string()),
    excluded_contacts: z.array(z.string()),
    excluded_keywords: z.array(z.string()),
    auto_apply_mode: z.string(),
    example_redaction: z.string(),
  }),
  backfill: z
    .object({
      status: z.string(),
      processed: z.number(),
      stored: z.number(),
      skipped: z.number(),
      estimate: z.number(),
      error: z.string().nullable(),
    })
    .nullable(),
  counts: z.object({
    analysed: z.number(),
    learnable: z.number(),
    excluded: z.number(),
    examples: z.number(),
    contacts: z.number(),
  }),
  profile: z.object({ description: z.string(), fields: z.array(field) }),
  contexts: z.array(
    z.object({ key: z.string(), label: z.string(), language: z.string(), emails: z.number(), fields: z.array(field) }),
  ),
  languages: z.array(z.object({ language: z.string(), emails: z.number() })),
  kpis: z.object({
    drafts_sent: z.number(),
    unedited_share: z.number().nullable(),
    rewrite_share: z.number().nullable(),
    regenerated: z.number(),
    trend: z.array(trendPoint),
  }),
});
export type MailPrintOverview = z.infer<typeof overview>;

const suggestion = z.object({
  id: z.string(),
  kind: z.string(),
  title: z.string(),
  rationale: z.string(),
  path: z.string(),
  context_key: z.string(),
  value: z.unknown(),
  previous: z.unknown(),
  risk: z.string(),
  status: z.string(),
  evidence: z.record(z.string(), z.unknown()),
  created_at: z.string(),
  applied_at: z.string().nullable(),
});
export type Suggestion = z.infer<typeof suggestion>;

const contact = z.object({
  id: z.string(),
  email: z.string(),
  display_name: z.string(),
  relationship: z.string(),
  relationship_source: z.string(),
  sent_count: z.number(),
  received_count: z.number(),
  last_contact_at: z.string().nullable(),
});
export type Contact = z.infer<typeof contact>;

const sentEmail = z.object({
  id: z.string(),
  subject: z.string(),
  recipients: z.array(z.string()),
  source: z.string(),
  context_key: z.string(),
  language: z.string(),
  word_count: z.number(),
  eligible: z.boolean(),
  exclusion_reason: z.string().nullable(),
  sent_at: z.string(),
});
export type SentEmail = z.infer<typeof sentEmail>;

const version = z.object({
  context_key: z.string(),
  language: z.string(),
  version: z.number(),
  source: z.string(),
  summary: z.string(),
  changes: z.array(z.record(z.string(), z.unknown())),
  created_at: z.string(),
});
export type ProfileVersion = z.infer<typeof version>;

const quizItem = z.object({
  dimension: z.string(),
  question: z.string(),
  a_label: z.string(),
  b_label: z.string(),
  a: z.string(),
  b: z.string(),
});
export type QuizItem = z.infer<typeof quizItem>;

const ok = z.record(z.string(), z.unknown());
const key = ["mailprint"];
const BUSY = new Set(["scanning", "building"]);

export function useMailPrint() {
  return useQuery({
    queryKey: key,
    queryFn: () => apiGet("/mailprint", overview),
    // Poll while reading sent mail or building the profile.
    refetchInterval: (q) => (q.state.data && BUSY.has(q.state.data.settings.status) ? 2500 : false),
  });
}

export function useSuggestions(enabled: boolean) {
  return useQuery({
    queryKey: [...key, "suggestions"],
    queryFn: () => apiGet("/mailprint/suggestions", z.array(suggestion)),
    enabled,
  });
}

export function useContacts(enabled: boolean) {
  return useQuery({
    queryKey: [...key, "contacts"],
    queryFn: () => apiGet("/mailprint/contacts", z.array(contact)),
    enabled,
  });
}

export function useLearnedEmails(enabled: boolean) {
  return useQuery({
    queryKey: [...key, "emails"],
    queryFn: () => apiGet("/mailprint/emails", z.array(sentEmail)),
    enabled,
  });
}

export function useVersions(enabled: boolean) {
  return useQuery({
    queryKey: [...key, "versions"],
    queryFn: () => apiGet("/mailprint/versions", z.array(version)),
    enabled,
  });
}

export function useQuiz(enabled: boolean) {
  return useQuery({
    queryKey: [...key, "quiz"],
    queryFn: () => apiGet("/mailprint/calibration", z.array(quizItem)),
    enabled,
    staleTime: Infinity,
  });
}

function useAction<V>(fn: (v: V) => Promise<unknown>) {
  const qc = useQueryClient();
  return useMutation({ mutationFn: fn, onSuccess: () => qc.invalidateQueries({ queryKey: key }) });
}

const post = (path: string, body?: unknown) => apiRequest(path, ok, { method: "POST", body });

export const useEnable = () => useAction((s: Record<string, unknown>) => post("/mailprint/enable", { consent: true, ...s }));
export const useDisable = () => useAction(() => post("/mailprint/disable"));
export const useRescan = () => useAction(() => post("/mailprint/rescan"));
export const useRebuild = () => useAction(() => post("/mailprint/rebuild"));
export const useReset = () => useAction(() => post("/mailprint/reset"));
export const useManageAll = () => useAction(() => post("/mailprint/profile/manage-all"));
export const useUpdateSettings = () =>
  useAction((s: Record<string, unknown>) => apiRequest("/mailprint/settings", ok, { method: "PATCH", body: s }));
export const useSetField = () =>
  useAction(({ path, value, context_key = "base" }: { path: string; value: unknown; context_key?: string }) =>
    apiRequest(`/mailprint/profile/fields/${path}`, ok, { method: "PUT", body: { value, context_key } }),
  );
export const useLockField = () =>
  useAction(({ path, locked, context_key = "base" }: { path: string; locked: boolean; context_key?: string }) =>
    post(`/mailprint/profile/fields/${path}/lock`, { locked, context_key }),
  );
export const useRestore = () =>
  useAction((v: { version: number; context_key: string; language: string }) =>
    post(`/mailprint/versions/${v.version}/restore`, { context_key: v.context_key, language: v.language }),
  );
export const useSuggestionAction = () =>
  useAction(({ id, action }: { id: string; action: "apply" | "dismiss" | "revert" }) =>
    post(`/mailprint/suggestions/${id}/${action}`),
  );
export const useSubmitQuiz = () =>
  useAction((answers: Record<string, "a" | "b" | "either">) => post("/mailprint/calibration", { answers }));
export const useAddSamples = () => useAction((samples: string[]) => post("/mailprint/samples", { samples }));
export const useSetRelationship = () =>
  useAction(({ id, relationship }: { id: string; relationship: string }) =>
    apiRequest(`/mailprint/contacts/${id}`, ok, { method: "PUT", body: { relationship } }),
  );
export const useExcludeEmail = () => useAction((id: string) => post(`/mailprint/emails/${id}/exclude`));
