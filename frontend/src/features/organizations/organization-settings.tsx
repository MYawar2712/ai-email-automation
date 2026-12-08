"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";

import { TextField } from "@/components/forms/text-field";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { meQueryKey, useMe } from "@/features/auth/api";
import { ApiError, apiRequest } from "@/lib/api";

const orgSchema = z.object({ name: z.string().trim().min(1, "Enter a name.").max(200) });
type OrgInput = z.infer<typeof orgSchema>;
const orgOut = z.object({ id: z.string(), name: z.string() });

export function OrganizationSettings() {
  const me = useMe();
  const queryClient = useQueryClient();
  const [saved, setSaved] = useState(false);
  const canEdit = me.data?.role === "owner" || me.data?.role === "admin";

  const form = useForm<OrgInput>({ resolver: zodResolver(orgSchema), defaultValues: { name: "" } });
  const { reset } = form;
  useEffect(() => {
    if (me.data) reset({ name: me.data.organization.name });
  }, [me.data, reset]);

  const mutation = useMutation({
    mutationFn: (data: OrgInput) =>
      apiRequest("/organizations/current", orgOut, { method: "PATCH", body: data }),
    onSuccess: async () => {
      setSaved(true);
      await queryClient.invalidateQueries({ queryKey: meQueryKey });
    },
  });

  return (
    <Card className="max-w-lg">
      <CardHeader>
        <CardTitle>Organization</CardTitle>
        <CardDescription>
          {canEdit ? "The name shown across the app." : "Only owners and admins can change this."}
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form
          className="flex flex-col gap-4"
          noValidate
          onSubmit={form.handleSubmit((data) => {
            setSaved(false);
            mutation.mutate(data);
          })}
        >
          <TextField
            id="org-name"
            label="Organization name"
            registration={form.register("name")}
            error={form.formState.errors.name}
            disabled={!canEdit}
          />
          {mutation.error && (
            <p role="alert" className="text-sm text-destructive">
              {mutation.error instanceof ApiError ? mutation.error.message : "Could not save."}
            </p>
          )}
          {saved && !mutation.isPending && (
            <p role="status" className="text-sm text-muted-foreground">
              Saved.
            </p>
          )}
          {canEdit && (
            <Button type="submit" className="self-start" disabled={mutation.isPending}>
              {mutation.isPending ? "Saving…" : "Save"}
            </Button>
          )}
        </form>
      </CardContent>
    </Card>
  );
}
