"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { useForm } from "react-hook-form";

import { TextField } from "@/components/forms/text-field";
import { Button } from "@/components/ui/button";
import { ApiError } from "@/lib/api";

import { authApi, type RegisterInput, registerSchema, useRegistrationStatus } from "./api";

export function RegisterForm() {
  const router = useRouter();
  const queryClient = useQueryClient();
  const status = useRegistrationStatus();
  const [formError, setFormError] = useState<string | null>(null);
  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<RegisterInput>({ resolver: zodResolver(registerSchema) });

  if (status.data && !status.data.open) {
    return (
      <div className="flex flex-col gap-4 text-sm">
        <p className="text-muted-foreground">
          Registration is closed on this installation. Sign in with your existing account.
        </p>
        <Button nativeButton={false} render={<Link href="/login" />}>
          Go to sign in
        </Button>
      </div>
    );
  }

  async function onSubmit(data: RegisterInput) {
    setFormError(null);
    try {
      await authApi.register(data);
      queryClient.clear();
      router.replace("/dashboard");
    } catch (err) {
      setFormError(err instanceof ApiError ? err.message : "Something went wrong. Try again.");
    }
  }

  return (
    <form onSubmit={handleSubmit(onSubmit)} className="flex flex-col gap-4" noValidate>
      <TextField
        id="full_name"
        label="Your name"
        autoComplete="name"
        registration={register("full_name")}
        error={errors.full_name}
      />
      <TextField
        id="organization_name"
        label="Company name"
        autoComplete="organization"
        registration={register("organization_name")}
        error={errors.organization_name}
        hint="You can add the rest of your company details later."
      />
      <TextField
        id="email"
        label="Email"
        type="email"
        autoComplete="email"
        registration={register("email")}
        error={errors.email}
      />
      <TextField
        id="password"
        label="Password"
        type="password"
        autoComplete="new-password"
        registration={register("password")}
        error={errors.password}
        hint="At least 12 characters."
      />
      {formError && (
        <p role="alert" className="text-sm text-destructive">
          {formError}
        </p>
      )}
      <Button type="submit" disabled={isSubmitting}>
        {isSubmitting ? "Creating account…" : "Create account"}
      </Button>
      <p className="text-center text-sm text-muted-foreground">
        Already have an account?{" "}
        <Link href="/login" className="font-medium text-foreground underline">
          Sign in
        </Link>
      </p>
    </form>
  );
}
