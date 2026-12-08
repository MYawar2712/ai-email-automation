import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";

import { apiGet, apiRequest, noContent } from "@/lib/api";

const account = z.object({
  id: z.string(),
  provider: z.string(),
  email_address: z.string(),
  status: z.string(),
  last_synced_at: z.string().nullable(),
  watch_expires_at: z.string().nullable(),
  last_error: z.string().nullable(),
  created_at: z.string(),
});
export type EmailAccount = z.infer<typeof account>;

const integrations = z.object({
  gmail_configured: z.boolean(),
  push_configured: z.boolean(),
  accounts: z.array(account),
});

const key = ["integrations"];

export function useIntegrations() {
  return useQuery({ queryKey: key, queryFn: () => apiGet("/integrations", integrations), refetchInterval: 30_000 });
}

export function useConnectGmail() {
  return useMutation({
    mutationFn: () =>
      apiRequest("/integrations/gmail/connect", z.object({ authorization_url: z.string() }), { method: "POST" }),
    onSuccess: ({ authorization_url }) => {
      window.location.assign(authorization_url);
    },
  });
}

export function useSyncNow() {
  return useMutation({
    mutationFn: (id: string) => apiRequest(`/integrations/accounts/${id}/sync`, z.unknown(), { method: "POST" }),
  });
}

export function useDisconnect() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => apiRequest(`/integrations/accounts/${id}`, noContent, { method: "DELETE" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: key }),
  });
}
