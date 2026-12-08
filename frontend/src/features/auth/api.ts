import { useQuery } from "@tanstack/react-query";
import { z } from "zod";

import { apiGet, apiRequest, noContent } from "@/lib/api";

export const meSchema = z.object({
  user: z.object({ id: z.string(), email: z.string(), full_name: z.string() }),
  organization: z.object({ id: z.string(), name: z.string() }),
  role: z.enum(["owner", "admin", "member"]),
});
export type Me = z.infer<typeof meSchema>;

export const loginSchema = z.object({
  email: z.email("Enter a valid email address."),
  password: z.string().min(1, "Enter your password."),
});
export type LoginInput = z.infer<typeof loginSchema>;

export const registerSchema = z.object({
  full_name: z.string().trim().min(1, "Enter your name.").max(200),
  organization_name: z.string().trim().min(1, "Enter your company name.").max(200),
  email: z.email("Enter a valid email address."),
  password: z
    .string()
    .min(12, "Use at least 12 characters.")
    .max(128, "Use at most 128 characters."),
});
export type RegisterInput = z.infer<typeof registerSchema>;

export const meQueryKey = ["auth", "me"] as const;

export function useMe() {
  return useQuery({ queryKey: meQueryKey, queryFn: () => apiGet("/auth/me", meSchema) });
}

export function useRegistrationStatus() {
  return useQuery({
    queryKey: ["auth", "registration-status"],
    queryFn: () =>
      apiGet("/auth/registration-status", z.object({ open: z.boolean() }), {
        retryOnUnauthorized: false,
      }),
  });
}

export const authApi = {
  login: (data: LoginInput) =>
    apiRequest("/auth/login", noContent, { method: "POST", body: data, retryOnUnauthorized: false }),
  register: (data: RegisterInput) =>
    apiRequest("/auth/register", noContent, {
      method: "POST",
      body: data,
      retryOnUnauthorized: false,
    }),
  logout: () =>
    apiRequest("/auth/logout", noContent, { method: "POST", retryOnUnauthorized: false }),
};
