import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";

import { apiGet, apiRequest, apiUpload, noContent } from "@/lib/api";

const document = z.object({
  id: z.string(),
  filename: z.string(),
  mime_type: z.string(),
  size_bytes: z.number(),
  status: z.string(),
  error: z.string().nullable(),
  chunk_count: z.number(),
  created_at: z.string(),
});
export type KnowledgeDocument = z.infer<typeof document>;

const knowledge = z.object({ embeddings_configured: z.boolean(), documents: z.array(document) });
const hits = z.array(z.object({ filename: z.string(), content: z.string(), score: z.number() }));

const key = ["knowledge"];

export function useKnowledge() {
  return useQuery({
    queryKey: key,
    queryFn: () => apiGet("/knowledge", knowledge),
    // Poll while documents are being indexed in the background.
    refetchInterval: (q) =>
      q.state.data?.documents.some((d) => d.status === "pending" || d.status === "processing") ? 2000 : false,
  });
}

function useInvalidate() {
  const qc = useQueryClient();
  return () => qc.invalidateQueries({ queryKey: key });
}

export function useUpload() {
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: (file: File) => {
      const form = new FormData();
      form.append("file", file);
      return apiUpload("/knowledge/documents", form, document);
    },
    onSuccess: invalidate,
  });
}

export function useReindex() {
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: (id: string) => apiRequest(`/knowledge/documents/${id}/reindex`, document, { method: "POST" }),
    onSuccess: invalidate,
  });
}

export function useDeleteDocument() {
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: (id: string) => apiRequest(`/knowledge/documents/${id}`, noContent, { method: "DELETE" }),
    onSuccess: invalidate,
  });
}

export function useSearch() {
  return useMutation({
    mutationFn: (query: string) => apiRequest("/knowledge/search", hits, { method: "POST", body: { query } }),
  });
}
