"use client";

import { PartyPopper } from "lucide-react";
import Link from "next/link";

import { PageHeader } from "@/components/layout/page-header";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { useApprovals } from "@/features/emails/api";
import { DraftReview } from "@/features/emails/draft-review";
import { StatusBadge, categoryLabel, formatWhen } from "@/features/emails/status";
import { errorMessage } from "@/lib/api";

export default function ApprovalsPage() {
  const queue = useApprovals();

  return (
    <div className="mx-auto flex max-w-4xl flex-col gap-4">
      <PageHeader
        title="Approvals"
        description="Replies waiting for you. Edit, approve, ask for a rewrite, or skip. Nothing here is sent without you."
      />
      {queue.isPending && <p className="text-sm text-muted-foreground">Loading…</p>}
      {queue.error && (
        <p role="alert" className="text-sm text-destructive">
          {errorMessage(queue.error)}
        </p>
      )}
      {queue.data?.length === 0 && (
        <div className="flex flex-col items-center gap-2 rounded-xl border border-dashed bg-card p-12 text-center">
          <span className="flex size-11 items-center justify-center rounded-full bg-success/12 text-success">
            <PartyPopper className="size-5" aria-hidden />
          </span>
          <p className="text-sm font-medium">All caught up</p>
          <p className="max-w-sm text-sm text-muted-foreground">
            New replies that need your approval will appear here, and in the sidebar count.
          </p>
        </div>
      )}
      {queue.data?.map(({ draft, email }) => (
        <Card key={draft.id} className="border-l-4 border-l-warning">
          <CardHeader>
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="flex min-w-0 items-start gap-3">
              <span className="flex size-9 shrink-0 items-center justify-center rounded-full bg-accent text-sm font-semibold uppercase text-accent-foreground">
                {(email.sender_name || email.sender_email).charAt(0)}
              </span>
              <div className="flex min-w-0 flex-col gap-1">
                <CardTitle className="truncate">
                  <Link href={`/inbox/${email.id}`} className="hover:underline">
                    {email.subject || "(no subject)"}
                  </Link>
                </CardTitle>
                <CardDescription>
                  {email.sender_name || email.sender_email} · {categoryLabel(email.category_key)} ·{" "}
                  {formatWhen(email.received_at)}
                </CardDescription>
              </div>
              </div>
              <StatusBadge status={email.status} />
            </div>
          </CardHeader>
          <CardContent>
            <DraftReview key={draft.id} draft={draft} />
          </CardContent>
        </Card>
      ))}
    </div>
  );
}
