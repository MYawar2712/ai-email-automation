"use client";

import { Lock, LockOpen, Pencil } from "lucide-react";
import { useState } from "react";

import { SelectField } from "@/components/forms/select-field";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { errorMessage } from "@/lib/api";

import { type MailPrintOverview, type ProfileField, useLockField, useManageAll, useSetField } from "./api";

type Obj = Record<string, unknown>;
const FREQ = ["never", "rarely", "sometimes", "usually", "always"] as const;
const FREQ_OPTIONS = [["", "Not set"], ...FREQ.map((f) => [f, f[0].toUpperCase() + f.slice(1)] as const)] as const;
const FORMALITY = ["", "Very casual", "Casual", "Friendly but professional", "Professional", "Formal"];
const LIST_PATHS = new Set(["tone", "vocabulary.prefer", "vocabulary.avoid", "structure", "do_not"]);

const SOURCE: Record<string, { label: string; variant: "brand" | "info" | "success" | "muted" | "warning" }> = {
  user: { label: "Set by you", variant: "brand" },
  learned: { label: "Learned", variant: "info" },
  feedback: { label: "From your edits", variant: "success" },
  calibration: { label: "From quiz", variant: "warning" },
};

function asObj(v: unknown): Obj {
  return v && typeof v === "object" ? (v as Obj) : {};
}

function asList(v: unknown): string[] {
  return Array.isArray(v) ? v.map(String) : [];
}

export function formatValue(path: string, value: unknown): string {
  if (LIST_PATHS.has(path)) {
    const items = asList(value);
    return items.length ? items.join(" · ") : "—";
  }
  const o = asObj(value);
  switch (path) {
    case "formality":
      return typeof value === "number" ? `${value}/5 · ${FORMALITY[value]}` : "—";
    case "greeting":
    case "sign_off": {
      const variants = Array.isArray(o.variants) ? (o.variants as Obj[]) : [];
      const main = o.default ? `“${String(o.default)}”` : "None";
      return variants.length ? `${main} (+${variants.length} variations)` : main;
    }
    case "length":
      return o.words_max
        ? `${o.words_min}–${o.words_max} words${o.paragraphs_max ? `, up to ${o.paragraphs_max} paragraphs` : ""}`
        : "—";
    case "sentences": {
      const bits = [
        o.avg_words ? `~${Math.round(Number(o.avg_words))} words each` : "",
        o.contractions ? `contractions ${o.contractions}` : "",
        o.exclamations ? `exclamations ${o.exclamations}` : "",
      ].filter(Boolean);
      return bits.join(", ") || "—";
    }
    case "formatting": {
      const bits = [o.bullets ? `lists: ${o.bullets}` : "", o.emoji ? `emoji ${o.emoji}` : ""].filter(Boolean);
      return bits.join(", ") || "—";
    }
    default:
      return value ? String(value) : "—";
  }
}

function FieldEditor({
  field,
  onSave,
  onCancel,
  saving,
}: {
  field: ProfileField;
  onSave: (value: unknown) => void;
  onCancel: () => void;
  saving: boolean;
}) {
  const { path, value } = field;
  const o = asObj(value);
  const [text, setText] = useState(() => {
    if (LIST_PATHS.has(path)) return asList(value).join("\n");
    if (path === "greeting" || path === "sign_off") return String(o.default ?? "");
    if (path === "summary" || path === "spelling") return String(value ?? "");
    if (path === "formality") return value == null ? "" : String(value);
    return "";
  });
  const [a, setA] = useState(() =>
    path === "length" ? String(o.words_min ?? "") : path === "sentences" ? String(o.contractions ?? "") : String(o.bullets ?? ""),
  );
  const [b, setB] = useState(() =>
    path === "length" ? String(o.words_max ?? "") : path === "sentences" ? String(o.exclamations ?? "") : String(o.emoji ?? ""),
  );

  function build(): unknown {
    if (LIST_PATHS.has(path)) return text.split("\n").map((s) => s.trim()).filter(Boolean);
    switch (path) {
      case "greeting":
      case "sign_off":
        return { default: text.trim(), variants: o.variants ?? [] };
      case "formality":
        return text ? Number(text) : null;
      case "length":
        return { words_min: Number(a) || 0, words_max: Number(b) || 0, paragraphs_max: o.paragraphs_max ?? 0 };
      case "sentences":
        return { avg_words: o.avg_words ?? null, contractions: a || null, exclamations: b || null };
      case "formatting":
        return { bullets: a, emoji: b || null };
      default:
        return text.trim();
    }
  }

  const id = `edit-${path}`;
  return (
    <form
      className="mt-2 flex flex-col gap-2 rounded-lg bg-muted/40 p-3"
      onSubmit={(e) => {
        e.preventDefault();
        onSave(build());
      }}
    >
      {LIST_PATHS.has(path) && (
        <Textarea id={id} rows={4} value={text} onChange={(e) => setText(e.target.value)} aria-label={field.label} placeholder="One per line" />
      )}
      {(path === "greeting" || path === "sign_off" || path === "summary" || path === "spelling") && (
        <>
          <Input id={id} value={text} onChange={(e) => setText(e.target.value)} aria-label={field.label} />
          {path === "greeting" && (
            <p className="text-xs text-muted-foreground">Use {"{first_name}"} for the recipient&apos;s name, e.g. “Hi {"{first_name}"},”.</p>
          )}
        </>
      )}
      {path === "formality" && (
        <SelectField id={id} aria-label="Formality" value={text} onChange={(e) => setText(e.target.value)}
          options={FORMALITY.map((label, i) => [i ? String(i) : "", i ? `${i} · ${label}` : "Not set"] as const)} />
      )}
      {path === "length" && (
        <div className="flex items-center gap-2 text-sm">
          <Input aria-label="Minimum words" type="number" min={0} className="w-24" value={a} onChange={(e) => setA(e.target.value)} />
          to
          <Input aria-label="Maximum words" type="number" min={0} className="w-24" value={b} onChange={(e) => setB(e.target.value)} />
          words
        </div>
      )}
      {path === "sentences" && (
        <div className="grid grid-cols-2 gap-2">
          <SelectField id={`${id}-c`} label="Contractions (I'm, we'll)" value={a} onChange={(e) => setA(e.target.value)} options={FREQ_OPTIONS} />
          <SelectField id={`${id}-e`} label="Exclamation marks" value={b} onChange={(e) => setB(e.target.value)} options={FREQ_OPTIONS} />
        </div>
      )}
      {path === "formatting" && (
        <div className="grid grid-cols-2 gap-2">
          <Input aria-label="Lists" placeholder="e.g. bullets for 3+ items" value={a} onChange={(e) => setA(e.target.value)} />
          <SelectField id={`${id}-emoji`} aria-label="Emoji" value={b} onChange={(e) => setB(e.target.value)} options={FREQ_OPTIONS} />
        </div>
      )}
      <div className="flex gap-2">
        <Button type="submit" size="sm" disabled={saving}>{saving ? "Saving…" : "Save and lock"}</Button>
        <Button type="button" size="sm" variant="ghost" onClick={onCancel}>Cancel</Button>
      </div>
    </form>
  );
}

function FieldRow({ field, contextKey }: { field: ProfileField; contextKey: string }) {
  const [editing, setEditing] = useState(false);
  const setField = useSetField();
  const lock = useLockField();
  const source = field.from_ai_settings
    ? { label: "From AI settings", variant: "brand" as const }
    : field.source
      ? SOURCE[field.source] ?? { label: field.source, variant: "muted" as const }
      : { label: "Not learned yet", variant: "muted" as const };
  const error = setField.error ?? lock.error;

  return (
    <div className="border-b py-3 last:border-b-0">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0 flex-1">
          <p className="flex flex-wrap items-center gap-2 text-sm font-medium">
            {field.label}
            <Badge variant={source.variant}>{source.label}</Badge>
            {field.locked && !field.from_ai_settings && (
              <Badge variant="outline"><Lock /> Locked</Badge>
            )}
          </p>
          <p className="mt-0.5 break-words text-sm text-muted-foreground">{formatValue(field.path, field.value)}</p>
          {field.from_ai_settings && (
            <p className="mt-0.5 text-xs text-muted-foreground">Change it in AI settings, or set it here to override.</p>
          )}
        </div>
        <div className="flex gap-1">
          {field.set && !field.from_ai_settings && (
            <Button
              size="sm"
              variant="ghost"
              title={field.locked ? "Let MailPrint manage this" : "Lock: MailPrint won't change it"}
              disabled={lock.isPending}
              onClick={() => lock.mutate({ path: field.path, locked: !field.locked, context_key: contextKey })}
            >
              {field.locked ? <LockOpen className="size-4" /> : <Lock className="size-4" />}
              <span className="sr-only">{field.locked ? "Unlock" : "Lock"}</span>
            </Button>
          )}
          <Button size="sm" variant="ghost" onClick={() => setEditing((v) => !v)}>
            <Pencil className="size-4" /> Edit
          </Button>
        </div>
      </div>
      {editing && (
        <FieldEditor
          field={field}
          saving={setField.isPending}
          onCancel={() => setEditing(false)}
          onSave={(value) =>
            setField.mutate({ path: field.path, value, context_key: contextKey }, { onSuccess: () => setEditing(false) })
          }
        />
      )}
      {error && <p className="mt-1 text-xs text-destructive">{errorMessage(error)}</p>}
    </div>
  );
}

export function ProfilePanel({ data }: { data: MailPrintOverview }) {
  const manageAll = useManageAll();
  const anyLocked = data.profile.fields.some((f) => f.locked && !f.from_ai_settings);
  return (
    <div className="flex flex-col gap-4">
      <Card>
        <CardHeader className="flex flex-row items-start justify-between gap-4">
          <div className="flex flex-col gap-1">
            <CardTitle>How you write</CardTitle>
            <CardDescription>
              {data.profile.description || "Nothing learned yet."} Anything you edit here is locked and always wins over
              what MailPrint learns.
            </CardDescription>
          </div>
          {anyLocked && (
            <Button
              variant="outline"
              size="sm"
              disabled={manageAll.isPending}
              onClick={() => {
                if (window.confirm("Unlock every field so MailPrint can keep them up to date?")) manageAll.mutate();
              }}
            >
              Let MailPrint manage all
            </Button>
          )}
        </CardHeader>
        <CardContent>
          {data.profile.fields.map((f) => (
            <FieldRow key={f.path} field={f} contextKey="base" />
          ))}
        </CardContent>
      </Card>

      {data.contexts.length > 0 && (
        <Card>
          <CardHeader>
            <CardTitle>Who you&apos;re writing to</CardTitle>
            <CardDescription>
              Where you write differently to some people, those differences are used on top of your base style.
            </CardDescription>
          </CardHeader>
          <CardContent className="flex flex-col gap-4">
            {data.contexts.map((c) => (
              <div key={`${c.key}-${c.language}`} className="rounded-lg border p-3">
                <p className="text-sm font-medium">
                  {c.label} <span className="font-normal text-muted-foreground">· {c.emails} emails</span>
                </p>
                {c.fields.map((f) => (
                  <FieldRow key={f.path} field={f} contextKey={c.key} />
                ))}
              </div>
            ))}
          </CardContent>
        </Card>
      )}
    </div>
  );
}
