"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, Lightbulb, Ticket } from "lucide-react";
import Link from "next/link";
import { compactMinutes, TrendChart } from "@/components/analytics/charts";
import { ChartCard, fmtMinutes, KeyBars, MetricTile, PeriodPicker, SERIES, usePeriod } from "@/components/analytics/kit";
import { PageHeader } from "@/components/layout/page-header";
import { PriorityBadge, TicketStatusBadge } from "@/components/support/badges";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Skeleton } from "@/components/ui/skeleton";
import { api } from "@/lib/api";
import { useSession } from "@/lib/auth";
import { humanize, relativeTime } from "@/lib/format";
import { useRealtime } from "@/lib/realtime";
import type { DailyRow, Insight, OverviewData, Page, Ticket as TicketT } from "@/lib/types";
import { cn } from "@/lib/utils";

const OPEN = ["new", "open", "in_progress", "waiting_for_customer", "waiting_for_internal", "escalated"];
const pct = (v: number) => `${Math.round(v * 100)}%`;

/** Per-day AI execution success: anything but a crash (answered, clarified, acted, escalated, waiting). */
export function withRates(rows: DailyRow[]): DailyRow[] {
  return rows.map((r) => {
    const ok = Number(r.succeeded ?? 0) + Number(r.escalated ?? 0) + Number(r.other ?? 0);
    const total = ok + Number(r.failed ?? 0);
    return { ...r, exec_success: total ? ok / total : null };
  });
}

export function Insights({ items, loading }: { items?: Insight[]; loading?: boolean }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2"><Lightbulb className="size-4 text-accent" />Business insights</CardTitle>
        <CardDescription>Generated from your data by rules. Each one shows the numbers it&apos;s based on.</CardDescription>
      </CardHeader>
      <CardContent>
        {loading ? <Skeleton className="h-40" /> : !items?.length ? (
          <p className="rounded-lg border border-dashed border-border px-4 py-8 text-center text-sm text-muted-foreground">
            Not enough activity in this period to spot patterns yet. Insights appear once there are at least 5 related records.
          </p>
        ) : (
          <ul className="space-y-3">
            {items.map((i, n) => (
              <li key={n} className={cn("rounded-lg border p-3", i.severity === "warning" ? "border-amber-200 bg-warning-soft/40" : "border-border")}>
                <p className="text-sm font-medium">{i.title}</p>
                <p className="mt-0.5 text-sm text-muted-foreground">{i.detail}</p>
                {i.link && <Link href={i.link} className="mt-1 inline-flex items-center gap-1 text-xs text-accent hover:underline">See the records<ArrowRight className="size-3" /></Link>}
              </li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}

export function OverviewView() {
  const { user } = useSession();
  const qc = useQueryClient();
  const { query } = usePeriod();
  const ov = useQuery({ queryKey: ["analytics", "overview", query], queryFn: () => api<OverviewData>("/analytics/overview", { query }) });
  const ins = useQuery({ queryKey: ["analytics", "insights", query], queryFn: () => api<{ items: Insight[] }>("/analytics/insights", { query }) });
  const urgent = useQuery({
    queryKey: ["tickets", "overview-urgent"],
    queryFn: () => api<Page<TicketT>>("/tickets", { query: { status: OPEN, priority: ["critical", "high"], sort: "resolution_due_at", page_size: 6 } }),
  });
  useRealtime((e) => {
    if (e.event.startsWith("ticket.") || e.event.startsWith("conversation.")) {
      qc.invalidateQueries({ queryKey: ["tickets", "overview-urgent"] });
      qc.invalidateQueries({ queryKey: ["analytics", "overview"] });
    }
  });
  const k = ov.data?.kpis;
  const daily = withRates(ov.data?.daily ?? []);

  return (
    <>
      <PageHeader title={`Hello, ${user.full_name.split(" ")[0]}`} description="How support is going, from recorded tickets, conversations and AI executions."
        actions={<PeriodPicker />} />
      {ov.isError ? <ErrorState error={ov.error} onRetry={() => ov.refetch()} /> : (
        <>
          <div className="grid grid-cols-2 gap-4 md:grid-cols-4 xl:grid-cols-6">
            <MetricTile label="Conversations" metric={k?.total_conversations} />
            <MetricTile label="Open tickets (now)" metric={k?.open_tickets} />
            <MetricTile label="Resolved tickets" metric={k?.resolved_tickets} />
            <MetricTile label="Resolved by AI" metric={k?.ai_resolved_conversations} hint="no agent reply" />
            <MetricTile label="Escalated to a person" metric={k?.human_escalated_conversations} goodWhenUp={false} />
            <MetricTile label="Avg first response" metric={k?.first_response_minutes} goodWhenUp={false} />
            <MetricTile label="Avg resolution time" metric={k?.resolution_minutes} goodWhenUp={false} />
            <MetricTile label="Customer satisfaction" metric={k?.csat} emptyHint="No ratings yet" />
            <MetricTile label="AI resolution rate" metric={k?.ai_resolution_rate} emptyHint="No resolved conversations" />
            <MetricTile label="SLA compliance" metric={k?.sla_compliance} emptyHint="No SLA deadlines decided" />
            <Link href="/approvals" className="block"><MetricTile label="Pending approvals (now)" metric={k?.pending_approvals} /></Link>
            <Link href="/sla" className="block"><MetricTile label="At risk of SLA breach (now)" metric={k?.sla_at_risk} goodWhenUp={false} /></Link>
          </div>

          {!ov.data ? <div className="mt-6 grid gap-6 lg:grid-cols-2">{[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-72" />)}</div> : (
            <div className="mt-6 grid gap-6 lg:grid-cols-2 xl:grid-cols-3">
              <TrendChart title="Ticket volume" description="Created and resolved per day" kind="bar" rows={daily}
                series={[{ key: "created", label: "Created", color: SERIES.a }, { key: "resolved", label: "Resolved", color: SERIES.b }]} />
              <TrendChart title="AI vs human resolution" description="Resolved conversations per day, by who answered" kind="bar" rows={daily}
                series={[{ key: "ai_resolved", label: "AI only", color: SERIES.a }, { key: "human_resolved", label: "With an agent", color: SERIES.b }]} />
              <ChartCard title="Ticket categories" description="Tickets created in this period" empty={!ov.data.categories.length}
                rows={ov.data.categories} columns={[{ key: "key", label: "Category", format: (v) => humanize(String(v)) }, { key: "count", label: "Tickets" }]}>
                <div className="h-full overflow-y-auto pr-1"><KeyBars items={ov.data.categories.slice(0, 8)} /></div>
              </ChartCard>
              <TrendChart title="Resolution time" description="Median per day, tickets resolved that day" rows={daily}
                series={[{ key: "resolution_median_min", label: "Median resolution", color: SERIES.one }]} format={fmtMinutes} axisFormat={compactMinutes} />
              <TrendChart title="First response time" description="Median per day, by ticket creation date" rows={daily}
                series={[{ key: "first_response_median_min", label: "Median first response", color: SERIES.one }]} format={fmtMinutes} axisFormat={compactMinutes} />
              <TrendChart title="Customer satisfaction" description="Average rating per day (1–5), from customers" rows={daily} domain={[1, 5]}
                series={[{ key: "csat", label: "Average rating", color: SERIES.one }]} format={(v) => v.toFixed(1)} emptyText="No customer ratings in this period." />
              <TrendChart title="SLA compliance" description="Resolution deadlines met, per day" rows={daily} domain={[0, 1]}
                series={[{ key: "sla_rate", label: "Met", color: SERIES.one }]} format={pct} emptyText="No SLA deadlines were decided in this period." />
              <TrendChart title="AI execution success" description="Executions that completed (answered, asked, acted or handed off)" rows={daily} domain={[0, 1]}
                series={[{ key: "exec_success", label: "Success rate", color: SERIES.one }]} format={pct} emptyText="The AI didn't run in this period." />
              <ChartCard title="Priority distribution" description="Tickets created in this period" empty={!ov.data.priorities.some((p) => p.count)}
                rows={ov.data.priorities} columns={[{ key: "key", label: "Priority", format: (v) => humanize(String(v)) }, { key: "count", label: "Tickets" }]}>
                <KeyBars items={ov.data.priorities} />
              </ChartCard>
              <ChartCard title="Agent workload" description="Open tickets now · resolved in this period" empty={!ov.data.workload.length} emptyText="No tickets are assigned yet."
                rows={ov.data.workload} columns={[{ key: "name", label: "Agent" }, { key: "open", label: "Open" }, { key: "resolved", label: "Resolved" }]}>
                <ul className="h-full space-y-2 overflow-y-auto pr-1 text-sm">
                  {ov.data.workload.map((w) => (
                    <li key={w.name} className="flex items-center gap-3">
                      <span className="w-32 truncate">{w.name}</span>
                      <div className="h-2 flex-1 rounded bg-surface-muted"><div className="h-2 rounded" style={{ width: `${(w.open / Math.max(1, ...ov.data!.workload.map((x) => x.open))) * 100}%`, background: SERIES.one }} /></div>
                      <span className="w-20 text-right text-xs tabular-nums text-muted-foreground">{w.open} open · {w.resolved}</span>
                    </li>
                  ))}
                </ul>
              </ChartCard>
            </div>
          )}
        </>
      )}

      <div className="mt-6 grid gap-6 lg:grid-cols-[1fr_420px]">
        <Card>
          <CardHeader className="flex-row items-center justify-between">
            <CardTitle>High-priority open tickets</CardTitle>
            <Link href="/analytics" className="text-xs text-accent hover:underline">Full analytics</Link>
          </CardHeader>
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
        {ins.isError ? <ErrorState error={ins.error} onRetry={() => ins.refetch()} /> : <Insights items={ins.data?.items} loading={ins.isPending} />}
      </div>
    </>
  );
}
