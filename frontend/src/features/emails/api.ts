import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";

import { apiGet, apiRequest, noContent } from "@/lib/api";

const address = z.object({ name: z.string(), email: z.string() });

export const emailSummary = z.object({
  id: z.string(),
  sender_name: z.string(),
  sender_email: z.string(),
  subject: z.string(),
  received_at: z.string(),
  status: z.string(),
  status_reason: z.string().nullable(),
  category_key: z.string().nullable(),
  priority: z.string().nullable(),
});
export type EmailSummary = z.infer<typeof emailSummary>;

const issue = z.object({ code: z.string(), message: z.string(), blocking: z.boolean() });

export const draftSchema = z.object({
  id: z.string(),
  email_id: z.string(),
  status: z.string(),
  subject: z.string(),
  body: z.string(),
  to_addresses: z.array(address),
  decision: z
    .object({
      action: z.string().optional(),
      escalated: z.boolean().optional(),
      reasons: z.array(z.string()).optional(),
      knowledge_sources: z.array(z.string()).optional(),
      reply_confidence: z.number().optional(),
    })
    .passthrough(),
  validation: z
    .object({
      passed: z.boolean().optional(),
      issues: z.array(issue).optional(),
      manual_check: z.array(issue).optional(),
    })
    .passthrough(),
  missing_information: z.array(z.string()),
  created_by: z.string(),
  edited: z.boolean(),
  scheduled_send_at: z.string().nullable(),
  sent_at: z.string().nullable(),
  last_error: z.string().nullable(),
  created_at: z.string(),
});
export type Draft = z.infer<typeof draftSchema>;

const emailPage = z.object({ items: z.array(emailSummary), total: z.number() });

const emailDetail = emailSummary.extend({
  to_addresses: z.array(address),
  body: z.string().nullable(),
  attachments: z.array(z.object({ filename: z.string(), mime_type: z.string(), size: z.number() })),
  classification: z
    .object({
      category_key: z.string(),
      primary_intent: z.string(),
      priority: z.string(),
      sentiment: z.string(),
      confidence: z.number(),
      requires_reply: z.boolean(),
      needs_human: z.boolean(),
      needs_human_reason: z.string().nullable(),
      language: z.string(),
      injection_score: z.number().nullable(),
    })
    .nullable(),
  drafts: z.array(draftSchema),
  history: z.array(z.object({ action: z.string(), note: z.string().nullable(), created_at: z.string() })),
  workflow: z
    .object({
      status: z.string(),
      attempts: z.number(),
      steps: z.array(z.object({ step: z.string(), at: z.string() }).passthrough()),
      last_error: z.string().nullable(),
    })
    .nullable(),
});
export type EmailDetail = z.infer<typeof emailDetail>;

const queueItem = z.object({ draft: draftSchema, email: emailSummary });
export type QueueItem = z.infer<typeof queueItem>;

const statsSchema = z.object({
  received_7d: z.number(),
  replied_7d: z.number(),
  auto_sent_7d: z.number(),
  awaiting_approval: z.number(),
  scheduled: z.number(),
  failed: z.number(),
  skipped_7d: z.number(),
  by_category_7d: z.record(z.string(), z.number()),
  by_status_7d: z.record(z.string(), z.number()),
});

export type EmailFilters = { status?: string; category?: string; q?: string; offset?: number };

const PAGE_SIZE = 50;
// Emails change in the background (worker), so lists refresh themselves.
const LIVE = 15_000;

export function useEmails(filters: EmailFilters) {
  const params = new URLSearchParams({ limit: String(PAGE_SIZE), offset: String(filters.offset ?? 0) });
  if (filters.status) params.set("status", filters.status);
  if (filters.category) params.set("category", filters.category);
  if (filters.q) params.set("q", filters.q);
  if (filters.status === "skipped") params.set("include_skipped", "true");
  return useQuery({
    queryKey: ["emails", filters],
    queryFn: () => apiGet(`/emails?${params}`, emailPage),
    placeholderData: keepPreviousData,
    refetchInterval: LIVE,
  });
}
export { PAGE_SIZE };

export function useEmail(id: string) {
  return useQuery({
    queryKey: ["email", id],
    queryFn: () => apiGet(`/emails/${id}`, emailDetail),
    refetchInterval: (q) => (["received", "processing", "scheduled"].includes(q.state.data?.status ?? "") ? 3000 : false),
  });
}

export function useApprovals() {
  return useQuery({ queryKey: ["approvals"], queryFn: () => apiGet("/approvals", z.array(queueItem)), refetchInterval: LIVE });
}

export function useStats() {
  return useQuery({ queryKey: ["stats"], queryFn: () => apiGet("/stats", statsSchema), refetchInterval: 30_000 });
}

function useInvalidateEmails() {
  const qc = useQueryClient();
  return () =>
    Promise.all(
      [["emails"], ["email"], ["approvals"], ["stats"]].map((queryKey) => qc.invalidateQueries({ queryKey })),
    );
}

export function useApprove() {
  const invalidate = useInvalidateEmails();
  return useMutation({
    mutationFn: ({ id, subject, body }: { id: string; subject?: string; body?: string }) =>
      apiRequest(`/drafts/${id}/approve`, z.object({ message: z.string() }), {
        method: "POST",
        body: { subject, body },
      }),
    onSettled: invalidate,
  });
}

export function useSaveDraft() {
  const invalidate = useInvalidateEmails();
  return useMutation({
    mutationFn: ({ id, subject, body }: { id: string; subject: string; body: string }) =>
      apiRequest(`/drafts/${id}`, draftSchema, { method: "PUT", body: { subject, body } }),
    onSuccess: invalidate,
  });
}

export function useReject() {
  const invalidate = useInvalidateEmails();
  return useMutation({
    mutationFn: ({ id, note }: { id: string; note?: string }) =>
      apiRequest(`/drafts/${id}/reject`, noContent, { method: "POST", body: { note: note || null } }),
    onSuccess: invalidate,
  });
}

export function useCancelScheduled() {
  const invalidate = useInvalidateEmails();
  return useMutation({
    mutationFn: (id: string) => apiRequest(`/drafts/${id}/cancel`, noContent, { method: "POST" }),
    onSettled: invalidate,
  });
}

export function useRegenerate() {
  const invalidate = useInvalidateEmails();
  return useMutation({
    mutationFn: ({ id, guidance }: { id: string; guidance: string }) =>
      apiRequest(`/drafts/${id}/regenerate`, draftSchema, { method: "POST", body: { guidance: guidance || null } }),
    onSuccess: invalidate,
  });
}

export function useReprocess() {
  const invalidate = useInvalidateEmails();
  return useMutation({
    mutationFn: (id: string) => apiRequest(`/emails/${id}/reprocess`, z.unknown(), { method: "POST" }),
    onSuccess: invalidate,
  });
}
