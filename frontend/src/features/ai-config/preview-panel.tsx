"use client";

import { useState } from "react";

import { TextField } from "@/components/forms/text-field";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { ApiError } from "@/lib/api";

import { usePreview } from "./api";

const SAMPLE = {
  sender_name: "Sam Carter",
  subject: "Pricing for SEO",
  body: "Hi,\n\nWe're a small bakery looking to improve our Google ranking. How much do you charge for SEO, and can you give us a discount if we sign up for a year?\n\nThanks,\nSam",
};

export function PreviewPanel() {
  const [form, setForm] = useState(SAMPLE);
  const preview = usePreview();
  const result = preview.data;

  return (
    <div className="grid gap-6 lg:grid-cols-2">
      <Card>
        <CardHeader>
          <CardTitle>Try it</CardTitle>
          <CardDescription>
            Paste a sample email to see the reply your current settings produce. Nothing is stored or sent.
          </CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-3">
          <TextField
            id="pv-name"
            label="Sender name"
            value={form.sender_name}
            onChange={(e) => setForm({ ...form, sender_name: e.target.value })}
          />
          <TextField
            id="pv-subject"
            label="Subject"
            value={form.subject}
            onChange={(e) => setForm({ ...form, subject: e.target.value })}
          />
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="pv-body">Email</Label>
            <Textarea
              id="pv-body"
              rows={9}
              value={form.body}
              onChange={(e) => setForm({ ...form, body: e.target.value })}
            />
          </div>
          <Button
            className="self-start"
            onClick={() => preview.mutate(form)}
            disabled={!form.body.trim() || preview.isPending}
          >
            {preview.isPending ? "Writing reply…" : "Generate reply"}
          </Button>
          {preview.error && (
            <p role="alert" className="text-sm text-destructive">
              {preview.error instanceof ApiError ? preview.error.message : "Something went wrong."}
            </p>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Reply</CardTitle>
          {result && (
            <div className="flex flex-wrap gap-1.5 pt-1">
              <Badge variant="outline">{result.classification.category_key.replace(/_/g, " ")}</Badge>
              <Badge variant="outline">{Math.round(result.classification.confidence * 100)}% sure</Badge>
              <Badge variant="outline">{result.classification.sentiment}</Badge>
              <Badge variant="outline">{result.classification.language}</Badge>
              {result.classification.needs_human && <Badge variant="destructive">needs a human</Badge>}
            </div>
          )}
        </CardHeader>
        <CardContent className="flex flex-col gap-3 text-sm">
          {!result && !preview.isPending && (
            <p className="text-muted-foreground">The generated reply appears here.</p>
          )}
          {preview.isPending && <p className="text-muted-foreground">Thinking…</p>}
          {result && (
            <>
              <p className="font-medium">{result.subject}</p>
              <div className="whitespace-pre-wrap rounded-lg border bg-muted/30 p-3">{result.body}</div>
              {result.blocked_phrases_found.length > 0 && (
                <p className="text-destructive">
                  Contains blocked phrases: {result.blocked_phrases_found.join(", ")}. This reply would not be sent.
                </p>
              )}
              {result.missing_information.length > 0 && (
                <div>
                  <p className="font-medium">Information the AI didn&apos;t have</p>
                  <ul className="list-disc pl-5 text-muted-foreground">
                    {result.missing_information.map((m) => (
                      <li key={m}>{m}</li>
                    ))}
                  </ul>
                </div>
              )}
              {result.classification.needs_human_reason && (
                <p className="text-muted-foreground">Why a human: {result.classification.needs_human_reason}</p>
              )}
            </>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
