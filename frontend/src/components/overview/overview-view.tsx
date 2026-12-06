"use client";

import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, Clock, Inbox, Ticket, UserX } from "lucide-react";
import Link from "next/link";
import { PageHeader } from "@/components/layout/page-header";
import { PriorityBadge, TicketStatusBadge } from "@/components/support/badges";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { Skeleton } from "@/components/ui/skeleton";
import { api } from "@/lib/api";
import { useSession } from "@/lib/auth";
import { relativeTime } from "@/lib/format";
import { useRealtime } from "@/lib/realtime";
import type { Page, Ticket as TicketT } from "@/lib/types";
import { useQueryClient } from "@tanstack/react-query";

const OPEN = ["new", "open", "in_progress", "waiting_for_customer", "waiting_for_internal", "escalated"];

function Stat({ label, value, href, icon: Icon, tone }: { label: string; value: number | undefined; href: string; icon: typeof Inbox; tone?: string }) {
  return (
    <Link href={href}>
      <Card className="transition-colors hover:border-border-strong">
        <CardContent className="flex items-center justify-between py-4">
          <div>
            <p className="text-xs text-muted-foreground">{label}</p>
            {value === undefined ? <Skeleton className="mt-1.5 h-7 w-12" /> : <p className="mt-1 text-2xl font-semibold tabular-nums">{value}</p>}
          </div>
          <Icon className={`size-5 ${tone ?? "text-muted-foreground"}`} />
        </CardContent>
      </Card>
    </Link>
  );
}

/** Live queue snapshot from real records. Trend charts and AI insights arrive with Analytics (Phase 9). */
export function OverviewView() {
  const { user } = useSession();
  const qc = useQueryClient();
  const counts = useQuery({ queryKey: ["conversations", "counts"], queryFn: () => api<Record<string, number>>("/conversations/counts") });
  const open = useQuery({ queryKey: ["tickets", "overview-open"], queryFn: () => api<Page<TicketT>>("/tickets", { query: { status: OPEN, page_size: 1 } }) });
  const urgent = useQuery({
    queryKey: ["tickets", "overview-urgent"],
    queryFn: () => api<Page<TicketT>>("/tickets", { query: { status: OPEN, priority: ["critical", "high"], sort: "resolution_due_at", page_size: 8 } }),
  });
  const mine = useQuery({ queryKey: ["tickets", "overview-mine"], queryFn: () => api<Page<TicketT>>("/tickets", { query: { status: OPEN, assigned: "me", page_size: 1 } }) });
  useRealtime((e) => {
    if (e.event.startsWith("ticket.") || e.event.startsWith("conversation.") || e.event === "message.created") {
      qc.invalidateQueries({ queryKey: ["tickets"] });
      qc.invalidateQueries({ queryKey: ["conversations", "counts"] });
    }
  });

  return (
    <>
      <PageHeader title={`Hello, ${user.full_name.split(" ")[0]}`} description="Live snapshot of your support queue." />
      <div className="grid grid-cols-2 gap-4 lg:grid-cols-5">
        <Stat label="Open tickets" value={open.data?.total} href="/tickets?status=open" icon={Ticket} />
        <Stat label="Assigned to me" value={mine.data?.total} href="/tickets?assigned=me" icon={Clock} />
        <Stat label="Waiting for agent" value={counts.data?.waiting_agent} href="/inbox?folder=waiting_agent" icon={Inbox} tone="text-warning" />
        <Stat label="Unassigned conversations" value={counts.data?.unassigned} href="/inbox?folder=unassigned" icon={UserX} />
        <Stat label="Escalated" value={counts.data?.escalated} href="/inbox?folder=escalated" icon={AlertTriangle} tone="text-danger" />
      </div>

      <div className="mt-6 grid gap-6 lg:grid-cols-[1fr_340px]">
        <Card>
          <CardHeader><CardTitle>High-priority open tickets</CardTitle></CardHeader>
          {urgent.isPending ? <CardContent><Skeleton className="h-40" /></CardContent> : !urgent.data?.items.length ? (
            <EmptyState icon={Ticket} title="No high-priority tickets open" description="Critical and high tickets appear here, soonest deadline first." />
          ) : (
            <ul className="divide-y divide-border">
              {urgent.data.items.map((t) => (
                <li key={t.id}>
                  <Link href={`/tickets/${t.id}`} className="flex items-center gap-3 px-5 py-3 hover:bg-surface-muted/50">
                    <span className="font-mono text-xs text-muted-foreground">#{t.number}</span>
                    <span className="min-w-0 flex-1 truncate text-sm font-medium">{t.subject}</span>
                    {t.sla_status === "breached" && <Badge tone="danger">SLA breached</Badge>}
                    <PriorityBadge value={t.priority} />
                    <TicketStatusBadge value={t.status} />
                    <span className="hidden w-24 text-right text-xs text-muted-foreground sm:block">{t.resolution_due_at ? `due ${relativeTime(t.resolution_due_at)}` : ""}</span>
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </Card>
        <Card>
          <CardHeader><CardTitle>Coming next</CardTitle></CardHeader>
          <CardContent className="space-y-2 text-sm text-muted-foreground">
            <p>Full KPI cards, volume and resolution trends, and AI-generated insights arrive with Analytics (Phase 9). They will be calculated from recorded events only.</p>
          </CardContent>
        </Card>
      </div>
    </>
  );
}
