"use client";

import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";

import { useReadiness } from "./health";

function StatusBadge({ ok }: { ok: boolean }) {
  return <Badge variant={ok ? "secondary" : "destructive"}>{ok ? "Healthy" : "Down"}</Badge>;
}

export function SystemStatus() {
  const { data, isPending, isError } = useReadiness();

  return (
    <Card className="w-full max-w-lg">
      <CardHeader>
        <CardTitle>System status</CardTitle>
        <CardDescription>Live readiness of the backend services. Refreshes every 10s.</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        <Row label="API">
          {isPending ? (
            <Badge variant="outline">Checking…</Badge>
          ) : (
            <StatusBadge ok={!isError} />
          )}
        </Row>
        {isError && (
          <p className="text-sm text-muted-foreground">
            Cannot reach the backend. Is <code>docker compose up</code> running?
          </p>
        )}
        {data &&
          Object.entries(data.components).map(([name, c]) => (
            <Row key={name} label={name} detail={c.detail}>
              <StatusBadge ok={c.ok} />
            </Row>
          ))}
      </CardContent>
    </Card>
  );
}

function Row({
  label,
  detail,
  children,
}: {
  label: string;
  detail?: string;
  children: React.ReactNode;
}) {
  return (
    <div className="flex items-center justify-between gap-4 border-b pb-3 last:border-0 last:pb-0">
      <div>
        <p className="text-sm font-medium capitalize">{label}</p>
        {detail && <p className="text-xs text-muted-foreground">{detail}</p>}
      </div>
      {children}
    </div>
  );
}
