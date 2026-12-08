"use client";

import { AlertTriangle, CheckCircle2, Clock, Info } from "lucide-react";
import { useEffect, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { errorMessage } from "@/lib/api";

import {
  type Draft,
  useApprove,
  useCancelScheduled,
  useRegenerate,
  useReject,
  useSaveDraft,
} from "./api";

const ACTIONABLE = ["pending_approval", "scheduled", "drafted"];

function Countdown({ until }: { until: string }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, []);
  const seconds = Math.max(0, Math.round((new Date(until).getTime() - now) / 1000));
  return (
    <span>
      {Math.floor(seconds / 60)}:{String(seconds % 60).padStart(2, "0")}
    </span>
  );
}

/** Reasons, validation issues and missing info for a draft. */
export function DraftInsights({ draft }: { draft: Draft }) {
  const issues = [...(draft.validation.issues ?? []), ...(draft.validation.manual_check ?? [])];
  const reasons = draft.decision.reasons ?? [];
  const sources = draft.decision.knowledge_sources ?? [];
  return (
    <div className="flex flex-col gap-2 text-xs">
      {reasons.length > 0 && (
        <div className="flex gap-2 text-muted-foreground">
          <Info className="mt-0.5 size-3.5 shrink-0" />
          <span>{reasons.join(" · ")}</span>
        </div>
      )}
      {issues.length > 0 ? (
        <ul className="flex flex-col gap-1">
          {issues.map((i, n) => (
            <li
              key={`${i.code}-${n}`}
              className={i.blocking ? "flex gap-2 text-destructive" : "flex gap-2 text-muted-foreground"}
            >
              <AlertTriangle className="mt-0.5 size-3.5 shrink-0" />
              {i.message}
            </li>
          ))}
        </ul>
      ) : (
        draft.validation.passed && (
          <div className="flex gap-2 text-emerald-700 dark:text-emerald-400">
            <CheckCircle2 className="mt-0.5 size-3.5 shrink-0" /> All safety checks passed
          </div>
        )
      )}
      {draft.missing_information.length > 0 && (
        <div className="rounded-md bg-amber-50 p-2 text-amber-900 dark:bg-amber-950/40 dark:text-amber-200">
          <span className="font-medium">The AI didn&apos;t have: </span>
          {draft.missing_information.join("; ")}
        </div>
      )}
      {sources.length > 0 && (
        <p className="text-muted-foreground">Used knowledge: {sources.join(", ")}</p>
      )}
    </div>
  );
}

/** Render with `key={draft.id}`: a regenerated draft gets a new id, which resets the editor. */
export function DraftReview({ draft }: { draft: Draft }) {
  const [subject, setSubject] = useState(draft.subject);
  const [body, setBody] = useState(draft.body);
  const [guidance, setGuidance] = useState("");
  const [showGuidance, setShowGuidance] = useState(false);
  const approve = useApprove();
  const save = useSaveDraft();
  const reject = useReject();
  const cancel = useCancelScheduled();
  const regenerate = useRegenerate();

  const dirty = subject !== draft.subject || body !== draft.body;
  const busy = approve.isPending || save.isPending || reject.isPending || cancel.isPending || regenerate.isPending;
  const error = approve.error ?? save.error ?? reject.error ?? cancel.error ?? regenerate.error;
  const actionable = ACTIONABLE.includes(draft.status);
  const to = draft.to_addresses.map((a) => (a.name ? `${a.name} <${a.email}>` : a.email)).join(", ");

  if (!actionable) {
    return (
      <div className="flex flex-col gap-2">
        <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
          <Badge variant="outline">{draft.status.replace(/_/g, " ")}</Badge>
          {draft.sent_at && <span>sent {new Date(draft.sent_at).toLocaleString()}</span>}
          {draft.edited && <span>· edited by you</span>}
        </div>
        <p className="text-sm font-medium">{draft.subject}</p>
        <pre className="font-sans text-sm whitespace-pre-wrap text-muted-foreground">{draft.body}</pre>
        {draft.last_error && <p className="text-xs text-destructive">{draft.last_error}</p>}
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-3">
      {draft.status === "scheduled" && draft.scheduled_send_at && (
        <div className="flex items-center justify-between gap-3 rounded-md border border-primary/30 bg-primary/5 p-2.5 text-sm">
          <span className="flex items-center gap-2">
            <Clock className="size-4" /> Sending automatically in <Countdown until={draft.scheduled_send_at} />
          </span>
          <Button size="sm" variant="outline" disabled={busy} onClick={() => cancel.mutate(draft.id)}>
            Stop sending
          </Button>
        </div>
      )}
      <p className="text-xs text-muted-foreground">To: {to}</p>
      <div className="flex flex-col gap-1.5">
        <Label htmlFor={`subj-${draft.id}`}>Subject</Label>
        <Input id={`subj-${draft.id}`} value={subject} onChange={(e) => setSubject(e.target.value)} />
      </div>
      <div className="flex flex-col gap-1.5">
        <Label htmlFor={`body-${draft.id}`}>Reply</Label>
        <Textarea id={`body-${draft.id}`} rows={10} value={body} onChange={(e) => setBody(e.target.value)} />
      </div>
      <DraftInsights draft={draft} />

      {showGuidance && (
        <div className="flex flex-col gap-1.5">
          <Label htmlFor={`guide-${draft.id}`}>What should change?</Label>
          <div className="flex gap-2">
            <Input
              id={`guide-${draft.id}`}
              placeholder="e.g. shorter, mention our free trial, more formal"
              value={guidance}
              onChange={(e) => setGuidance(e.target.value)}
            />
            <Button
              variant="outline"
              disabled={busy}
              onClick={() => regenerate.mutate({ id: draft.id, guidance }, { onSuccess: () => setGuidance("") })}
            >
              {regenerate.isPending ? "Rewriting…" : "Rewrite"}
            </Button>
          </div>
        </div>
      )}

      <div className="flex flex-wrap gap-2">
        <Button disabled={busy || !body.trim()} onClick={() => approve.mutate({ id: draft.id, subject, body })}>
          {approve.isPending ? "Sending…" : dirty ? "Send edited reply" : "Approve & send"}
        </Button>
        {dirty && (
          <Button variant="outline" disabled={busy} onClick={() => save.mutate({ id: draft.id, subject, body })}>
            Save draft
          </Button>
        )}
        <Button variant="outline" disabled={busy} onClick={() => setShowGuidance((v) => !v)}>
          Regenerate…
        </Button>
        <Button
          variant="ghost"
          className="text-destructive"
          disabled={busy}
          onClick={() => reject.mutate({ id: draft.id })}
        >
          Don&apos;t reply
        </Button>
      </div>
      {error && (
        <p role="alert" className="text-sm text-destructive">
          {errorMessage(error)}
        </p>
      )}
    </div>
  );
}
