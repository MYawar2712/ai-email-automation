"use client";

import { useQueryClient } from "@tanstack/react-query";
import { LogOut, Mail } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect } from "react";

import { Button } from "@/components/ui/button";
import { authApi, useMe } from "@/features/auth/api";
import { ApiError } from "@/lib/api";

import { NAV_ITEMS } from "./nav-items";

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const queryClient = useQueryClient();
  const me = useMe();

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
      <aside className="hidden w-60 shrink-0 flex-col border-r bg-sidebar md:flex">
        <div className="flex h-14 items-center gap-2 border-b px-4 font-semibold">
          <span className="flex size-7 items-center justify-center rounded-md bg-primary text-primary-foreground">
            <Mail className="size-4" aria-hidden />
          </span>
          <span className="truncate">{me.data?.organization.name ?? "AI Email"}</span>
        </div>
        <nav className="flex flex-1 flex-col gap-0.5 p-2" aria-label="Main">
          {NAV_ITEMS.map(({ href, label, icon: Icon, phase }) => {
            const active = pathname === href || pathname.startsWith(`${href}/`);
            return (
              <Link
                key={href}
                href={href}
                aria-current={active ? "page" : undefined}
                className={`flex items-center gap-2 rounded-md px-2.5 py-1.5 text-sm transition-colors ${
                  active
                    ? "bg-sidebar-accent font-medium text-sidebar-accent-foreground"
                    : "text-muted-foreground hover:bg-sidebar-accent/60 hover:text-foreground"
                }`}
              >
                <Icon className="size-4" aria-hidden />
                <span className="flex-1">{label}</span>
                {phase && <span className="text-[10px] text-muted-foreground">soon</span>}
              </Link>
            );
          })}
        </nav>
        <div className="flex items-center gap-2 border-t p-3">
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
        <header className="flex h-14 items-center justify-between border-b px-4 md:hidden">
          <span className="font-semibold">{me.data?.organization.name ?? "AI Email"}</span>
          <Button variant="ghost" size="icon" onClick={signOut} aria-label="Sign out">
            <LogOut />
          </Button>
        </header>
        <main className="flex-1 p-6">{children}</main>
      </div>
    </div>
  );
}
