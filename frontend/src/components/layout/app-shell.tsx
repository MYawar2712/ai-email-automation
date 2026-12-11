"use client";

import { useQueryClient } from "@tanstack/react-query";
import { LogOut, Sparkles } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect } from "react";

import { Button } from "@/components/ui/button";
import { authApi, useMe } from "@/features/auth/api";
import { useStats } from "@/features/emails/api";
import { useIntegrations } from "@/features/integrations/api";
import { ApiError } from "@/lib/api";

import { NAV_GROUPS, NAV_ITEMS, type NavItem } from "./nav-items";

function isActive(pathname: string, href: string) {
  return pathname === href || pathname.startsWith(`${href}/`);
}

function initials(name: string | undefined) {
  if (!name) return "…";
  return name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((part) => part[0]?.toUpperCase())
    .join("");
}

export function BrandMark({ className = "size-8", onGradient = false }: { className?: string; onGradient?: boolean }) {
  const surface = onGradient ? "bg-white/15" : "bg-brand-gradient shadow-sm shadow-primary/30";
  return (
    <span className={`${surface} flex shrink-0 items-center justify-center rounded-lg text-white ${className}`}>
      <Sparkles className="size-[55%]" aria-hidden />
    </span>
  );
}

function NavLink({ item, active, count }: { item: NavItem; active: boolean; count?: number }) {
  const Icon = item.icon;
  return (
    <Link
      href={item.href}
      aria-current={active ? "page" : undefined}
      className={`group relative flex items-center gap-2.5 rounded-lg px-2.5 py-2 text-sm transition-colors ${
        active
          ? "bg-sidebar-accent font-medium text-sidebar-accent-foreground"
          : "text-muted-foreground hover:bg-sidebar-accent/50 hover:text-foreground"
      }`}
    >
      {active && <span className="absolute inset-y-1.5 left-0 w-0.5 rounded-full bg-primary" aria-hidden />}
      <Icon className={`size-4 ${active ? "text-primary" : ""}`} aria-hidden />
      <span className="flex-1">{item.label}</span>
      {count ? (
        <span className="rounded-full bg-primary px-1.5 py-px text-[11px] font-semibold tabular-nums text-primary-foreground">
          {count}
        </span>
      ) : null}
    </Link>
  );
}

function MailboxIndicator() {
  const integrations = useIntegrations();
  const account = integrations.data?.accounts[0];
  if (!integrations.data) return null;
  const healthy = account?.status === "connected";
  return (
    <Link
      href="/integrations"
      className="mx-3 mb-3 flex items-center gap-2.5 rounded-lg border bg-card px-3 py-2 text-xs transition-colors hover:bg-muted/60"
    >
      <span className="relative flex size-2">
        {healthy && <span className="absolute inline-flex size-full animate-ping rounded-full bg-success opacity-60" />}
        <span className={`relative inline-flex size-2 rounded-full ${healthy ? "bg-success" : account ? "bg-destructive" : "bg-muted-foreground/40"}`} />
      </span>
      <span className="min-w-0 flex-1">
        <span className="block font-medium">{account ? (healthy ? "Gmail connected" : "Gmail needs attention") : "No mailbox"}</span>
        <span className="block truncate text-muted-foreground">{account?.email_address ?? "Connect Gmail to start"}</span>
      </span>
    </Link>
  );
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const queryClient = useQueryClient();
  const me = useMe();
  const stats = useStats();
  const counts: Record<string, number | undefined> = { approvals: stats.data?.awaiting_approval };

  async function signOut() {
    await authApi.logout().catch(() => undefined);
    queryClient.clear();
    router.replace("/login");
  }

  // Session is gone (expired refresh token or revoked): clear cookies and go to login.
  const unauthorized = me.error instanceof ApiError && me.error.status === 401;
  useEffect(() => {
    if (unauthorized) {
      void authApi.logout().catch(() => undefined).finally(() => {
        queryClient.clear();
        router.replace(`/login?next=${encodeURIComponent(pathname)}`);
      });
    }
  }, [unauthorized, pathname, queryClient, router]);

  return (
    <div className="flex min-h-full flex-1">
      <aside className="sticky top-0 hidden h-dvh w-64 shrink-0 flex-col border-r bg-sidebar md:flex">
        <div className="flex h-16 items-center gap-2.5 px-4">
          <BrandMark />
          <div className="min-w-0">
            <p className="truncate text-sm font-semibold leading-tight">{me.data?.organization.name ?? "AI Email"}</p>
            <p className="text-xs text-muted-foreground">Email assistant</p>
          </div>
        </div>
        <nav className="flex flex-1 flex-col gap-5 overflow-y-auto px-3 py-3" aria-label="Main">
          {NAV_GROUPS.map((group) => (
            <div key={group.label} className="flex flex-col gap-0.5">
              <p className="px-2.5 pb-1 text-[11px] font-semibold uppercase tracking-wider text-muted-foreground/70">
                {group.label}
              </p>
              {group.items.map((item) => (
                <NavLink
                  key={item.href}
                  item={item}
                  active={isActive(pathname, item.href)}
                  count={item.count ? counts[item.count] : undefined}
                />
              ))}
            </div>
          ))}
        </nav>
        <MailboxIndicator />
        <div className="flex items-center gap-2.5 border-t p-3">
          <span className="flex size-8 shrink-0 items-center justify-center rounded-full bg-accent text-xs font-semibold text-accent-foreground">
            {initials(me.data?.user.full_name)}
          </span>
          <div className="min-w-0 flex-1">
            <p className="truncate text-sm font-medium">{me.data?.user.full_name ?? "…"}</p>
            <p className="truncate text-xs text-muted-foreground">{me.data?.user.email}</p>
          </div>
          <Button variant="ghost" size="icon" onClick={signOut} aria-label="Sign out">
            <LogOut />
          </Button>
        </div>
      </aside>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-10 border-b bg-background/85 backdrop-blur md:hidden">
          <div className="flex h-14 items-center justify-between px-4">
            <span className="flex items-center gap-2 font-semibold">
              <BrandMark className="size-7" />
              {me.data?.organization.name ?? "AI Email"}
            </span>
            <Button variant="ghost" size="icon" onClick={signOut} aria-label="Sign out">
              <LogOut />
            </Button>
          </div>
          <nav className="flex gap-1 overflow-x-auto px-3 pb-2" aria-label="Main">
            {NAV_ITEMS.map((item) => {
              const active = isActive(pathname, item.href);
              const count = item.count ? counts[item.count] : undefined;
              return (
                <Link
                  key={item.href}
                  href={item.href}
                  aria-current={active ? "page" : undefined}
                  className={`flex shrink-0 items-center gap-1.5 rounded-full px-3 py-1.5 text-xs transition-colors ${
                    active ? "bg-primary text-primary-foreground" : "bg-muted text-muted-foreground"
                  }`}
                >
                  {item.label}
                  {count ? <span className="tabular-nums font-semibold">{count}</span> : null}
                </Link>
              );
            })}
          </nav>
        </header>
        <main className="mx-auto w-full max-w-6xl flex-1 px-4 py-6 sm:px-6 lg:px-8 lg:py-8">{children}</main>
      </div>
    </div>
  );
}
