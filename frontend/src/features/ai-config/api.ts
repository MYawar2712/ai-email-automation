import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";

import { apiGet, apiRequest, noContent } from "@/lib/api";

export const TONES = [
  ["formal", "Formal"],
  ["professional", "Professional"],
  ["friendly_professional", "Friendly professional"],
  ["informal", "Informal"],
  ["empathetic", "Empathetic"],
  ["technical", "Technical"],
  ["persuasive", "Persuasive"],
] as const;
export const LENGTHS = [
  ["short", "Short"],
  ["medium", "Medium"],
  ["detailed", "Detailed"],
] as const;
export const RULE_KINDS = [
  ["always", "Always"],
  ["never", "Never"],
  ["prefer", "Prefer"],
] as const;

const tone = z.enum(TONES.map(([v]) => v) as [string, ...string[]]);
const length = z.enum(LENGTHS.map(([v]) => v) as [string, ...string[]]);

export const aiConfigSchema = z.object({
  company: z.object({
    company_name: z.string().max(200),
    industry: z.string().max(200),
    business_type: z.string().max(200),
    description: z.string().max(5000),
    target_audience: z.string().max(2000),
    website: z.string().max(200),
  }),
  products: z.array(
    z.object({
      id: z.string(),
      name: z.string().trim().min(1, "Name is required").max(200),
      description: z.string().max(2000),
    }),
  ),
  communication: z.object({
    tone,
    response_length: length,
    greeting: z.string().max(200),
    sign_off: z.string().max(200),
    signature: z.string().max(2000),
    avoid_jargon: z.boolean(),
    use_emojis: z.boolean(),
    language_mode: z.enum(["match_sender", "fixed"]),
    fixed_language: z.string().max(200),
  }),
  categories: z.array(
    z.object({
      key: z.string(),
      name: z.string().trim().min(1).max(100),
      description: z.string().max(2000),
      is_default: z.boolean(),
      enabled: z.boolean(),
      tone_override: tone.nullable(),
      length_override: length.nullable(),
      instructions: z.string().max(2000),
    }),
  ),
  rules: z.array(
    z.object({
      id: z.string(),
      kind: z.enum(["always", "never", "prefer"]),
      text: z.string().trim().min(1, "Rule text is required").max(1000),
      category_key: z.string().nullable(),
    }),
  ),
  blocked_phrases: z.array(z.string().trim().min(1).max(200)),
  instructions: z.array(z.string().trim().min(1).max(2000)),
});
export type AiConfig = z.infer<typeof aiConfigSchema>;

const changeSchema = z.object({
  path: z.string(),
  kind: z.string(),
  before: z.unknown().optional(),
  after: z.unknown().optional(),
});
export type Change = z.infer<typeof changeSchema>;

const configOut = z.object({ version: z.number(), config: aiConfigSchema });
const saveResult = z.object({
  version: z.number(),
  changes: z.array(changeSchema),
  config: aiConfigSchema,
});

const operationSchema = z.object({
  op: z.string(),
  field: z.string().nullable(),
  value: z.string().nullable(),
  target: z.string().nullable(),
  rule_kind: z.string().nullable(),
  category_key: z.string().nullable(),
  name: z.string().nullable(),
  description: z.string().nullable(),
  summary: z.string(),
});
export const proposalSchema = z.object({
  id: z.string(),
  status: z.string(),
  input_text: z.string(),
  base_version: z.number(),
  summary: z.string(),
  operations: z.array(
    z.object({ index: z.number(), operation: operationSchema, error: z.string().nullable() }),
  ),
  questions: z.array(z.string()),
  conflicts: z.array(z.string()),
  preview_changes: z.array(changeSchema),
  applied_version: z.number().nullable(),
});
export type Proposal = z.infer<typeof proposalSchema>;

const versionSchema = z.object({
  version: z.number(),
  source: z.string(),
  summary: z.string(),
  created_at: z.string(),
  changes: z.array(changeSchema),
});
export type ConfigVersion = z.infer<typeof versionSchema>;

const previewSchema = z.object({
  classification: z.object({
    primary_intent: z.string(),
    category_key: z.string(),
    priority: z.string(),
    sentiment: z.string(),
    requires_reply: z.boolean(),
    needs_human: z.boolean(),
    needs_human_reason: z.string().nullable(),
    language: z.string(),
    confidence: z.number(),
  }),
  subject: z.string(),
  body: z.string(),
  missing_information: z.array(z.string()),
  blocked_phrases_found: z.array(z.string()),
});
export type Preview = z.infer<typeof previewSchema>;

export const aiConfigKey = ["ai-config"] as const;
export const versionsKey = ["ai-config", "versions"] as const;

export function useAiConfig() {
  return useQuery({ queryKey: aiConfigKey, queryFn: () => apiGet("/ai-config", configOut) });
}

export function useVersions() {
  return useQuery({
    queryKey: versionsKey,
    queryFn: () => apiGet("/ai-config/versions", z.array(versionSchema)),
  });
}

function useInvalidateConfig() {
  const qc = useQueryClient();
  return () => qc.invalidateQueries({ queryKey: aiConfigKey });
}

export function useSaveConfig() {
  const invalidate = useInvalidateConfig();
  return useMutation({
    mutationFn: (data: { base_version: number; config: AiConfig; summary?: string }) =>
      apiRequest("/ai-config", saveResult, { method: "PUT", body: data }),
    onSuccess: invalidate,
  });
}

export function useRestoreVersion() {
  const invalidate = useInvalidateConfig();
  return useMutation({
    mutationFn: (data: { version: number; base_version: number }) =>
      apiRequest(`/ai-config/versions/${data.version}/restore`, saveResult, {
        method: "POST",
        body: { base_version: data.base_version },
      }),
    onSuccess: invalidate,
  });
}

export function useInterpret() {
  return useMutation({
    mutationFn: (text: string) =>
      apiRequest("/ai-config/interpret", proposalSchema, { method: "POST", body: { text } }),
  });
}

export function useApplyProposal() {
  const invalidate = useInvalidateConfig();
  return useMutation({
    mutationFn: (data: { id: string; selected: number[] }) =>
      apiRequest(`/ai-config/proposals/${data.id}/apply`, saveResult, {
        method: "POST",
        body: { selected: data.selected },
      }),
    onSuccess: invalidate,
  });
}

export function useDiscardProposal() {
  return useMutation({
    mutationFn: (id: string) =>
      apiRequest(`/ai-config/proposals/${id}/discard`, noContent, { method: "POST" }),
  });
}

export function usePreview() {
  return useMutation({
    mutationFn: (data: { sender_name: string; subject: string; body: string }) =>
      apiRequest("/ai-config/preview", previewSchema, { method: "POST", body: data }),
  });
}

/** Human-readable label for a config path like "communication.tone". */
export function describePath(path: string): string {
  return path
    .replace(/^communication\./, "Communication › ")
    .replace(/^company\./, "Company › ")
    .replace(/^categories\[(.+?)\]\./, "Category $1 › ")
    .replace(/_/g, " ");
}

export function formatValue(value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "boolean") return value ? "on" : "off";
  return String(value).replace(/_/g, " ");
}
