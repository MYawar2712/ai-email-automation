"use client";

import Link from "next/link";
import { useState } from "react";

import { SelectField } from "@/components/forms/select-field";
import { PageHeader } from "@/components/layout/page-header";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useAiConfig } from "@/features/ai-config/api";
import { PAGE_SIZE, useEmails } from "@/features/emails/api";
import { EMAIL_STATUSES, StatusBadge, categoryLabel, formatWhen } from "@/features/emails/status";
import { errorMessage } from "@/lib/api";

export default function InboxPage() {
  const [status, setStatus] = useState("");
  const [category, setCategory] = useState("");
  const [q, setQ] = useState("");
  const [offset, setOffset] = useState(0);
  const emails = useEmails({ status, category, q: q.trim(), offset });
  const config = useAiConfig();
  const categories = (config.data?.config.categories ?? []).map((c) => [c.key, c.name] as const);
  const total = emails.data?.total ?? 0;

  return (
    <>
      <PageHeader
        title="Inbox"
        description="Every email the assistant has seen, what it decided, and why. Updates automatically."
      />
      <div className="mb-4 grid gap-3 sm:grid-cols-3">
        <Input
          aria-label="Search"
          placeholder="Search subject or sender"
          value={q}
          onChange={(e) => {
            setQ(e.target.value);
            setOffset(0);
          }}
        />
        <SelectField
          id="f-status"
          aria-label="Status"
          options={EMAIL_STATUSES}
          emptyLabel="All statuses"
          value={status}
          onChange={(e) => {
            setStatus(e.target.value);
            setOffset(0);
          }}
        />
        <SelectField
          id="f-category"
          aria-label="Category"
          options={categories}
          emptyLabel="All categories"
          value={category}
          onChange={(e) => {
            setCategory(e.target.value);
            setOffset(0);
          }}
        />
      </div>

      {emails.isPending && <p className="text-sm text-muted-foreground">Loading…</p>}
      {emails.error && (
        <p role="alert" className="text-sm text-destructive">
          {errorMessage(emails.error)}
        </p>
      )}
      {emails.data && emails.data.items.length === 0 && (
        <div className="rounded-xl border border-dashed p-10 text-center text-sm text-muted-foreground">
          No emails yet. Connect Gmail on the{" "}
          <Link className="underline" href="/integrations">
            Integrations
          </Link>{" "}
          page; new mail appears here within a couple of minutes.
        </div>
      )}
      {emails.data && emails.data.items.length > 0 && (
        <div className="overflow-hidden rounded-xl border">
          <ul className="divide-y">
            {emails.data.items.map((e) => (
              <li key={e.id}>
                <Link
                  href={`/inbox/${e.id}`}
                  className="grid grid-cols-[1fr_auto] gap-x-4 gap-y-1 px-4 py-3 hover:bg-muted/50 sm:grid-cols-[14rem_1fr_auto_auto]"
                >
                  <span className="truncate text-sm font-medium">{e.sender_name || e.sender_email}</span>
                  <span className="order-last col-span-2 truncate text-sm text-muted-foreground sm:order-none sm:col-span-1">
                    {e.subject || "(no subject)"}
                    {e.category_key && <span className="ml-2 text-xs">· {categoryLabel(e.category_key)}</span>}
                  </span>
                  <StatusBadge status={e.status} />
                  <span className="hidden w-14 text-right text-xs text-muted-foreground sm:block">
                    {formatWhen(e.received_at)}
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        </div>
      )}
      {total > PAGE_SIZE && (
        <div className="mt-4 flex items-center justify-between text-sm text-muted-foreground">
          <span>
            {offset + 1}–{Math.min(offset + PAGE_SIZE, total)} of {total}
          </span>
          <div className="flex gap-2">
            <Button variant="outline" size="sm" disabled={offset === 0} onClick={() => setOffset(offset - PAGE_SIZE)}>
              Previous
            </Button>
            <Button
              variant="outline"
              size="sm"
              disabled={offset + PAGE_SIZE >= total}
              onClick={() => setOffset(offset + PAGE_SIZE)}
            >
              Next
            </Button>
          </div>
        </div>
      )}
    </>
  );
}
