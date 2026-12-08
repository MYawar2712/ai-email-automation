import { Badge } from "@/components/ui/badge";

export const EMAIL_STATUSES = [
  ["received", "Queued"],
  ["processing", "Processing"],
  ["awaiting_approval", "Needs approval"],
  ["escalated", "Needs attention"],
  ["scheduled", "Sending soon"],
  ["drafted", "Draft in Gmail"],
  ["sent", "Replied"],
  ["ignored", "No reply needed"],
  ["skipped", "Filtered"],
  ["failed", "Failed"],
] as const;

const LABELS: Record<string, string> = Object.fromEntries(EMAIL_STATUSES);

const VARIANT: Record<string, "default" | "secondary" | "destructive" | "outline"> = {
  awaiting_approval: "default",
  escalated: "destructive",
  failed: "destructive",
  scheduled: "default",
  sent: "secondary",
};

export function StatusBadge({ status }: { status: string }) {
  return <Badge variant={VARIANT[status] ?? "outline"}>{LABELS[status] ?? status}</Badge>;
}

export function categoryLabel(key: string | null | undefined): string {
  if (!key) return "—";
  return key.replace(/_/g, " ").replace(/^\w/, (c) => c.toUpperCase());
}

export function formatWhen(iso: string): string {
  const date = new Date(iso);
  const sameDay = date.toDateString() === new Date().toDateString();
  return sameDay
    ? date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
    : date.toLocaleDateString([], { day: "numeric", month: "short" });
}
