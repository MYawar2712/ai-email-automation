"use client";

import { useState } from "react";

import { SelectField } from "@/components/forms/select-field";
import { PageHeader } from "@/components/layout/page-header";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import {
  ACTIONS,
  type Automation,
  type AutomationSettings,
  useAuditLog,
  useAutomation,
  useSaveAutomation,
} from "@/features/automation/api";
import { errorMessage } from "@/lib/api";

function NumberField({
  id,
  label,
  hint,
  value,
  onChange,
  step = 1,
}: {
  id: string;
  label: string;
  hint: string;
  value: number;
  onChange: (v: number) => void;
  step?: number;
}) {
  return (
    <div className="flex flex-col gap-1.5">
      <Label htmlFor={id}>{label}</Label>
      <Input id={id} type="number" step={step} value={value} onChange={(e) => onChange(Number(e.target.value))} />
      <p className="text-xs text-muted-foreground">{hint}</p>
    </div>
  );
}

function ToggleRow({
  id,
  title,
  hint,
  checked,
  onChange,
}: {
  id: string;
  title: string;
  hint: string;
  checked: boolean;
  onChange: (v: boolean) => void;
}) {
  return (
    <div className="flex items-start justify-between gap-6">
      <div className="flex flex-col gap-0.5">
        <Label htmlFor={id}>{title}</Label>
        <p className="text-xs text-muted-foreground">{hint}</p>
      </div>
      <Switch id={id} checked={checked} onCheckedChange={onChange} />
    </div>
  );
}

function ActivityLog() {
  const log = useAuditLog();
  if (!log.data?.items.length) return null;
  return (
    <Card>
      <CardHeader>
        <CardTitle>Recent activity</CardTitle>
        <CardDescription>Everything the assistant and you did, newest first.</CardDescription>
      </CardHeader>
      <CardContent>
        <ul className="flex flex-col gap-1.5 text-xs">
          {log.data.items.map((e) => (
            <li key={e.id} className="flex gap-3">
              <span className="w-36 shrink-0 text-muted-foreground">{new Date(e.created_at).toLocaleString()}</span>
              <span>
                <span className="font-medium">{e.action}</span>
                <span className="text-muted-foreground"> · {e.actor === "user" ? "you" : "assistant"}</span>
              </span>
            </li>
          ))}
        </ul>
      </CardContent>
    </Card>
  );
}

export default function AutomationPage() {
  const automation = useAutomation();
  const [resets, setResets] = useState(0);

  if (automation.isPending) return <p className="text-sm text-muted-foreground">Loading…</p>;
  if (automation.error) return <p className="text-sm text-destructive">{errorMessage(automation.error)}</p>;
  return <AutomationForm key={resets} saved={automation.data} onDiscard={() => setResets((n) => n + 1)} />;
}

function AutomationForm({ saved, onDiscard }: { saved: Automation; onDiscard: () => void }) {
  const save = useSaveAutomation();
  const [draft, setDraft] = useState<Automation>(saved);

  const s = draft.settings;
  const set = (patch: Partial<AutomationSettings>) => setDraft({ ...draft, settings: { ...s, ...patch } });
  const dirty = JSON.stringify(draft) !== JSON.stringify(saved);
  const autoRules = draft.rules.filter((r) => r.action === "auto_send").length;

  return (
    <div className="mx-auto flex max-w-3xl flex-col gap-6">
      <PageHeader
        title="Automation"
        description="Decide what the assistant may do on its own. By default every reply waits for your approval."
      />

      <Card>
        <CardHeader>
          <CardTitle>Switches</CardTitle>
        </CardHeader>
        <CardContent className="flex flex-col gap-5">
          <ToggleRow
            id="paused"
            title="Pause all processing"
            hint="Emergency stop. New mail is stored but not read by the AI until you resume."
            checked={s.processing_paused}
            onChange={(v) => set({ processing_paused: v })}
          />
          <ToggleRow
            id="autosend"
            title="Allow automatic sending"
            hint="Only for categories set to “Send automatically” below, and only when every safety check passes. Otherwise replies wait for approval."
            checked={s.auto_send_enabled}
            onChange={(v) => set({ auto_send_enabled: v })}
          />
          {s.auto_send_enabled && autoRules === 0 && (
            <p className="text-xs text-amber-700 dark:text-amber-300">
              No category is set to “Send automatically” yet, so nothing will be sent on its own.
            </p>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>What to do per category</CardTitle>
          <CardDescription>
            Complaints, invoices/payments and meeting requests are never sent automatically.
          </CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-3">
          {draft.rules.map((r, i) => (
            <div key={r.category_key} className="grid items-center gap-2 sm:grid-cols-[1fr_14rem]">
              <span className={r.enabled ? "text-sm" : "text-sm text-muted-foreground line-through"}>
                {r.category_name}
              </span>
              <SelectField
                id={`rule-${r.category_key}`}
                aria-label={`Action for ${r.category_name}`}
                options={r.auto_send_allowed ? ACTIONS : ACTIONS.filter(([v]) => v !== "auto_send")}
                value={r.action}
                onChange={(e) => {
                  const rules = [...draft.rules];
                  rules[i] = { ...r, action: e.target.value };
                  setDraft({ ...draft, rules });
                }}
              />
            </div>
          ))}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Safety limits for automatic sending</CardTitle>
        </CardHeader>
        <CardContent className="grid gap-4 sm:grid-cols-2">
          <NumberField
            id="cap"
            label="Max automatic replies per day"
            hint="Across all mailboxes (1–200)."
            value={s.daily_send_cap}
            onChange={(v) => set({ daily_send_cap: v })}
          />
          <NumberField
            id="delay"
            label="Cancel window (seconds)"
            hint="Time you have to stop a reply before it goes out (60–86400)."
            value={s.send_delay_seconds}
            onChange={(v) => set({ send_delay_seconds: v })}
          />
          <NumberField
            id="cooldown"
            label="One automatic reply per conversation every (hours)"
            hint="Prevents reply loops with other bots (1–168)."
            value={s.thread_cooldown_hours}
            onChange={(v) => set({ thread_cooldown_hours: v })}
          />
          <NumberField
            id="confidence"
            label="Minimum AI confidence"
            hint="0.5–1.0. Below this, replies wait for approval."
            step={0.05}
            value={s.min_auto_send_confidence}
            onChange={(v) => set({ min_auto_send_confidence: v })}
          />
        </CardContent>
      </Card>

      <div className="sticky bottom-4 flex items-center gap-3">
        <Button disabled={!dirty || save.isPending} onClick={() => save.mutate(draft)}>
          {save.isPending ? "Saving…" : "Save changes"}
        </Button>
        {dirty && (
          <Button variant="outline" onClick={onDiscard}>
            Discard
          </Button>
        )}
        {save.error && <span className="text-sm text-destructive">{errorMessage(save.error)}</span>}
        {save.isSuccess && !dirty && <span className="text-sm text-muted-foreground">Saved.</span>}
      </div>

      <ActivityLog />
    </div>
  );
}
