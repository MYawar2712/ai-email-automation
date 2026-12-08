import { Suspense } from "react";

import { AppShell } from "@/components/layout/app-shell";

export default function DashboardLayout({ children }: { children: React.ReactNode }) {
  // The shell reads the current URL; on dynamic routes (e.g. /inbox/[id]) that is only known at
  // request time, so it streams in behind this boundary instead of blocking prerendering.
  return (
    <Suspense fallback={<div className="flex-1" />}>
      <AppShell>{children}</AppShell>
    </Suspense>
  );
}
