"use client";

import { Inbox, Search } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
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
  const initialStatus = useSearchParams().get("status") ?? "";
  const [status, setStatus] = useState(initialStatus);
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
        <div className="relative">
          <Search className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden />
          <Input
            aria-label="Search"
            placeholder="Search subject or sender"
            className="pl-8"
            value={q}
            onChange={(e) => {
              setQ(e.target.value);
              setOffset(0);
            }}
          />
        </div>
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
        <div className="flex flex-col items-center gap-2 rounded-xl border border-dashed bg-card p-12 text-center">
          <span className="flex size-11 items-center justify-center rounded-full bg-primary/10 text-primary">
            <Inbox className="size-5" aria-hidden />
          </span>
          <p className="text-sm font-medium">{status || category || q ? "Nothing matches these filters" : "No emails yet"}</p>
          <p className="max-w-sm text-sm text-muted-foreground">
            New mail appears here within a couple of minutes of arriving. Make sure Gmail is connected on the{" "}
            <Link className="font-medium text-primary hover:underline" href="/integrations">
              Integrations
            </Link>{" "}
            page.
          </p>
        </div>
      )}
      {emails.data && emails.data.items.length > 0 && (
        <div className="overflow-hidden rounded-xl border bg-card shadow-sm shadow-black/[0.02]">
          <ul className="divide-y">
            {emails.data.items.map((e) => (
              <li key={e.id}>
                <Link
                  href={`/inbox/${e.id}`}
                  className="grid grid-cols-[1fr_auto] items-center gap-x-4 gap-y-1 px-4 py-3 transition-colors hover:bg-accent/50 sm:grid-cols-[15rem_1fr_auto_auto]"
                >
                  <span className="flex min-w-0 items-center gap-2.5">
                    <span className="flex size-8 shrink-0 items-center justify-center rounded-full bg-accent text-xs font-semibold uppercase text-accent-foreground">
                      {(e.sender_name || e.sender_email).charAt(0)}
                    </span>
                    <span className="truncate text-sm font-medium">{e.sender_name || e.sender_email}</span>
                  </span>
                  <span className="order-last col-span-2 truncate pl-10.5 text-sm text-muted-foreground sm:order-none sm:col-span-1 sm:pl-0">
                    {e.subject || "(no subject)"}
                    {e.category_key && (
                      <span className="ml-2 rounded-md bg-muted px-1.5 py-0.5 text-xs">{categoryLabel(e.category_key)}</span>
                    )}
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
