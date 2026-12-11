"use client";

import { useState } from "react";

import { SelectField } from "@/components/forms/select-field";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { errorMessage } from "@/lib/api";

import { type MailPrintOverview, useDisable, useRebuild, useRescan, useReset, useUpdateSettings } from "./api";

const lines = (s: string) => s.split(/[\n,]/).map((x) => x.trim()).filter(Boolean);

export function SettingsPanel({ data }: { data: MailPrintOverview }) {
  const s = data.settings;
  const update = useUpdateSettings();
  const rescan = useRescan();
  const rebuild = useRebuild();
  const reset = useReset();
  const disable = useDisable();
  const [lookback, setLookback] = useState(String(s.lookback_days));
  const [domains, setDomains] = useState(s.excluded_domains.join("\n"));
  const [contacts, setContacts] = useState(s.excluded_contacts.join("\n"));
  const [keywords, setKeywords] = useState(s.excluded_keywords.join("\n"));
  const error = update.error ?? rescan.error ?? rebuild.error ?? reset.error ?? disable.error;

  return (
    <div className="flex flex-col gap-4">
      <Card>
        <CardHeader>
          <CardTitle>Learning</CardTitle>
          <CardDescription>MailPrint and your AI settings work together; switch either on or off at any time.</CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-4">
          <div className="flex items-center justify-between gap-4">
            <div>
              <Label htmlFor="mp-paused">Use my MailPrint in replies</Label>
              <p className="text-xs text-muted-foreground">
                When paused, replies use only your AI settings and MailPrint stops learning.
              </p>
            </div>
            <Switch id="mp-paused" checked={!s.paused} onCheckedChange={(on) => update.mutate({ paused: !on })} />
          </div>
          <SelectField
            id="mp-auto"
            label="Changes learned from your edits"
            value={s.auto_apply_mode}
            onChange={(e) => update.mutate({ auto_apply_mode: e.target.value })}
            options={[
              ["low_risk", "Apply small changes for me (greeting, sign-off, length…), I can undo"],
              ["off", "Always ask me first"],
            ]}
          />
          <SelectField
            id="mp-redact"
            label="Past emails used as examples"
            value={s.example_redaction}
            onChange={(e) => update.mutate({ example_redaction: e.target.value })}
            options={[
              ["cross_recipient", "Hide names, prices and dates, except for the same person (recommended)"],
              ["always", "Always hide names, prices and dates"],
              ["never", "Never hide (not recommended)"],
            ]}
          />
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>What MailPrint reads</CardTitle>
          <CardDescription>Only emails you sent. Anything matching these exclusions is skipped.</CardDescription>
        </CardHeader>
        <CardContent>
          <form
            className="flex flex-col gap-3"
            onSubmit={(e) => {
              e.preventDefault();
              update.mutate({
                lookback_days: Number(lookback) || 365,
                excluded_domains: lines(domains),
                excluded_contacts: lines(contacts),
                excluded_keywords: lines(keywords),
              });
            }}
          >
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="mp-lookback">How far back (days)</Label>
              <Input id="mp-lookback" type="number" min={30} max={730} className="w-32" value={lookback} onChange={(e) => setLookback(e.target.value)} />
            </div>
            <div className="grid gap-3 sm:grid-cols-3">
              <div className="flex flex-col gap-1.5">
                <Label htmlFor="mp-domains">Skip domains</Label>
                <Textarea id="mp-domains" rows={3} placeholder="lawfirm.com" value={domains} onChange={(e) => setDomains(e.target.value)} />
              </div>
              <div className="flex flex-col gap-1.5">
                <Label htmlFor="mp-contacts">Skip people</Label>
                <Textarea id="mp-contacts" rows={3} placeholder="doctor@clinic.com" value={contacts} onChange={(e) => setContacts(e.target.value)} />
              </div>
              <div className="flex flex-col gap-1.5">
                <Label htmlFor="mp-keywords">Skip emails mentioning</Label>
                <Textarea id="mp-keywords" rows={3} placeholder="confidential" value={keywords} onChange={(e) => setKeywords(e.target.value)} />
              </div>
            </div>
            <Button type="submit" size="sm" className="self-start" disabled={update.isPending}>
              {update.isPending ? "Saving…" : "Save"}
            </Button>
          </form>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Maintenance</CardTitle>
        </CardHeader>
        <CardContent className="flex flex-wrap gap-2">
          <Button variant="outline" size="sm" disabled={rescan.isPending} onClick={() => rescan.mutate()}>
            Re-scan sent mail
          </Button>
          <Button variant="outline" size="sm" disabled={rebuild.isPending} onClick={() => rebuild.mutate()}>
            Rebuild profile now
          </Button>
          <Button
            variant="outline"
            size="sm"
            disabled={reset.isPending}
            onClick={() => {
              if (window.confirm("Forget everything MailPrint learned? Values you set yourself are kept.")) reset.mutate();
            }}
          >
            Forget learned style
          </Button>
          <Button
            variant="ghost"
            size="sm"
            className="text-destructive"
            disabled={disable.isPending}
            onClick={() => {
              if (window.confirm("Switch MailPrint off and delete all its data? Your AI settings are not affected."))
                disable.mutate();
            }}
          >
            Switch off and delete data
          </Button>
        </CardContent>
      </Card>
      {error && <p className="text-sm text-destructive">{errorMessage(error)}</p>}
    </div>
  );
}
