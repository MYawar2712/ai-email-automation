"use client";

import { PageHeader } from "@/components/layout/page-header";
import { useMe } from "@/features/auth/api";
import { SystemStatus } from "@/features/system/system-status";

export default function DashboardPage() {
  const me = useMe();
  const firstName = me.data?.user.full_name.split(" ")[0];
  return (
    <>
      <PageHeader
        title={firstName ? `Welcome, ${firstName}` : "Dashboard"}
        description="Email statistics appear here once Gmail is connected (Phase 3+)."
      />
      <SystemStatus />
    </>
  );
}
