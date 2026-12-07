"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bell, Gauge, ShieldCheck, Workflow } from "lucide-react";
import Link from "next/link";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { EmptyState } from "@/components/ui/empty-state";
import { api } from "@/lib/api";
import { useSession } from "@/lib/auth";
import { relativeTime } from "@/lib/format";
import { useRealtime } from "@/lib/realtime";
import type { AppNotification, Approval } from "@/lib/types";

/** Approvals waiting for this user, plus their SLA and automation notifications. */
export function NotificationsMenu() {
  const { can, user } = useSession();
  const qc = useQueryClient();
  const approvals = useQuery({
    queryKey: ["approvals", "pending-mine"],
    queryFn: () => api<Approval[]>("/approvals", { query: { status: "pending", limit: 20 } }),
    enabled: can("approvals:read"),
  });
  const notes = useQuery({ queryKey: ["notifications"], queryFn: () => api<{ unread: number; items: AppNotification[] }>("/notifications", { query: { limit: 20 } }) });
  useRealtime((e) => {
    if (e.event.startsWith("approval.")) qc.invalidateQueries({ queryKey: ["approvals"] });
    if (e.event === "notification.created" && e.data.user_id === user.id) qc.invalidateQueries({ queryKey: ["notifications"] });
  });
  const read = useMutation({
    mutationFn: (id: string) => api(`/notifications/${id}/read`, { method: "POST" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["notifications"] }),
  });
  const readAll = useMutation({
    mutationFn: () => api("/notifications/read-all", { method: "POST" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["notifications"] }),
  });
  const mine = (approvals.data ?? []).filter((a) => can(a.required_permission));
  const unread = mine.length + (notes.data?.unread ?? 0);
  const items = notes.data?.items ?? [];
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" size="icon-sm" aria-label={unread ? `Notifications: ${unread} unread` : "Notifications"} className="relative">
          <Bell />
          {unread > 0 && <span className="absolute -right-0.5 -top-0.5 rounded-full bg-danger px-1 text-[10px] font-semibold leading-4 text-white">{unread > 99 ? "99+" : unread}</span>}
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent className="w-96 p-0">
        <div className="flex items-center justify-between border-b border-border px-4 py-3">
          <span className="text-sm font-semibold">Notifications</span>
          <span className="flex gap-3 text-xs">
            {(notes.data?.unread ?? 0) > 0 && <button type="button" className="text-accent hover:underline" onClick={() => readAll.mutate()}>Mark all read</button>}
            {can("approvals:read") && <Link href="/approvals" className="text-accent hover:underline">All approvals</Link>}
          </span>
        </div>
        {mine.length === 0 && items.length === 0 ? (
          <EmptyState icon={Bell} title="You're all caught up" description="Approvals, SLA alerts and automation messages appear here." className="py-8" />
        ) : (
          <ul className="max-h-96 divide-y divide-border overflow-y-auto">
            {mine.map((a) => (
              <li key={a.id}>
                <Link href={a.conversation_id ? `/inbox?c=${a.conversation_id}` : "/approvals"} className="flex gap-2 px-4 py-2.5 text-sm hover:bg-surface-muted">
                  <ShieldCheck className="mt-0.5 size-4 shrink-0 text-amber-600" />
                  <span><span className="block font-medium">Approval needed</span><span className="block text-xs text-muted-foreground">{a.action_summary} · {relativeTime(a.created_at)}</span></span>
                </Link>
              </li>
            ))}
            {items.map((n) => {
              const Icon = n.type.startsWith("sla") ? Gauge : Workflow;
              return (
                <li key={n.id}>
                  <Link href={n.link ?? "#"} onClick={() => !n.read_at && read.mutate(n.id)} className={`flex gap-2 px-4 py-2.5 text-sm hover:bg-surface-muted ${n.read_at ? "opacity-70" : ""}`}>
                    <Icon className={`mt-0.5 size-4 shrink-0 ${n.type.includes("breach") ? "text-danger" : n.type.startsWith("sla") ? "text-amber-600" : "text-accent"}`} />
                    <span className="min-w-0">
                      <span className="block font-medium">{!n.read_at && <span className="mr-1 inline-block size-1.5 rounded-full bg-accent align-middle" aria-label="unread" />}{n.title}</span>
                      {n.body && <span className="block text-xs text-muted-foreground">{n.body}</span>}
                      <span className="block text-[11px] text-muted-foreground">{relativeTime(n.created_at)}</span>
                    </span>
                  </Link>
                </li>
              );
            })}
          </ul>
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
