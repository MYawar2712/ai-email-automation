"use client";

import { Check, RotateCcw, X } from "lucide-react";
import { useState } from "react";

import { SelectField } from "@/components/forms/select-field";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Textarea } from "@/components/ui/textarea";
import { errorMessage } from "@/lib/api";

import {
  type QuizItem,
  useAddSamples,
  useContacts,
  useExcludeEmail,
  useLearnedEmails,
  useQuiz,
  useRestore,
  useSetRelationship,
  useSubmitQuiz,
  useSuggestionAction,
  useSuggestions,
  useVersions,
} from "./api";
import { formatValue } from "./profile-panel";

const date = (iso: string) => new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });

const STATUS: Record<string, { label: string; variant: "success" | "muted" | "warning" | "info" }> = {
  pending: { label: "Waiting for you", variant: "warning" },
  applied: { label: "Applied", variant: "success" },
  auto_applied: { label: "Applied automatically", variant: "info" },
  dismissed: { label: "Dismissed", variant: "muted" },
  reverted: { label: "Undone", variant: "muted" },
};

export function SuggestionsPanel() {
  const list = useSuggestions(true);
  const act = useSuggestionAction();
  const rows = list.data ?? [];
  return (
    <Card>
      <CardHeader>
        <CardTitle>Suggestions</CardTitle>
        <CardDescription>
          When you keep making the same change to drafts, MailPrint suggests updating your profile. Small, low-risk
          changes may be applied for you (at most 3 a week) and can always be undone. Facts are never added without
          your OK.
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        {act.error && <p className="text-sm text-destructive">{errorMessage(act.error)}</p>}
        {list.isSuccess && rows.length === 0 && (
          <p className="text-sm text-muted-foreground">No suggestions yet. They appear as you edit or send drafts.</p>
        )}
        {rows.map((s) => {
          const status = STATUS[s.status] ?? { label: s.status, variant: "muted" as const };
          return (
            <div key={s.id} className="rounded-lg border p-3">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div className="min-w-0 flex-1">
                  <p className="flex flex-wrap items-center gap-2 text-sm font-medium">
                    {s.title}
                    <Badge variant={status.variant}>{status.label}</Badge>
                    {s.kind === "fact" && <Badge variant="outline">Adds to AI settings</Badge>}
                    {s.context_key !== "base" && <Badge variant="outline">{s.context_key.replace("_", " ")}</Badge>}
                  </p>
                  <p className="mt-0.5 text-xs text-muted-foreground">{s.rationale}</p>
                  {s.kind === "style" && s.path && (
                    <p className="mt-1 text-xs">
                      {s.previous != null && (
                        <span className="text-muted-foreground line-through">{formatValue(s.path, s.previous)}</span>
                      )}{" "}
                      → {formatValue(s.path, s.value)}
                    </p>
                  )}
                </div>
                <div className="flex gap-1">
                  {s.status === "pending" && (
                    <>
                      <Button size="sm" disabled={act.isPending} onClick={() => act.mutate({ id: s.id, action: "apply" })}>
                        <Check className="size-4" /> Apply
                      </Button>
                      <Button size="sm" variant="ghost" disabled={act.isPending} onClick={() => act.mutate({ id: s.id, action: "dismiss" })}>
                        <X className="size-4" /> Dismiss
                      </Button>
                    </>
                  )}
                  {s.kind === "style" && (s.status === "applied" || s.status === "auto_applied") && (
                    <Button size="sm" variant="outline" disabled={act.isPending} onClick={() => act.mutate({ id: s.id, action: "revert" })}>
                      <RotateCcw className="size-4" /> Undo
                    </Button>
                  )}
                </div>
              </div>
            </div>
          );
        })}
      </CardContent>
    </Card>
  );
}

const RELATIONSHIPS = [
  ["unknown", "Not sure"],
  ["colleague", "Colleague"],
  ["client", "Client"],
  ["customer", "Customer"],
  ["vendor", "Vendor / supplier"],
  ["personal", "Friend or family"],
] as const;

export function ContactsPanel() {
  const contacts = useContacts(true);
  const setRel = useSetRelationship();
  return (
    <Card>
      <CardHeader>
        <CardTitle>People</CardTitle>
        <CardDescription>
          Tell MailPrint who people are, so replies to colleagues, clients and friends each sound right.
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-2">
        {setRel.error && <p className="text-sm text-destructive">{errorMessage(setRel.error)}</p>}
        {contacts.isSuccess && contacts.data.length === 0 && (
          <p className="text-sm text-muted-foreground">No contacts yet.</p>
        )}
        {contacts.data?.map((c) => (
          <div key={c.id} className="flex flex-wrap items-center justify-between gap-3 rounded-lg border p-3">
            <div className="min-w-0">
              <p className="truncate text-sm font-medium">{c.display_name || c.email}</p>
              <p className="truncate text-xs text-muted-foreground">
                {c.display_name ? `${c.email} · ` : ""}
                {c.sent_count} sent · {c.received_count} received
                {c.relationship_source !== "user" && c.relationship !== "unknown" ? " · guessed" : ""}
              </p>
            </div>
            <div className="w-44">
              <SelectField
                id={`rel-${c.id}`}
                aria-label={`Relationship with ${c.display_name || c.email}`}
                value={c.relationship}
                options={RELATIONSHIPS}
                onChange={(e) => setRel.mutate({ id: c.id, relationship: e.target.value })}
              />
            </div>
          </div>
        ))}
      </CardContent>
    </Card>
  );
}

const SOURCES: Record<string, string> = {
  user_written: "Written by you",
  ai_edited_in_app: "AI draft, edited in app",
  ai_edited_in_gmail: "AI draft, edited in Gmail",
  ai_rewritten: "You rewrote the AI draft",
  ai_unedited: "AI draft, sent as is (not learned from)",
  pasted: "Pasted sample",
};

export function EmailsPanel() {
  const emails = useLearnedEmails(true);
  const exclude = useExcludeEmail();
  return (
    <Card>
      <CardHeader>
        <CardTitle>Emails MailPrint read</CardTitle>
        <CardDescription>
          Your most recent sent emails. Mass mailings, automatic replies and very short notes are skipped. Exclude any
          email you don&apos;t want learned from.
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-2">
        {emails.isSuccess && emails.data.length === 0 && <p className="text-sm text-muted-foreground">Nothing yet.</p>}
        {emails.data?.map((m) => (
          <div key={m.id} className="flex flex-wrap items-center justify-between gap-3 rounded-lg border p-3">
            <div className="min-w-0 flex-1">
              <p className="truncate text-sm font-medium">{m.subject || "(no subject)"}</p>
              <p className="truncate text-xs text-muted-foreground">
                {date(m.sent_at)} · to {m.recipients.join(", ") || "—"} · {m.word_count} words
              </p>
              <p className="mt-1 flex flex-wrap gap-1">
                <Badge variant="muted">{SOURCES[m.source] ?? m.source}</Badge>
                {m.eligible ? (
                  <Badge variant="success">Learning from it</Badge>
                ) : (
                  <Badge variant="outline">Skipped: {m.exclusion_reason}</Badge>
                )}
              </p>
            </div>
            {m.eligible && (
              <Button size="sm" variant="ghost" disabled={exclude.isPending} onClick={() => exclude.mutate(m.id)}>
                Exclude
              </Button>
            )}
          </div>
        ))}
      </CardContent>
    </Card>
  );
}

export function HistoryPanel() {
  const versions = useVersions(true);
  const restore = useRestore();
  return (
    <Card>
      <CardHeader>
        <CardTitle>History</CardTitle>
        <CardDescription>Every change to your MailPrint, newest first. Restore any earlier version.</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-2">
        {restore.error && <p className="text-sm text-destructive">{errorMessage(restore.error)}</p>}
        {versions.isSuccess && versions.data.length === 0 && <p className="text-sm text-muted-foreground">No changes yet.</p>}
        {versions.data?.map((v, i) => (
          <div key={`${v.context_key}-${v.language}-${v.version}`} className="flex flex-wrap items-center justify-between gap-3 rounded-lg border p-3">
            <div className="min-w-0">
              <p className="text-sm font-medium">{v.summary || `Version ${v.version}`}</p>
              <p className="text-xs text-muted-foreground">
                {date(v.created_at)} · {v.source}
                {v.context_key !== "base" ? ` · ${v.context_key.replace("_", " ")}` : ""} · {v.changes.length} changes
              </p>
            </div>
            {i > 0 && (
              <Button
                size="sm"
                variant="outline"
                disabled={restore.isPending}
                onClick={() =>
                  restore.mutate({ version: v.version, context_key: v.context_key, language: v.language })
                }
              >
                Restore
              </Button>
            )}
          </div>
        ))}
      </CardContent>
    </Card>
  );
}

function QuizQuestion({
  item,
  answer,
  onAnswer,
}: {
  item: QuizItem;
  answer?: "a" | "b" | "either";
  onAnswer: (a: "a" | "b" | "either") => void;
}) {
  const option = (key: "a" | "b", label: string, text: string) => (
    <button
      type="button"
      onClick={() => onAnswer(key)}
      className={`flex flex-col gap-1 rounded-lg border p-3 text-left text-sm transition-colors hover:border-primary/50 ${
        answer === key ? "border-primary bg-primary/5 ring-1 ring-primary/30" : ""
      }`}
    >
      <span className="text-xs font-medium text-muted-foreground">{label}</span>
      <span className="whitespace-pre-wrap">{text}</span>
    </button>
  );
  return (
    <div className="flex flex-col gap-2">
      <p className="text-sm font-medium">{item.question}</p>
      <div className="grid gap-2 sm:grid-cols-2">
        {option("a", item.a_label, item.a)}
        {option("b", item.b_label, item.b)}
      </div>
      <button
        type="button"
        onClick={() => onAnswer("either")}
        className={`self-start text-xs underline-offset-2 hover:underline ${answer === "either" ? "font-medium text-primary" : "text-muted-foreground"}`}
      >
        Either / depends
      </button>
    </div>
  );
}

export function CalibrationPanel({ onDone }: { onDone?: () => void }) {
  const quiz = useQuiz(true);
  const submit = useSubmitQuiz();
  const samples = useAddSamples();
  const [answers, setAnswers] = useState<Record<string, "a" | "b" | "either">>({});
  const [pasted, setPasted] = useState("");
  const items = quiz.data ?? [];
  const done = items.length > 0 && items.every((q) => answers[q.dimension]);

  return (
    <div className="flex flex-col gap-4">
      <Card>
        <CardHeader>
          <CardTitle>Which sounds more like you?</CardTitle>
          <CardDescription>Five quick choices give MailPrint a starting point. Real emails refine it later.</CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-5">
          {quiz.isPending && <p className="text-sm text-muted-foreground">Preparing examples…</p>}
          {quiz.error && <p className="text-sm text-destructive">{errorMessage(quiz.error)}</p>}
          {items.map((q) => (
            <QuizQuestion
              key={q.dimension}
              item={q}
              answer={answers[q.dimension]}
              onAnswer={(a) => setAnswers((prev) => ({ ...prev, [q.dimension]: a }))}
            />
          ))}
          {submit.error && <p className="text-sm text-destructive">{errorMessage(submit.error)}</p>}
          {submit.isSuccess && <p className="text-sm text-success">Saved. Replies now use these choices.</p>}
          {items.length > 0 && (
            <Button className="self-start" disabled={!done || submit.isPending} onClick={() => submit.mutate(answers, { onSuccess: onDone })}>
              {submit.isPending ? "Saving…" : "Save my answers"}
            </Button>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Paste emails you&apos;ve written</CardTitle>
          <CardDescription>
            Got emails you wrote elsewhere? Paste a few, separated by a line with three dashes (---).
          </CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-2">
          <Textarea rows={6} aria-label="Pasted emails" value={pasted} onChange={(e) => setPasted(e.target.value)} />
          {samples.error && <p className="text-sm text-destructive">{errorMessage(samples.error)}</p>}
          {samples.isSuccess && (
            <p className="text-sm text-success">
              Added {String((samples.data as Record<string, unknown>).added ?? 0)} emails. Updating your MailPrint…
            </p>
          )}
          <Button
            variant="outline"
            className="self-start"
            disabled={samples.isPending || pasted.trim().length < 20}
            onClick={() => {
              const list = pasted.split(/\n-{3,}\n/).map((s) => s.trim()).filter((s) => s.length >= 20);
              samples.mutate(list, { onSuccess: () => setPasted("") });
            }}
          >
            Add samples
          </Button>
        </CardContent>
      </Card>
    </div>
  );
}
