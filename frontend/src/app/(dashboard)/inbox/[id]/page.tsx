"use client";

import { ArrowLeft } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { useEmail, useReprocess } from "@/features/emails/api";
import { DraftInsights, DraftReview } from "@/features/emails/draft-review";
import { StatusBadge, categoryLabel } from "@/features/emails/status";
import { errorMessage } from "@/lib/api";

const STEP_LABEL: Record<string, string> = {
  load: "Loaded",
  screen: "Safety screen",
  classify: "Classified",
  retrieve: "Searched knowledge base",
  generate: "Wrote reply",
  validate: "Checked reply",
  decide: "Applied your automation rules",
  finish: "Done",
};

export default function EmailPage() {
  const { id } = useParams<{ id: string }>();
  const email = useEmail(id);
  const reprocess = useReprocess();

  if (email.isPending) return <p className="text-sm text-muted-foreground">Loading…</p>;
  if (email.error) {
    return (
      <p role="alert" className="text-sm text-destructive">
        {errorMessage(email.error)}
      </p>
    );
  }
  const e = email.data;
  const c = e.classification;
  const [current, ...older] = e.drafts;
  const canReprocess = ["failed", "skipped", "ignored"].includes(e.status);

  return (
    <div className="mx-auto flex max-w-4xl flex-col gap-6">
      <Link href="/inbox" className="flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
        <ArrowLeft className="size-4" /> Inbox
      </Link>

      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="flex flex-col gap-1">
              <CardTitle>{e.subject || "(no subject)"}</CardTitle>
              <CardDescription>
                {e.sender_name ? `${e.sender_name} <${e.sender_email}>` : e.sender_email} ·{" "}
                {new Date(e.received_at).toLocaleString()}
              </CardDescription>
            </div>
            <StatusBadge status={e.status} />
          </div>
          {e.status_reason && <p className="text-xs text-muted-foreground">{e.status_reason}</p>}
        </CardHeader>
        <CardContent className="flex flex-col gap-4">
          {e.body === null ? (
            <p className="text-sm text-muted-foreground italic">Email text was deleted after the retention period.</p>
          ) : (
            <pre className="max-h-[28rem] overflow-auto font-sans text-sm whitespace-pre-wrap">{e.body}</pre>
          )}
          {e.attachments.length > 0 && (
            <p className="text-xs text-muted-foreground">
              Attachments (not read by the AI): {e.attachments.map((a) => a.filename).join(", ")}
            </p>
          )}
          {canReprocess && (
            <div className="flex items-center gap-3">
              <Button variant="outline" size="sm" disabled={reprocess.isPending} onClick={() => reprocess.mutate(e.id)}>
                {reprocess.isPending ? "Queuing…" : "Process with AI again"}
              </Button>
              {reprocess.error && <span className="text-sm text-destructive">{errorMessage(reprocess.error)}</span>}
            </div>
          )}
        </CardContent>
      </Card>

      {c && (
        <Card>
          <CardHeader>
            <CardTitle>What the AI understood</CardTitle>
          </CardHeader>
          <CardContent className="flex flex-col gap-2 text-sm">
            <p>{c.primary_intent}</p>
            <div className="flex flex-wrap gap-1.5">
              <Badge variant="outline">{categoryLabel(c.category_key)}</Badge>
              <Badge variant="outline">{Math.round(c.confidence * 100)}% sure</Badge>
              <Badge variant="outline">{c.priority} priority</Badge>
              <Badge variant="outline">{c.sentiment}</Badge>
              <Badge variant="outline">{c.language}</Badge>
              {c.injection_score !== null && c.injection_score > 0.5 && (
                <Badge variant="destructive">possible manipulation attempt</Badge>
              )}
            </div>
            {c.needs_human && (
              <p className="text-xs text-destructive">Needs a person: {c.needs_human_reason ?? "flagged"}</p>
            )}
          </CardContent>
        </Card>
      )}

      {current && (
        <Card>
          <CardHeader>
            <CardTitle>Reply</CardTitle>
          </CardHeader>
          <CardContent className="flex flex-col gap-4">
            <DraftReview key={current.id} draft={current} />
            {!["pending_approval", "scheduled", "drafted"].includes(current.status) && (
              <DraftInsights draft={current} />
            )}
          </CardContent>
        </Card>
      )}

      {(e.workflow || e.history.length > 0 || older.length > 0) && (
        <Card>
          <CardHeader>
            <CardTitle>Activity</CardTitle>
          </CardHeader>
          <CardContent className="flex flex-col gap-3 text-sm">
            {e.workflow && (
              <ol className="flex flex-col gap-1 text-xs text-muted-foreground">
                {e.workflow.steps.map((s, n) => (
                  <li key={`${s.step}-${n}`}>
                    {new Date(s.at).toLocaleTimeString()} · {STEP_LABEL[s.step] ?? s.step}
                  </li>
                ))}
                {e.workflow.last_error && <li className="text-destructive">Error: {e.workflow.last_error}</li>}
              </ol>
            )}
            {e.history.map((h, n) => (
              <p key={n} className="text-xs">
                {new Date(h.created_at).toLocaleString()} · you {h.action} the reply
                {h.note ? ` (“${h.note}”)` : ""}
              </p>
            ))}
            {older.length > 0 && (
              <details>
                <summary className="cursor-pointer text-xs text-muted-foreground">
                  Earlier versions ({older.length})
                </summary>
                <div className="mt-3 flex flex-col gap-4">
                  {older.map((d) => (
                    <DraftReview key={d.id} draft={d} />
                  ))}
                </div>
              </details>
            )}
          </CardContent>
        </Card>
      )}
    </div>
  );
}
