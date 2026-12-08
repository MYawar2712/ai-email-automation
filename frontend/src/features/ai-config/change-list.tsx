import { Badge } from "@/components/ui/badge";

import { type Change, describePath, formatValue } from "./api";

export function ChangeList({ changes }: { changes: Change[] }) {
  if (changes.length === 0) {
    return <p className="text-sm text-muted-foreground">No changes.</p>;
  }
  return (
    <ul className="flex flex-col gap-1.5 text-sm">
      {changes.map((c, i) => (
        <li key={`${c.path}-${i}`} className="flex flex-wrap items-baseline gap-2">
          <Badge
            variant={c.kind === "removed" ? "destructive" : c.kind === "added" ? "secondary" : "outline"}
          >
            {c.kind}
          </Badge>
          <span className="font-medium">{describePath(c.path)}</span>
          {c.kind === "changed" && (
            <span className="text-muted-foreground">
              {formatValue(c.before)} → <span className="text-foreground">{formatValue(c.after)}</span>
            </span>
          )}
          {c.kind === "added" && <span>{formatValue(c.after)}</span>}
          {c.kind === "removed" && (
            <span className="text-muted-foreground line-through">{formatValue(c.before)}</span>
          )}
        </li>
      ))}
    </ul>
  );
}
