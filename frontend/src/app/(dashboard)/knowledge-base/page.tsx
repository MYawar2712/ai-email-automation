"use client";

import { FileText, Upload } from "lucide-react";
import { useRef, useState } from "react";

import { PageHeader } from "@/components/layout/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { useDeleteDocument, useKnowledge, useReindex, useSearch, useUpload } from "@/features/knowledge/api";
import { errorMessage } from "@/lib/api";

const STATUS: Record<string, { label: string; variant: "secondary" | "destructive" | "outline" }> = {
  ready: { label: "Ready", variant: "secondary" },
  pending: { label: "Queued", variant: "outline" },
  processing: { label: "Indexing…", variant: "outline" },
  failed: { label: "Failed", variant: "destructive" },
};

function formatSize(bytes: number): string {
  return bytes < 1024 * 1024 ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

export default function KnowledgeBasePage() {
  const data = useKnowledge();
  const upload = useUpload();
  const reindex = useReindex();
  const remove = useDeleteDocument();
  const search = useSearch();
  const [query, setQuery] = useState("");
  const fileInput = useRef<HTMLInputElement>(null);
  const info = data.data;

  return (
    <div className="mx-auto flex max-w-3xl flex-col gap-6">
      <PageHeader
        title="Knowledge base"
        description="Upload price lists, FAQs, policies or product sheets. The AI quotes them when answering emails, and never invents what isn't there."
      />

      {info && !info.embeddings_configured && (
        <p className="rounded-md bg-amber-50 p-3 text-sm text-amber-900 dark:bg-amber-950/40 dark:text-amber-200">
          Add a free <code>JINA_API_KEY</code> (from jina.ai) to <code>backend/.env</code> and restart the backend to
          enable the knowledge base. You can upload now and click Re-index afterwards.
        </p>
      )}

      <Card>
        <CardHeader className="flex flex-row items-start justify-between gap-4">
          <div className="flex flex-col gap-1">
            <CardTitle>Documents</CardTitle>
            <CardDescription>PDF, DOCX, TXT or Markdown, up to 10 MB each. Scanned PDFs can&apos;t be read.</CardDescription>
          </div>
          <input
            ref={fileInput}
            type="file"
            className="hidden"
            accept=".pdf,.docx,.txt,.md"
            onChange={(e) => {
              const file = e.target.files?.[0];
              if (file) upload.mutate(file);
              e.target.value = "";
            }}
          />
          <Button disabled={upload.isPending} onClick={() => fileInput.current?.click()}>
            <Upload className="size-4" /> {upload.isPending ? "Uploading…" : "Upload"}
          </Button>
        </CardHeader>
        <CardContent className="flex flex-col gap-2">
          {upload.error && <p className="text-sm text-destructive">{errorMessage(upload.error)}</p>}
          {info?.documents.length === 0 && (
            <p className="text-sm text-muted-foreground">No documents yet.</p>
          )}
          {info?.documents.map((d) => {
            const status = STATUS[d.status] ?? { label: d.status, variant: "outline" as const };
            return (
              <div key={d.id} className="flex flex-wrap items-center justify-between gap-3 rounded-lg border p-3">
                <div className="flex min-w-0 items-start gap-3">
                  <FileText className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
                  <div className="flex min-w-0 flex-col gap-0.5">
                    <span className="flex items-center gap-2 truncate text-sm font-medium">
                      {d.filename} <Badge variant={status.variant}>{status.label}</Badge>
                    </span>
                    <span className="text-xs text-muted-foreground">
                      {formatSize(d.size_bytes)}
                      {d.status === "ready" && ` · ${d.chunk_count} passages`}
                    </span>
                    {d.error && <span className="text-xs text-destructive">{d.error}</span>}
                  </div>
                </div>
                <div className="flex gap-2">
                  {d.status === "failed" && (
                    <Button variant="outline" size="sm" disabled={reindex.isPending} onClick={() => reindex.mutate(d.id)}>
                      Re-index
                    </Button>
                  )}
                  <Button
                    variant="ghost"
                    size="sm"
                    className="text-destructive"
                    disabled={remove.isPending}
                    onClick={() => {
                      if (window.confirm(`Delete ${d.filename}?`)) remove.mutate(d.id);
                    }}
                  >
                    Delete
                  </Button>
                </div>
              </div>
            );
          })}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Test a question</CardTitle>
          <CardDescription>See which passages the AI would use to answer it.</CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-3">
          <form
            className="flex gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              if (query.trim().length >= 2) search.mutate(query.trim());
            }}
          >
            <Input
              aria-label="Question"
              placeholder="e.g. Do you offer refunds?"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
            <Button type="submit" variant="outline" disabled={search.isPending}>
              {search.isPending ? "Searching…" : "Search"}
            </Button>
          </form>
          {search.error && <p className="text-sm text-destructive">{errorMessage(search.error)}</p>}
          {search.data?.length === 0 && (
            <p className="text-sm text-muted-foreground">Nothing relevant found. The AI would say it will follow up.</p>
          )}
          {search.data?.map((h, i) => (
            <div key={i} className="rounded-lg border p-3 text-sm">
              <p className="mb-1 text-xs text-muted-foreground">
                {h.filename} · {Math.round(h.score * 100)}% match
              </p>
              <p className="whitespace-pre-wrap">{h.content}</p>
            </div>
          ))}
        </CardContent>
      </Card>
    </div>
  );
}
