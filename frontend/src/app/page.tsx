import { SystemStatus } from "@/features/system/system-status";

export default function Home() {
  return (
    <main className="flex flex-1 flex-col items-center justify-center gap-8 bg-muted/40 p-8">
      <div className="text-center">
        <h1 className="text-2xl font-semibold tracking-tight">AI Email Automation</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Phase 0: infrastructure check. Features arrive in later phases.
        </p>
      </div>
      <SystemStatus />
    </main>
  );
}
