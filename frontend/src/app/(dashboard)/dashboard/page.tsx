"use client";

import { AlertTriangle, ArrowRight, CheckCheck, Inbox, type LucideIcon, Send } from "lucide-react";
import Link from "next/link";

import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { useMe } from "@/features/auth/api";
import { useStats } from "@/features/emails/api";
import { categoryLabel } from "@/features/emails/status";
import { useIntegrations } from "@/features/integrations/api";
import { SystemStatus } from "@/features/system/system-status";

const TONES = {
  brand: "bg-primary/10 text-primary",
  info: "bg-info/10 text-info",
  success: "bg-success/12 text-success",
  danger: "bg-destructive/10 text-destructive",
} as const;

function Stat({
  label,
  value,
  href,
  hint,
  icon: Icon,
  tone,
}: {
  label: string;
  value: number | undefined;
  href?: string;
  hint?: string;
  icon: LucideIcon;
  tone: keyof typeof TONES;
}) {
  const body = (
    <Card className={`h-full ${href ? "transition-all hover:-translate-y-0.5 hover:shadow-md" : ""}`}>
      <CardContent className="flex items-start justify-between gap-3">
        <div className="flex flex-col gap-1">
          <p className="text-sm text-muted-foreground">{label}</p>
          <p className="text-3xl font-semibold tabular-nums tracking-tight">{value ?? "–"}</p>
          {hint && <p className="text-xs text-muted-foreground">{hint}</p>}
        </div>
        <span className={`flex size-10 shrink-0 items-center justify-center rounded-xl ${TONES[tone]}`}>
          <Icon className="size-5" aria-hidden />
        </span>
      </CardContent>
    </Card>
  );
  return href ? (
    <Link href={href} className="rounded-xl focus-visible:outline-2 focus-visible:outline-ring">
      {body}
    </Link>
  ) : (
    body
  );
}

function greeting() {
  const hour = new Date().getHours();
  if (hour < 12) return "Good morning";
  if (hour < 18) return "Good afternoon";
  return "Good evening";
}

const STEPS = [
  { href: "/ai-settings", title: "Describe your business", text: "Tone, products, rules and things to never say." },
  { href: "/knowledge-base", title: "Add your documents", text: "FAQs and price lists the assistant can quote from." },
  { href: "/integrations", title: "Connect Gmail", text: "Replies wait for your approval until you allow auto-send." },
];

export default function DashboardPage() {
  const me = useMe();
  const stats = useStats();
  const integrations = useIntegrations();
  const firstName = me.data?.user.full_name.split(" ")[0];
  const s = stats.data;
  const categories = Object.entries(s?.by_category_7d ?? {}).sort((a, b) => b[1] - a[1]);
  const max = categories[0]?.[1] ?? 1;
  const account = integrations.data?.accounts[0];
  const waiting = s?.awaiting_approval ?? 0;

  return (
    <div className="flex flex-col gap-6">
      <section className="bg-brand-gradient relative overflow-hidden rounded-2xl p-6 text-white shadow-lg shadow-primary/20 sm:p-8">
        <div className="pointer-events-none absolute -top-16 -right-10 size-56 rounded-full bg-white/10 blur-2xl" aria-hidden />
        <div className="pointer-events-none absolute -bottom-20 left-1/3 size-48 rounded-full bg-white/10 blur-2xl" aria-hidden />
        <div className="relative flex flex-wrap items-end justify-between gap-4">
          <div>
            <p className="text-sm text-white/75">{greeting()}</p>
            <h1 className="mt-1 text-2xl font-semibold tracking-tight sm:text-3xl">
              {firstName ? `Welcome back, ${firstName}` : "Welcome back"}
            </h1>
            <p className="mt-2 max-w-md text-sm text-white/80">
              {account
                ? `Watching ${account.email_address}. Here's what happened in the last 7 days.`
                : "Connect your Gmail and the assistant starts drafting replies for you."}
            </p>
          </div>
          {waiting > 0 ? (
            <Link
              href="/approvals"
              className="inline-flex items-center gap-2 rounded-lg bg-white px-4 py-2 text-sm font-medium text-primary shadow-sm transition-transform hover:scale-[1.02]"
            >
              Review {waiting} {waiting === 1 ? "draft" : "drafts"} <ArrowRight className="size-4" aria-hidden />
            </Link>
          ) : account ? (
            <span className="inline-flex items-center gap-2 rounded-lg bg-white/15 px-4 py-2 text-sm font-medium backdrop-blur">
              <CheckCheck className="size-4" aria-hidden /> You&apos;re all caught up
            </span>
          ) : (
            <Link
              href="/integrations"
              className="inline-flex items-center gap-2 rounded-lg bg-white px-4 py-2 text-sm font-medium text-primary shadow-sm transition-transform hover:scale-[1.02]"
            >
              Connect Gmail <ArrowRight className="size-4" aria-hidden />
            </Link>
          )}
        </div>
      </section>

      {integrations.data && !account && (
        <div className="grid gap-4 sm:grid-cols-3">
          {STEPS.map((step, i) => (
            <Link key={step.href} href={step.href}>
              <Card className="h-full transition-all hover:-translate-y-0.5 hover:shadow-md">
                <CardHeader>
                  <span className="flex size-7 items-center justify-center rounded-full bg-primary/10 text-xs font-semibold text-primary">
                    {i + 1}
                  </span>
                  <CardTitle className="mt-2">{step.title}</CardTitle>
                  <CardDescription>{step.text}</CardDescription>
                </CardHeader>
              </Card>
            </Link>
          ))}
        </div>
      )}

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Stat label="Waiting for approval" value={s?.awaiting_approval} href="/approvals" icon={CheckCheck} tone="brand" />
        <Stat
          label="Emails received"
          value={s?.received_7d}
          href="/inbox"
          hint={s ? `${s.skipped_7d} filtered out` : undefined}
          icon={Inbox}
          tone="info"
        />
        <Stat
          label="Replies sent"
          value={s?.replied_7d}
          hint={s ? `${s.auto_sent_7d} automatically` : undefined}
          icon={Send}
          tone="success"
        />
        <Stat
          label="Failed"
          value={s?.failed}
          href="/inbox?status=failed"
          hint={s?.scheduled ? `${s.scheduled} sending soon` : "Nothing stuck"}
          icon={AlertTriangle}
          tone="danger"
        />
      </div>

      <div className="grid gap-4 lg:grid-cols-[1fr_22rem]">
        <Card>
          <CardHeader>
            <CardTitle>What people wrote about</CardTitle>
            <CardDescription>Emails by category, last 7 days.</CardDescription>
          </CardHeader>
          <CardContent className="flex flex-col gap-3">
            {categories.length === 0 ? (
              <div className="flex flex-col items-center gap-2 rounded-xl border border-dashed py-10 text-center">
                <Inbox className="size-6 text-muted-foreground" aria-hidden />
                <p className="text-sm font-medium">No emails yet</p>
                <p className="max-w-xs text-xs text-muted-foreground">
                  New mail shows up here within a couple of minutes of arriving in your inbox.
                </p>
              </div>
            ) : (
              categories.map(([key, count]) => (
                <div key={key} className="grid grid-cols-[9rem_1fr_2.5rem] items-center gap-3 text-sm">
                  <span className="truncate">{categoryLabel(key)}</span>
                  <div className="h-2.5 rounded-full bg-muted">
                    <div className="bg-brand-gradient h-2.5 rounded-full" style={{ width: `${Math.max((count / max) * 100, 4)}%` }} />
                  </div>
                  <span className="text-right font-medium tabular-nums">{count}</span>
                </div>
              ))
            )}
          </CardContent>
        </Card>
        <SystemStatus />
      </div>
    </div>
  );
}
