"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Bell, ShieldCheck } from "lucide-react";
import Link from "next/link";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { EmptyState } from "@/components/ui/empty-state";
import { api } from "@/lib/api";
import { useSession } from "@/lib/auth";
import { relativeTime } from "@/lib/format";
import { useRealtime } from "@/lib/realtime";
import type { Approval } from "@/lib/types";

/** Pending approvals the current user can decide. SLA alerts join in Phase 7. */
export function NotificationsMenu() {
  const { can } = useSession();
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: ["approvals", "pending-mine"],
    queryFn: () => api<Approval[]>("/approvals", { query: { status: "pending", limit: 20 } }),
    enabled: can("approvals:read"),
  });
  useRealtime((e) => { if (e.event.startsWith("approval.")) qc.invalidateQueries({ queryKey: ["approvals"] }); });
  const mine = (q.data ?? []).filter((a) => can(a.required_permission));
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" size="icon-sm" aria-label={mine.length ? `Notifications: ${mine.length} approval(s) waiting` : "Notifications"} className="relative">
          <Bell />
          {mine.length > 0 && <span className="absolute -right-0.5 -top-0.5 rounded-full bg-danger px-1 text-[10px] font-semibold leading-4 text-white">{mine.length}</span>}
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent className="w-80 p-0">
        <div className="flex items-center justify-between border-b border-border px-4 py-3">
          <span className="text-sm font-semibold">Notifications</span>
          {can("approvals:read") && <Link href="/approvals" className="text-xs text-accent hover:underline">All approvals</Link>}
        </div>
        {mine.length === 0 ? (
          <EmptyState icon={Bell} title="You're all caught up" description="Approvals waiting for you appear here." className="py-8" />
        ) : (
          <ul className="max-h-80 divide-y divide-border overflow-y-auto">
            {mine.map((a) => (
              <li key={a.id}>
                <Link href={a.conversation_id ? `/inbox?c=${a.conversation_id}` : "/approvals"} className="flex gap-2 px-4 py-2.5 text-sm hover:bg-surface-muted">
                  <ShieldCheck className="mt-0.5 size-4 shrink-0 text-amber-600" />
                  <span><span className="block font-medium">Approval needed</span><span className="block text-xs text-muted-foreground">{a.action_summary} · {relativeTime(a.created_at)}</span></span>
                </Link>
              </li>
            ))}
          </ul>
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
