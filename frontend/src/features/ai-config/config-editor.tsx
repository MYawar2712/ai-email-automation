"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { Plus, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";
import {
  Controller,
  type UseFormReturn,
  useFieldArray,
  useForm,
  useWatch,
} from "react-hook-form";

import { SelectField } from "@/components/forms/select-field";
import { TextField } from "@/components/forms/text-field";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { ApiError } from "@/lib/api";

import { type AiConfig, aiConfigSchema, LENGTHS, RULE_KINDS, TONES, useSaveConfig } from "./api";

type Form = UseFormReturn<AiConfig>;

function newId() {
  return crypto.randomUUID();
}

function slugify(name: string) {
  const slug = name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "");
  return (/^[a-z]/.test(slug) ? slug : `c_${slug}`).slice(0, 50);
}

export function ConfigEditor({ config, version }: { config: AiConfig; version: number }) {
  const form = useForm<AiConfig>({ resolver: zodResolver(aiConfigSchema), defaultValues: config });
  const save = useSaveConfig();
  const [message, setMessage] = useState<string | null>(null);
  const { reset } = form;

  useEffect(() => {
    reset(config);
  }, [config, reset]);

  async function onSubmit(data: AiConfig) {
    setMessage(null);
    const result = await save.mutateAsync({ base_version: version, config: data }).catch(() => null);
    if (result) {
      setMessage(
        result.changes.length === 0
          ? "No changes to save."
          : `Saved ${result.changes.length} change(s) as version ${result.version}.`,
      );
    }
  }

  return (
    <form onSubmit={form.handleSubmit(onSubmit)} className="flex flex-col gap-6" noValidate>
      <CompanySection form={form} />
      <ProductsSection form={form} />
      <CommunicationSection form={form} />
      <CategoriesSection form={form} />
      <RulesSection form={form} />
      <ListSection
        form={form}
        name="blocked_phrases"
        title="Blocked phrases"
        description="Exact words or phrases a reply must never contain. Checked by code, not AI."
        placeholder="e.g. guaranteed results"
      />
      <ListSection
        form={form}
        name="instructions"
        title="Additional instructions"
        description="General guidance that doesn't fit anywhere else."
        placeholder="e.g. Mention our free 14-day trial when relevant."
        multiline
      />
      <div className="sticky bottom-0 -mx-6 flex flex-wrap items-center gap-3 border-t bg-background/95 px-6 py-3 backdrop-blur">
        <Button type="submit" disabled={save.isPending || !form.formState.isDirty}>
          {save.isPending ? "Saving…" : "Save changes"}
        </Button>
        <Button
          type="button"
          variant="ghost"
          disabled={!form.formState.isDirty}
          onClick={() => form.reset(config)}
        >
          Undo edits
        </Button>
        {save.error && (
          <span role="alert" className="text-sm text-destructive">
            {save.error instanceof ApiError ? save.error.message : "Could not save."}
          </span>
        )}
        {Object.keys(form.formState.errors).length > 0 && (
          <span role="alert" className="text-sm text-destructive">
            Fix the highlighted fields first.
          </span>
        )}
        {message && (
          <span role="status" className="text-sm text-muted-foreground">
            {message}
          </span>
        )}
      </div>
    </form>
  );
}

function Section({
  title,
  description,
  children,
}: {
  title: string;
  description?: string;
  children: React.ReactNode;
}) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>{title}</CardTitle>
        {description && <CardDescription>{description}</CardDescription>}
      </CardHeader>
      <CardContent className="flex flex-col gap-4">{children}</CardContent>
    </Card>
  );
}

function TextAreaField({
  id,
  label,
  form,
  name,
  rows = 3,
}: {
  id: string;
  label: string;
  form: Form;
  name: Parameters<Form["register"]>[0];
  rows?: number;
}) {
  return (
    <div className="flex flex-col gap-1.5">
      <Label htmlFor={id}>{label}</Label>
      <Textarea id={id} rows={rows} {...form.register(name)} />
    </div>
  );
}

function CompanySection({ form }: { form: Form }) {
  const e = form.formState.errors.company;
  return (
    <Section title="Company" description="Who you are. The AI only states facts written here or in your knowledge base.">
      <div className="grid gap-4 sm:grid-cols-2">
        <TextField id="company_name" label="Company name" registration={form.register("company.company_name")} error={e?.company_name} />
        <TextField id="industry" label="Industry" registration={form.register("company.industry")} error={e?.industry} />
        <TextField id="business_type" label="Business type" registration={form.register("company.business_type")} error={e?.business_type} />
        <TextField id="website" label="Website" registration={form.register("company.website")} error={e?.website} />
      </div>
      <TextAreaField id="description" label="What the company does" form={form} name="company.description" rows={4} />
      <TextAreaField id="target_audience" label="Target audience" form={form} name="company.target_audience" />
    </Section>
  );
}

function ProductsSection({ form }: { form: Form }) {
  const { fields, append, remove } = useFieldArray({ control: form.control, name: "products" });
  return (
    <Section title="Products and services" description="Don't add prices unless you want the AI to quote them.">
      {fields.length === 0 && <p className="text-sm text-muted-foreground">None yet.</p>}
      {fields.map((field, i) => (
        <div key={field.id} className="grid gap-2 rounded-lg border p-3 sm:grid-cols-[1fr_2fr_auto]">
          <Input aria-label="Product name" placeholder="Name" {...form.register(`products.${i}.name`)} aria-invalid={!!form.formState.errors.products?.[i]?.name || undefined} />
          <Input aria-label="Product description" placeholder="Short description" {...form.register(`products.${i}.description`)} />
          <Button type="button" variant="ghost" size="icon" aria-label="Remove product" onClick={() => remove(i)}>
            <Trash2 />
          </Button>
        </div>
      ))}
      <Button type="button" variant="outline" className="self-start" onClick={() => append({ id: newId(), name: "", description: "" })}>
        <Plus /> Add product or service
      </Button>
    </Section>
  );
}

function SwitchRow({ form, name, label }: { form: Form; name: "communication.avoid_jargon" | "communication.use_emojis"; label: string }) {
  return (
    <Controller
      control={form.control}
      name={name}
      render={({ field }) => (
        <label className="flex items-center justify-between gap-4 text-sm">
          {label}
          <Switch checked={field.value} onCheckedChange={(v) => field.onChange(v)} />
        </label>
      )}
    />
  );
}

function CommunicationSection({ form }: { form: Form }) {
  const mode = useWatch({ control: form.control, name: "communication.language_mode" });
  return (
    <Section title="Communication style" description="Defaults for every reply. Categories can override tone and length.">
      <div className="grid gap-4 sm:grid-cols-2">
        <SelectField id="tone" label="Tone" options={TONES} {...form.register("communication.tone")} />
        <SelectField id="length" label="Response length" options={LENGTHS} {...form.register("communication.response_length")} />
        <TextField id="greeting" label="Greeting" placeholder="e.g. Hi {first name}," registration={form.register("communication.greeting")} />
        <TextField id="sign_off" label="Sign-off" placeholder="e.g. Best regards," registration={form.register("communication.sign_off")} />
        <SelectField
          id="language_mode"
          label="Reply language"
          options={[["match_sender", "Match the sender's language"], ["fixed", "Always use one language"]]}
          {...form.register("communication.language_mode")}
        />
        {mode === "fixed" && <TextField id="fixed_language" label="Language" registration={form.register("communication.fixed_language")} />}
      </div>
      <TextAreaField id="signature" label="Signature (added to every reply)" form={form} name="communication.signature" />
      <div className="flex flex-col gap-3">
        <SwitchRow form={form} name="communication.avoid_jargon" label="Avoid jargon" />
        <SwitchRow form={form} name="communication.use_emojis" label="Allow emojis" />
      </div>
    </Section>
  );
}

function CategoriesSection({ form }: { form: Form }) {
  const { fields, append, remove } = useFieldArray({ control: form.control, name: "categories" });
  const [newName, setNewName] = useState("");
  const keys = useWatch({ control: form.control, name: "categories" }) ?? [];

  function addCategory() {
    const key = slugify(newName);
    if (!newName.trim() || keys.some((c) => c.key === key)) return;
    append({
      key,
      name: newName.trim(),
      description: "",
      is_default: false,
      enabled: true,
      tone_override: null,
      length_override: null,
      instructions: "",
    });
    setNewName("");
  }

  return (
    <Section title="Email categories" description="Turn categories off, or give one its own tone, length and instructions.">
      {fields.map((field, i) => (
        <details key={field.id} className="rounded-lg border">
          <summary className="flex cursor-pointer items-center justify-between gap-3 p-3 text-sm">
            <span className="font-medium">{field.name}</span>
            <Controller
              control={form.control}
              name={`categories.${i}.enabled`}
              render={({ field: f }) => (
                <span onClick={(e) => e.stopPropagation()} className="flex items-center gap-2 text-xs text-muted-foreground">
                  {f.value ? "On" : "Off"}
                  <Switch checked={f.value} onCheckedChange={(v) => f.onChange(v)} aria-label={`Enable ${field.name}`} />
                </span>
              )}
            />
          </summary>
          <div className="flex flex-col gap-3 border-t p-3">
            <TextAreaField id={`cat-desc-${i}`} label="What belongs here" form={form} name={`categories.${i}.description`} rows={2} />
            <div className="grid gap-3 sm:grid-cols-2">
              <Controller
                control={form.control}
                name={`categories.${i}.tone_override`}
                render={({ field: f }) => (
                  <SelectField id={`cat-tone-${i}`} label="Tone" options={TONES} emptyLabel="Use default" value={f.value ?? ""} onChange={(e) => f.onChange(e.target.value || null)} />
                )}
              />
              <Controller
                control={form.control}
                name={`categories.${i}.length_override`}
                render={({ field: f }) => (
                  <SelectField id={`cat-len-${i}`} label="Length" options={LENGTHS} emptyLabel="Use default" value={f.value ?? ""} onChange={(e) => f.onChange(e.target.value || null)} />
                )}
              />
            </div>
            <TextAreaField id={`cat-instr-${i}`} label="Instructions for this category" form={form} name={`categories.${i}.instructions`} rows={2} />
            {!field.is_default && (
              <Button type="button" variant="ghost" className="self-start" onClick={() => remove(i)}>
                <Trash2 /> Remove category
              </Button>
            )}
          </div>
        </details>
      ))}
      <div className="flex gap-2">
        <Input value={newName} onChange={(e) => setNewName(e.target.value)} placeholder="New category name" aria-label="New category name" />
        <Button type="button" variant="outline" onClick={addCategory} disabled={!newName.trim()}>
          <Plus /> Add
        </Button>
      </div>
    </Section>
  );
}

function RulesSection({ form }: { form: Form }) {
  const { fields, append, remove } = useFieldArray({ control: form.control, name: "rules" });
  const categories = useWatch({ control: form.control, name: "categories" }) ?? [];
  const categoryOptions = categories.map((c) => [c.key, c.name] as const);
  return (
    <Section title="Business rules" description="NEVER rules are absolute. Scope a rule to one category if it only applies there.">
      {fields.length === 0 && <p className="text-sm text-muted-foreground">No rules yet.</p>}
      {fields.map((field, i) => (
        <div key={field.id} className="grid gap-2 rounded-lg border p-3 sm:grid-cols-[8rem_1fr_12rem_auto]">
          <SelectField id={`rule-kind-${i}`} aria-label="Rule type" options={RULE_KINDS} {...form.register(`rules.${i}.kind`)} />
          <Input aria-label="Rule" placeholder="e.g. Promise discounts without approval" {...form.register(`rules.${i}.text`)} aria-invalid={!!form.formState.errors.rules?.[i]?.text || undefined} />
          <Controller
            control={form.control}
            name={`rules.${i}.category_key`}
            render={({ field: f }) => (
              <SelectField id={`rule-cat-${i}`} aria-label="Applies to" options={categoryOptions} emptyLabel="All categories" value={f.value ?? ""} onChange={(e) => f.onChange(e.target.value || null)} />
            )}
          />
          <Button type="button" variant="ghost" size="icon" aria-label="Remove rule" onClick={() => remove(i)}>
            <Trash2 />
          </Button>
        </div>
      ))}
      <Button type="button" variant="outline" className="self-start" onClick={() => append({ id: newId(), kind: "never", text: "", category_key: null })}>
        <Plus /> Add rule
      </Button>
    </Section>
  );
}

function ListSection({
  form,
  name,
  title,
  description,
  placeholder,
  multiline,
}: {
  form: Form;
  name: "blocked_phrases" | "instructions";
  title: string;
  description: string;
  placeholder: string;
  multiline?: boolean;
}) {
  const values = useWatch({ control: form.control, name }) ?? [];
  const [draft, setDraft] = useState("");
  function set(next: string[]) {
    form.setValue(name, next, { shouldDirty: true, shouldValidate: true });
  }
  return (
    <Section title={title} description={description}>
      {values.length > 0 && (
        <ul className="flex flex-col gap-2">
          {values.map((v, i) => (
            <li key={`${v}-${i}`} className="flex items-start justify-between gap-2 rounded-lg border p-2 pl-3 text-sm">
              <span className="whitespace-pre-wrap">{v}</span>
              <Button type="button" variant="ghost" size="icon" aria-label={`Remove ${v}`} onClick={() => set(values.filter((_, j) => j !== i))}>
                <Trash2 />
              </Button>
            </li>
          ))}
        </ul>
      )}
      <div className="flex items-start gap-2">
        {multiline ? (
          <Textarea value={draft} onChange={(e) => setDraft(e.target.value)} placeholder={placeholder} rows={2} aria-label={`New ${title}`} />
        ) : (
          <Input value={draft} onChange={(e) => setDraft(e.target.value)} placeholder={placeholder} aria-label={`New ${title}`} />
        )}
        <Button
          type="button"
          variant="outline"
          disabled={!draft.trim()}
          onClick={() => {
            set([...values, draft.trim()]);
            setDraft("");
          }}
        >
          <Plus /> Add
        </Button>
      </div>
    </Section>
  );
}
