"use client";

import { AlertTriangle, HelpCircle, Sparkles } from "lucide-react";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Textarea } from "@/components/ui/textarea";
import { ApiError } from "@/lib/api";

import { type Proposal, useApplyProposal, useDiscardProposal, useInterpret } from "./api";
import { ChangeList } from "./change-list";

const EXAMPLE =
  "I run a digital marketing agency. Respond to potential customers in a friendly and professional tone. Keep replies short. When someone asks about pricing, explain that pricing depends on their requirements and offer a consultation. Never promise discounts without my approval.";

export function InstructionPanel({ firstRun }: { firstRun: boolean }) {
  const [text, setText] = useState("");
  const [proposal, setProposal] = useState<Proposal | null>(null);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [appliedMessage, setAppliedMessage] = useState<string | null>(null);
  const interpret = useInterpret();
  const apply = useApplyProposal();
  const discard = useDiscardProposal();

  async function onInterpret() {
    setAppliedMessage(null);
    const result = await interpret.mutateAsync(text).catch(() => null);
    if (result) {
      setProposal(result);
      setSelected(new Set(result.operations.filter((o) => !o.error).map((o) => o.index)));
    }
  }

  async function onApply() {
    if (!proposal) return;
    const result = await apply
      .mutateAsync({ id: proposal.id, selected: [...selected] })
      .catch(() => null);
    if (result) {
      setAppliedMessage(`Applied ${selected.size} change(s). Now at version ${result.version}.`);
      setProposal(null);
      setText("");
    }
  }

  async function onDiscard() {
    if (proposal) await discard.mutateAsync(proposal.id).catch(() => null);
    setProposal(null);
  }

  function answerQuestions() {
    if (!proposal) return;
    setText(`${proposal.input_text}\n\nAnswers: `);
    setProposal(null);
  }

  const error = interpret.error ?? apply.error;

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Sparkles className="size-4" aria-hidden />
          {firstRun ? "Describe your business" : "Tell the AI what to change"}
        </CardTitle>
        <CardDescription>
          {firstRun
            ? "Write a paragraph about your company, what you sell, who you talk to and how replies should sound. You'll review every change before it's saved."
            : "Plain language works. Only what you mention changes; you review each change first."}
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        {!proposal && (
          <>
            <Textarea
              value={text}
              onChange={(e) => setText(e.target.value)}
              rows={firstRun ? 7 : 4}
              placeholder={EXAMPLE}
              aria-label="Instructions"
              maxLength={8000}
            />
            <div className="flex flex-wrap gap-2">
              <Button
                onClick={onInterpret}
                disabled={text.trim().length < 3 || interpret.isPending}
              >
                {interpret.isPending ? "Reading your instructions…" : "Review changes"}
              </Button>
              {firstRun && !text && (
                <Button variant="outline" onClick={() => setText(EXAMPLE)}>
                  Use example
                </Button>
              )}
            </div>
          </>
        )}

        {error && (
          <p role="alert" className="text-sm text-destructive">
            {error instanceof ApiError ? error.message : "Something went wrong."}
          </p>
        )}
        {appliedMessage && (
          <p role="status" className="text-sm text-muted-foreground">
            {appliedMessage}
          </p>
        )}

        {proposal && (
          <div className="flex flex-col gap-4">
            {proposal.summary && <p className="text-sm">{proposal.summary}</p>}

            {proposal.conflicts.length > 0 && (
              <Notice icon={<AlertTriangle className="size-4" />} title="Conflicts">
                {proposal.conflicts}
              </Notice>
            )}
            {proposal.questions.length > 0 && (
              <Notice icon={<HelpCircle className="size-4" />} title="Questions">
                {proposal.questions}
              </Notice>
            )}

            {proposal.operations.length === 0 ? (
              <p className="text-sm text-muted-foreground">No changes were proposed.</p>
            ) : (
              <fieldset className="flex flex-col gap-2">
                <legend className="mb-1 text-sm font-medium">Proposed changes</legend>
                {proposal.operations.map(({ index, operation, error: opError }) => (
                  <label
                    key={index}
                    className="flex items-start gap-3 rounded-lg border p-3 text-sm has-disabled:opacity-60"
                  >
                    <Checkbox
                      checked={selected.has(index)}
                      disabled={!!opError}
                      onCheckedChange={(checked) => {
                        const next = new Set(selected);
                        if (checked) next.add(index);
                        else next.delete(index);
                        setSelected(next);
                      }}
                    />
                    <span className="flex flex-col gap-0.5">
                      <span>{operation.summary}</span>
                      {opError && (
                        <span className="text-xs text-destructive">Can&apos;t apply: {opError}</span>
                      )}
                    </span>
                  </label>
                ))}
              </fieldset>
            )}

            {proposal.preview_changes.length > 0 && (
              <details className="rounded-lg border p-3">
                <summary className="cursor-pointer text-sm font-medium">
                  Exact settings that change (all applicable changes)
                </summary>
                <div className="mt-3">
                  <ChangeList changes={proposal.preview_changes} />
                </div>
              </details>
            )}

            <div className="flex flex-wrap gap-2">
              <Button onClick={onApply} disabled={selected.size === 0 || apply.isPending}>
                {apply.isPending ? "Applying…" : `Apply ${selected.size} change(s)`}
              </Button>
              {proposal.questions.length > 0 && (
                <Button variant="outline" onClick={answerQuestions}>
                  Answer questions & re-run
                </Button>
              )}
              <Button variant="ghost" onClick={onDiscard}>
                Discard
              </Button>
            </div>
          </div>
        )}
      </CardContent>
    </Card>
  );
}

function Notice({
  icon,
  title,
  children,
}: {
  icon: React.ReactNode;
  title: string;
  children: string[];
}) {
  return (
    <div className="rounded-lg border bg-muted/50 p-3 text-sm">
      <p className="mb-1 flex items-center gap-2 font-medium">
        {icon}
        {title}
      </p>
      <ul className="list-disc pl-5 text-muted-foreground">
        {children.map((c) => (
          <li key={c}>{c}</li>
        ))}
      </ul>
    </div>
  );
}
