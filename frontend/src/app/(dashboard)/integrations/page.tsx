"use client";

import { Mail } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";

import { PageHeader } from "@/components/layout/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { useConnectGmail, useDisconnect, useIntegrations, useSyncNow } from "@/features/integrations/api";
import { errorMessage } from "@/lib/api";

const CONNECT_ERRORS: Record<string, string> = {
  expired: "The connection attempt expired. Please try again.",
  denied: "Google access was not granted.",
  signed_out: "You were signed out during the connection. Sign in and try again.",
  wrong_user: "The connection was started by a different account.",
  scope_denied: "Please tick the Gmail permission checkbox on Google's consent screen.",
  no_refresh_token:
    "Google did not return offline access. Remove the app at myaccount.google.com/permissions and connect again.",
  conflict: "This mailbox is already connected to another organization.",
  oauth_failed: "Google rejected the connection. Check the OAuth client settings.",
};

const STATUS: Record<string, { label: string; variant: "secondary" | "destructive" | "outline" }> = {
  connected: { label: "Connected", variant: "secondary" },
  reauth_required: { label: "Reconnect needed", variant: "destructive" },
  error: { label: "Error", variant: "destructive" },
};

function ConnectResult() {
  const params = useSearchParams();
  const connected = params.get("connected");
  const error = params.get("error");
  if (connected) {
    return (
      <p role="status" className="rounded-md bg-emerald-50 p-3 text-sm text-emerald-900 dark:bg-emerald-950/40 dark:text-emerald-200">
        Connected {connected}. New emails will be processed from now on.
      </p>
    );
  }
  if (error) {
    return (
      <p role="alert" className="rounded-md bg-destructive/10 p-3 text-sm text-destructive">
        {CONNECT_ERRORS[error] ?? `Could not connect Gmail (${error}).`}
      </p>
    );
  }
  return null;
}

export default function IntegrationsPage() {
  const data = useIntegrations();
  const connect = useConnectGmail();
  const sync = useSyncNow();
  const disconnect = useDisconnect();
  const [synced, setSynced] = useState<string | null>(null);
  const info = data.data;

  return (
    <div className="mx-auto flex max-w-3xl flex-col gap-4">
      <PageHeader title="Integrations" description="Connect the mailbox the assistant should read and reply from." />
      <Suspense>
        <ConnectResult />
      </Suspense>

      <Card>
        <CardHeader className="flex flex-row items-start justify-between gap-4">
          <div className="flex flex-col gap-1">
            <CardTitle className="flex items-center gap-2">
              <Mail className="size-4" /> Gmail
            </CardTitle>
            <CardDescription>
              Reads new mail in your inbox, saves replies as Gmail drafts and sends the ones you approve. Only mail that
              arrives after connecting is processed.
            </CardDescription>
          </div>
          <Button
            disabled={!info?.gmail_configured || connect.isPending}
            onClick={() => connect.mutate()}
          >
            {connect.isPending ? "Opening Google…" : info?.accounts.length ? "Reconnect" : "Connect Gmail"}
          </Button>
        </CardHeader>
        <CardContent className="flex flex-col gap-4">
          {info && !info.gmail_configured && (
            <p className="rounded-md bg-amber-50 p-3 text-sm text-amber-900 dark:bg-amber-950/40 dark:text-amber-200">
              Gmail isn&apos;t set up on the server yet. Add <code>GOOGLE_CLIENT_ID</code>,{" "}
              <code>GOOGLE_CLIENT_SECRET</code> and <code>TOKEN_ENCRYPTION_KEY</code> to <code>backend/.env</code> (see{" "}
              <code>docs/google-cloud-setup.md</code>) and restart the backend.
            </p>
          )}
          {connect.error && <p className="text-sm text-destructive">{errorMessage(connect.error)}</p>}
          {info?.accounts.map((a) => {
            const status = STATUS[a.status] ?? { label: a.status, variant: "outline" as const };
            return (
              <div key={a.id} className="flex flex-wrap items-center justify-between gap-3 rounded-lg border p-3">
                <div className="flex flex-col gap-1">
                  <span className="flex items-center gap-2 text-sm font-medium">
                    {a.email_address} <Badge variant={status.variant}>{status.label}</Badge>
                  </span>
                  <span className="text-xs text-muted-foreground">
                    {a.last_synced_at ? `Last checked ${new Date(a.last_synced_at).toLocaleString()}` : "Not synced yet"}
                    {" · "}
                    {info.push_configured && a.watch_expires_at ? "instant notifications on" : "checked every few minutes"}
                  </span>
                  {a.last_error && <span className="text-xs text-destructive">{a.last_error}</span>}
                </div>
                <div className="flex gap-2">
                  {a.status === "connected" && (
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={sync.isPending}
                      onClick={() => sync.mutate(a.id, { onSuccess: () => setSynced(a.id) })}
                    >
                      {synced === a.id ? "Checking…" : "Check now"}
                    </Button>
                  )}
                  <Button
                    variant="ghost"
                    size="sm"
                    className="text-destructive"
                    disabled={disconnect.isPending}
                    onClick={() => {
                      if (window.confirm(`Disconnect ${a.email_address}? The assistant will stop reading it.`)) {
                        disconnect.mutate(a.id);
                      }
                    }}
                  >
                    Disconnect
                  </Button>
                </div>
              </div>
            );
          })}
          {disconnect.error && <p className="text-sm text-destructive">{errorMessage(disconnect.error)}</p>}
        </CardContent>
      </Card>
    </div>
  );
}
