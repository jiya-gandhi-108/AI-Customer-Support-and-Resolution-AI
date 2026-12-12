"use client";

import { X } from "lucide-react";
import Link from "next/link";
import { Wordmark } from "@/components/ui/wordmark";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { Sidebar } from "@/components/layout/sidebar";
import { Topbar } from "@/components/layout/topbar";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { useAuth } from "@/lib/auth";
import { NAV_ITEMS } from "@/lib/navigation";
import { RealtimeProvider } from "@/lib/realtime";
import { cn } from "@/lib/utils";

const STORAGE_KEY = "resolveai.sidebar.collapsed";

function readCollapsed(): boolean {
  try {
    return typeof window !== "undefined" && window.localStorage.getItem(STORAGE_KEY) === "1";
  } catch {
    return false;
  }
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const { state } = useAuth();
  const [collapsed, setCollapsed] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const pathname = usePathname();
  const router = useRouter();

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setCollapsed(readCollapsed());
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setMobileOpen(false);
  }, [pathname]);

  useEffect(() => {
    if (state.status === "anonymous") router.replace(`/login?next=${encodeURIComponent(pathname)}`);
  }, [state.status, router, pathname]);

  const toggle = () =>
    setCollapsed((c) => {
      try {
        window.localStorage.setItem(STORAGE_KEY, c ? "0" : "1");
      } catch {
        /* storage unavailable: keep in-memory state only */
      }
      return !c;
    });

  if (state.status !== "authenticated") {
    return (
      <div className="flex min-h-screen items-center justify-center" role="status" aria-label="Loading">
        <div className="w-64 space-y-3">
          <Skeleton className="h-6 w-24" />
          <Skeleton className="h-4 w-full" />
          <Skeleton className="h-4 w-2/3" />
        </div>
      </div>
    );
  }

  if (!state.workspace) {
    return (
      <div className="flex min-h-screen items-center justify-center px-4">
        <Card className="max-w-md">
          <CardContent className="py-8 text-center">
            <h1 className="text-lg font-semibold">No workspace yet</h1>
            <p className="mt-2 text-sm text-muted-foreground">
              You aren&apos;t a member of any workspace. Ask an administrator for an invitation, or create your own.
            </p>
            <Button asChild className="mt-5">
              <Link href="/register">Create a workspace</Link>
            </Button>
          </CardContent>
        </Card>
      </div>
    );
  }

  return (
    <RealtimeProvider workspaceId={state.workspace.id}>
      <div className="flex min-h-screen">
        <Sidebar collapsed={collapsed} onToggle={toggle} />

        {mobileOpen && (
          <div className="fixed inset-0 z-40 md:hidden" role="dialog" aria-modal="true" aria-label="Navigation">
            <div className="absolute inset-0 bg-slate-900/30" onClick={() => setMobileOpen(false)} />
            <nav className="absolute inset-y-0 left-0 w-64 overflow-y-auto border-r border-border bg-surface p-3">
              <div className="mb-3 flex items-center justify-between px-2">
                <Wordmark className="text-lg" />
                <button type="button" aria-label="Close navigation" onClick={() => setMobileOpen(false)}>
                  <X className="size-4" />
                </button>
              </div>
              {NAV_ITEMS.map((item) => {
                const Icon = item.icon;
                return (
                  <Link
                    key={item.href}
                    href={item.href}
                    className={cn(
                      "flex h-9 items-center gap-3 rounded-md px-2 text-sm",
                      pathname.startsWith(item.href) ? "bg-accent-soft text-accent" : "text-muted-foreground",
                    )}
                  >
                    <Icon className="size-4" /> {item.label}
                  </Link>
                );
              })}
            </nav>
          </div>
        )}

        <div className="flex min-w-0 flex-1 flex-col">
          <Topbar onOpenMobileNav={() => setMobileOpen(true)} />
          <main className="flex-1 px-4 py-6 md:px-8">{children}</main>
        </div>
      </div>
    </RealtimeProvider>
  );
}
