"use client";

import { Fingerprint, Lock, Mail, ShieldCheck, Sparkles } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { PageHeader } from "@/components/layout/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { type MailPrintOverview, useEnable, useMailPrint, useSuggestions } from "@/features/mailprint/api";
import { CalibrationPanel, ContactsPanel, EmailsPanel, HistoryPanel, SuggestionsPanel } from "@/features/mailprint/panels";
import { ProfilePanel } from "@/features/mailprint/profile-panel";
import { SettingsPanel } from "@/features/mailprint/settings-panel";
import { errorMessage } from "@/lib/api";

const STATUS: Record<string, { label: string; variant: "success" | "info" | "warning" | "destructive" | "muted" }> = {
  off: { label: "Off", variant: "muted" },
  scanning: { label: "Reading sent mail", variant: "info" },
  building: { label: "Building", variant: "info" },
  ready: { label: "Active", variant: "success" },
  needs_calibration: { label: "Needs a few examples", variant: "warning" },
  failed: { label: "Problem", variant: "destructive" },
};

function pct(v: number | null): string {
  return v == null ? "—" : `${Math.round(v * 100)}%`;
}

function Intro() {
  const enable = useEnable();
  const points = [
    { icon: Mail, text: "Reads only emails you sent (last 12 months, up to 3,000) to learn your greeting, sign-off, length and tone." },
    { icon: Sparkles, text: "Replies sound like you, and get closer every time you edit a draft." },
    { icon: Lock, text: "Your AI settings keep working. Anything you set by hand always wins over what's learned." },
    { icon: ShieldCheck, text: "Bodies are encrypted; names, prices and dates in examples are hidden. Switch off any time to delete everything." },
  ];
  return (
    <Card className="overflow-hidden">
      <div className="bg-brand-gradient px-6 py-8 text-white">
        <Fingerprint className="mb-3 size-8 opacity-90" />
        <h2 className="text-xl font-semibold">Teach the assistant to write like you</h2>
        <p className="mt-1 max-w-xl text-sm text-white/85">
          MailPrint learns your personal writing style from the emails you&apos;ve already sent. Use it on its own, with
          your AI settings, or not at all. It&apos;s your choice.
        </p>
      </div>
      <CardContent className="flex flex-col gap-4 pt-6">
        <ul className="flex flex-col gap-3">
          {points.map(({ icon: Icon, text }) => (
            <li key={text} className="flex gap-3 text-sm">
              <Icon className="mt-0.5 size-4 shrink-0 text-primary" />
              {text}
            </li>
          ))}
        </ul>
        {enable.error && <p className="text-sm text-destructive">{errorMessage(enable.error)}</p>}
        <div className="flex flex-wrap items-center gap-3">
          <Button disabled={enable.isPending} onClick={() => enable.mutate({})}>
            {enable.isPending ? "Starting…" : "Switch on MailPrint"}
          </Button>
          <span className="text-xs text-muted-foreground">By switching on, you allow MailPrint to read your sent mail.</span>
        </div>
      </CardContent>
    </Card>
  );
}

function StatusCard({ data }: { data: MailPrintOverview }) {
  const s = data.settings;
  const job = data.backfill;
  const busy = s.status === "scanning" || s.status === "building";
  const progress = job && job.estimate ? Math.min(100, Math.round((job.processed / job.estimate) * 100)) : 0;
  return (
    <Card>
      <CardContent className="flex flex-col gap-4 pt-6">
        {busy && (
          <div className="flex flex-col gap-2">
            <p className="text-sm">{s.status_detail ?? "Working…"}</p>
            <div className="h-2 overflow-hidden rounded-full bg-muted">
              <div
                className="h-full bg-primary transition-all"
                style={{ width: `${s.status === "building" ? 100 : Math.max(progress, 4)}%` }}
              />
            </div>
            <p className="text-xs text-muted-foreground">You can leave this page; it carries on in the background.</p>
          </div>
        )}
        {!busy && s.status_detail && <p className="text-sm text-muted-foreground">{s.status_detail}</p>}
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          {[
            ["Emails learned from", String(data.counts.learnable)],
            ["People", String(data.counts.contacts)],
            ["Drafts sent unedited", pct(data.kpis.unedited_share)],
            ["Drafts you rewrote", pct(data.kpis.rewrite_share)],
          ].map(([label, value]) => (
            <div key={label} className="rounded-lg border p-3">
              <p className="text-xs text-muted-foreground">{label}</p>
              <p className="text-lg font-semibold">{value}</p>
            </div>
          ))}
        </div>
      </CardContent>
    </Card>
  );
}

export default function MailPrintPage() {
  const query = useMailPrint();
  const data = query.data;
  const enabled = !!data?.settings.enabled;
  const suggestions = useSuggestions(enabled);
  const pending = suggestions.data?.filter((x) => x.status === "pending").length ?? 0;
  const [tab, setTab] = useState<string | null>(null);

  if (query.isPending) return <p className="text-sm text-muted-foreground">Loading…</p>;
  if (query.error || !data) {
    return (
      <div className="mx-auto max-w-3xl">
        <PageHeader title="MailPrint" />
        <p role="alert" className="text-sm text-destructive">
          {errorMessage(query.error)}{" "}
          <Link className="underline" href="/integrations">
            Connect Gmail
          </Link>
        </p>
      </div>
    );
  }
  const status = STATUS[data.settings.status] ?? { label: data.settings.status, variant: "muted" as const };
  const effective = data.settings.paused ? { label: "Paused", variant: "muted" as const } : status;
  const current = tab ?? (data.settings.status === "needs_calibration" ? "quiz" : "profile");

  return (
    <div className="mx-auto flex max-w-4xl flex-col gap-6">
      <PageHeader
        title="MailPrint"
        description={`Your personal writing style, learned from ${data.account.email}.`}
        actions={enabled ? <Badge variant={effective.variant}>{effective.label}</Badge> : undefined}
      />
      {!enabled ? (
        <Intro />
      ) : (
        <>
          <StatusCard data={data} />
          <Tabs value={current} onValueChange={(v) => setTab(String(v))}>
            <TabsList className="flex-wrap">
              <TabsTrigger value="profile">Profile</TabsTrigger>
              <TabsTrigger value="suggestions">Suggestions{pending ? ` (${pending})` : ""}</TabsTrigger>
              <TabsTrigger value="quiz">Quick setup</TabsTrigger>
              <TabsTrigger value="people">People</TabsTrigger>
              <TabsTrigger value="emails">Emails</TabsTrigger>
              <TabsTrigger value="history">History</TabsTrigger>
              <TabsTrigger value="settings">Settings</TabsTrigger>
            </TabsList>
            <TabsContent value="profile" className="pt-4">
              <ProfilePanel data={data} />
            </TabsContent>
            <TabsContent value="suggestions" className="pt-4">
              <SuggestionsPanel />
            </TabsContent>
            <TabsContent value="quiz" className="pt-4">
              <CalibrationPanel onDone={() => setTab("profile")} />
            </TabsContent>
            <TabsContent value="people" className="pt-4">
              <ContactsPanel />
            </TabsContent>
            <TabsContent value="emails" className="pt-4">
              <EmailsPanel />
            </TabsContent>
            <TabsContent value="history" className="pt-4">
              <HistoryPanel />
            </TabsContent>
            <TabsContent value="settings" className="pt-4">
              <SettingsPanel data={data} />
            </TabsContent>
          </Tabs>
          <Card>
            <CardHeader>
              <CardTitle className="text-sm">Works with your AI settings</CardTitle>
              <CardDescription>
                Company info, rules and instructions in{" "}
                <Link href="/ai-settings" className="underline">
                  AI settings
                </Link>{" "}
                always apply. MailPrint adds how you personally write. Where both set the same thing, the value you
                typed by hand wins.
              </CardDescription>
            </CardHeader>
          </Card>
        </>
      )}
    </div>
  );
}
