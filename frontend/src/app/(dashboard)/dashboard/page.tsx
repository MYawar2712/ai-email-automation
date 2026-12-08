"use client";

import Link from "next/link";

import { PageHeader } from "@/components/layout/page-header";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { useMe } from "@/features/auth/api";
import { useStats } from "@/features/emails/api";
import { categoryLabel } from "@/features/emails/status";
import { useIntegrations } from "@/features/integrations/api";
import { SystemStatus } from "@/features/system/system-status";

function Stat({ label, value, href, hint }: { label: string; value: number | undefined; href?: string; hint?: string }) {
  const body = (
    <Card className={href ? "transition-colors hover:bg-muted/40" : undefined}>
      <CardHeader className="gap-1">
        <CardDescription>{label}</CardDescription>
        <CardTitle className="text-2xl tabular-nums">{value ?? "–"}</CardTitle>
        {hint && <p className="text-xs text-muted-foreground">{hint}</p>}
      </CardHeader>
    </Card>
  );
  return href ? <Link href={href}>{body}</Link> : body;
}

export default function DashboardPage() {
  const me = useMe();
  const stats = useStats();
  const integrations = useIntegrations();
  const firstName = me.data?.user.full_name.split(" ")[0];
  const s = stats.data;
  const categories = Object.entries(s?.by_category_7d ?? {}).sort((a, b) => b[1] - a[1]);
  const max = categories[0]?.[1] ?? 1;
  const noMailbox = integrations.data && integrations.data.accounts.length === 0;

  return (
    <div className="flex flex-col gap-6">
      <PageHeader title={firstName ? `Welcome, ${firstName}` : "Dashboard"} description="The last 7 days at a glance." />

      {noMailbox && (
        <Card>
          <CardHeader>
            <CardTitle>Get started</CardTitle>
            <CardDescription>
              1. Describe your business in{" "}
              <Link className="underline" href="/ai-settings">
                AI settings
              </Link>
              . 2. Optionally upload documents to the{" "}
              <Link className="underline" href="/knowledge-base">
                knowledge base
              </Link>
              . 3.{" "}
              <Link className="underline" href="/integrations">
                Connect Gmail
              </Link>
              . Replies then wait for your approval until you allow automatic sending.
            </CardDescription>
          </CardHeader>
        </Card>
      )}

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Stat label="Waiting for your approval" value={s?.awaiting_approval} href="/approvals" />
        <Stat label="Emails received" value={s?.received_7d} href="/inbox" hint={s ? `${s.skipped_7d} filtered out` : undefined} />
        <Stat label="Replies sent" value={s?.replied_7d} hint={s ? `${s.auto_sent_7d} automatically` : undefined} />
        <Stat label="Failed" value={s?.failed} href="/inbox" hint={s?.scheduled ? `${s.scheduled} sending soon` : undefined} />
      </div>

      {categories.length > 0 && (
        <Card>
          <CardHeader>
            <CardTitle>What people wrote about</CardTitle>
          </CardHeader>
          <CardContent className="flex flex-col gap-2">
            {categories.map(([key, count]) => (
              <div key={key} className="grid grid-cols-[10rem_1fr_2rem] items-center gap-3 text-sm">
                <span className="truncate">{categoryLabel(key)}</span>
                <div className="h-2 rounded-full bg-muted">
                  <div className="h-2 rounded-full bg-primary" style={{ width: `${(count / max) * 100}%` }} />
                </div>
                <span className="text-right tabular-nums text-muted-foreground">{count}</span>
              </div>
            ))}
          </CardContent>
        </Card>
      )}

      <SystemStatus />
    </div>
  );
}
