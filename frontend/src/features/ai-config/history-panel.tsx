"use client";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { ApiError } from "@/lib/api";

import { useRestoreVersion, useVersions } from "./api";
import { ChangeList } from "./change-list";

const SOURCE_LABEL: Record<string, string> = {
  manual: "Edited",
  interpreter: "From instructions",
  rollback: "Restored",
};

export function HistoryPanel({ currentVersion }: { currentVersion: number }) {
  const versions = useVersions();
  const restore = useRestoreVersion();

  if (versions.isPending) return <p className="text-sm text-muted-foreground">Loading…</p>;
  if (!versions.data?.length) {
    return <p className="text-sm text-muted-foreground">No saved versions yet.</p>;
  }
  return (
    <div className="flex flex-col gap-4">
      {restore.error && (
        <p role="alert" className="text-sm text-destructive">
          {restore.error instanceof ApiError ? restore.error.message : "Could not restore."}
        </p>
      )}
      {versions.data.map((v) => (
        <Card key={v.version}>
          <CardHeader className="flex flex-row items-start justify-between gap-4">
            <div className="flex flex-col gap-1">
              <CardTitle className="flex items-center gap-2">
                Version {v.version}
                <Badge variant="outline">{SOURCE_LABEL[v.source] ?? v.source}</Badge>
                {v.version === currentVersion && <Badge>current</Badge>}
              </CardTitle>
              <p className="text-xs text-muted-foreground">
                {new Date(v.created_at).toLocaleString()} · {v.summary}
              </p>
            </div>
            {v.version !== currentVersion && (
              <Button
                variant="outline"
                size="sm"
                disabled={restore.isPending}
                onClick={() => restore.mutate({ version: v.version, base_version: currentVersion })}
              >
                Restore
              </Button>
            )}
          </CardHeader>
          <CardContent>
            <ChangeList changes={v.changes} />
          </CardContent>
        </Card>
      ))}
    </div>
  );
}
