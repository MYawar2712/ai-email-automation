"use client";

import { Fingerprint } from "lucide-react";
import Link from "next/link";

import { PageHeader } from "@/components/layout/page-header";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useAiConfig, useVersions } from "@/features/ai-config/api";
import { ConfigEditor } from "@/features/ai-config/config-editor";
import { HistoryPanel } from "@/features/ai-config/history-panel";
import { InstructionPanel } from "@/features/ai-config/instruction-panel";
import { PreviewPanel } from "@/features/ai-config/preview-panel";
import { ApiError } from "@/lib/api";

export default function AiSettingsPage() {
  const config = useAiConfig();
  const versions = useVersions();

  if (config.isPending) return <p className="text-sm text-muted-foreground">Loading…</p>;
  if (config.error) {
    return (
      <p role="alert" className="text-sm text-destructive">
        {config.error instanceof ApiError ? config.error.message : "Could not load settings."}
      </p>
    );
  }
  const { version, config: current } = config.data;
  const firstRun = version === 0;

  return (
    <div className="mx-auto flex max-w-4xl flex-col gap-6">
      <PageHeader
        title="AI settings"
        description={
          firstRun
            ? "Start by describing your business. You can fine-tune everything afterwards."
            : `How the AI writes for ${current.company.company_name || "your company"}. Version ${version}.`
        }
      />
      <Link
        href="/mailprint"
        className="flex items-center gap-3 rounded-lg border bg-primary/5 p-3 text-sm transition-colors hover:bg-primary/10"
      >
        <Fingerprint className="size-5 shrink-0 text-primary" />
        <span>
          <span className="font-medium">MailPrint</span>
          <span className="text-muted-foreground">
            {" "}
            can learn how you write from your sent emails. It works alongside these settings, and what you set here
            always wins.
          </span>
        </span>
      </Link>
      <Tabs defaultValue="instructions">
        <TabsList>
          <TabsTrigger value="instructions">Instructions</TabsTrigger>
          <TabsTrigger value="settings">All settings</TabsTrigger>
          <TabsTrigger value="try">Try it</TabsTrigger>
          <TabsTrigger value="history">History{versions.data?.length ? ` (${versions.data.length})` : ""}</TabsTrigger>
        </TabsList>
        <TabsContent value="instructions" className="pt-4">
          <InstructionPanel firstRun={firstRun} />
        </TabsContent>
        <TabsContent value="settings" className="pt-4">
          <ConfigEditor config={current} version={version} />
        </TabsContent>
        <TabsContent value="try" className="pt-4">
          <PreviewPanel />
        </TabsContent>
        <TabsContent value="history" className="pt-4">
          <HistoryPanel currentVersion={version} />
        </TabsContent>
      </Tabs>
    </div>
  );
}
