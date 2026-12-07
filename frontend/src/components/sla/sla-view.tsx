"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, Gauge, RefreshCw, Users } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { PageHeader } from "@/components/layout/page-header";
import { PoliciesPanel } from "@/components/sla/sla-policies";
import { fmtMinutes, SLABadge } from "@/components/sla/sla-badge";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Input, Select } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { useToast } from "@/components/ui/toast";
import { api, errorMessage } from "@/lib/api";
import { useSession } from "@/lib/auth";
import { humanize, relativeTime } from "@/lib/format";
import { useRealtime } from "@/lib/realtime";
import type { SLAAnalytics, SLAOverview, Workload } from "@/lib/types";
import { cn } from "@/lib/utils";

const TABS = [["monitor", "Monitor"], ["analytics", "Compliance"], ["policies", "Policies"]] as const;
const pct = (v: number | null | undefined) => (v == null ? "—" : `${Math.round(v * 100)}%`);

function Tile({ label, value, hint, tone }: { label: string; value: React.ReactNode; hint?: string; tone?: string }) {
  return (
    <Card><CardContent className="py-4">
      <p className="text-xs text-muted-foreground">{label}</p>
      <div className={cn("mt-1 text-lg font-semibold tabular-nums", tone)}>{value}</div>
      {hint && <p className="mt-0.5 text-[11px] text-muted-foreground">{hint}</p>}
    </CardContent></Card>
  );
}

function remaining(due: string | null): string {
  if (!due) return "—";
  const m = (new Date(due).getTime() - Date.now()) / 60000;
  return m >= 0 ? `${fmtMinutes(m)} left` : fmtMinutes(m);
}

function Monitor() {
  const qc = useQueryClient();
  const toast = useToast();
  const { can } = useSession();
  const ov = useQuery({ queryKey: ["sla", "overview"], queryFn: () => api<SLAOverview>("/sla/overview"), refetchInterval: 60_000 });
  const wl = useQuery({ queryKey: ["sla", "workload"], queryFn: () => api<Workload>("/sla/workload") });
  const sweep = useMutation({
    mutationFn: () => api<{ checked: number; transitions: number }>("/sla/sweep", { method: "POST" }),
    onSuccess: (r) => { qc.invalidateQueries({ queryKey: ["sla"] }); toast.success(`Checked ${r.checked} open tickets; ${r.transitions} changed status`); },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const move = useMutation({
    mutationFn: (r: { ticket_id: string; to: string }) => api(`/tickets/${r.ticket_id}`, { method: "PATCH", body: { assigned_agent_id: r.to } }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["sla"] }); toast.success("Ticket reassigned"); },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const [capacity, setCapacity] = useState<string>("");
  const cap = useMutation({
    mutationFn: () => api("/sla/settings", { method: "PUT", body: { agent_capacity: Number(capacity) } }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["sla"] }); setCapacity(""); toast.success("Capacity saved"); },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const o = ov.data;
  const w = wl.data;
  return (
    <div className="space-y-6">
      {ov.isError ? <ErrorState error={ov.error} onRetry={() => ov.refetch()} /> : (
        <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
          {!o ? Array.from({ length: 4 }).map((_, i) => <Skeleton key={i} className="h-[88px]" />) : (
            <>
              <Tile label="On track" value={o.counts.on_track} />
              <Tile label="At risk" value={o.counts.at_risk} tone={o.counts.at_risk ? "text-amber-700" : undefined} />
              <Tile label="Breached (open)" value={o.counts.breached} tone={o.counts.breached ? "text-danger" : undefined} />
              <Tile label="Paused (waiting on customer)" value={o.counts.paused} hint={o.last_checked_at ? `Checked ${relativeTime(o.last_checked_at)}` : "Not checked yet"} />
            </>
          )}
        </div>
      )}

      <Card>
        <CardHeader className="flex flex-row items-start justify-between gap-2">
          <div><CardTitle>Needs attention</CardTitle><CardDescription>At-risk and breached open tickets, riskiest first. Risk is a transparent rule-based score.</CardDescription></div>
          {can("sla:manage") && <Button size="sm" variant="secondary" onClick={() => sweep.mutate()} disabled={sweep.isPending}><RefreshCw />Check now</Button>}
        </CardHeader>
        {!o ? <CardContent><Skeleton className="h-32" /></CardContent> : o.queue.length === 0 ? (
          <EmptyState icon={Gauge} title="Nothing at risk" description="Every open ticket is on track or paused." />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="border-b border-border bg-surface-muted/60 text-left text-xs font-medium text-muted-foreground">
                <tr><th className="px-4 py-2">Ticket</th><th className="px-4 py-2">SLA</th><th className="px-4 py-2 text-right">Risk</th><th className="px-4 py-2">Why</th><th className="px-4 py-2">Due</th><th className="px-4 py-2">Assignee</th></tr>
              </thead>
              <tbody className="divide-y divide-border">
                {o.queue.map((t) => (
                  <tr key={t.id}>
                    <td className="max-w-xs px-4 py-2"><Link href={`/tickets/${t.id}`} className="font-medium hover:text-accent">#{t.number} {t.subject}</Link><p className="text-xs text-muted-foreground">{humanize(t.priority)} · {humanize(t.status)}</p></td>
                    <td className="px-4 py-2"><SLABadge status={t.sla_status} /></td>
                    <td className="px-4 py-2 text-right tabular-nums">{t.risk == null ? "—" : `${Math.round(t.risk * 100)}%`}</td>
                    <td className="max-w-sm px-4 py-2 text-xs text-muted-foreground">{t.factors.slice(0, 2).map((f) => f.detail).join(" · ") || "—"}</td>
                    <td className="px-4 py-2 text-xs">{t.first_response_due_at ? <>First reply {remaining(t.first_response_due_at)}</> : remaining(t.resolution_due_at)}</td>
                    <td className="px-4 py-2 text-xs">{t.assignee ?? <span className="text-amber-700">Unassigned</span>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <Card>
        <CardHeader className="flex flex-row items-start justify-between gap-2">
          <div><CardTitle className="flex items-center gap-2"><Users className="size-4" />Workload</CardTitle>
            <CardDescription>Open tickets per person against capacity{w ? ` (${w.capacity} each; team average ${w.team_average}; ${w.unassigned} unassigned)` : ""}.</CardDescription></div>
          {can("sla:manage") && (
            <form className="flex items-center gap-2" onSubmit={(e) => { e.preventDefault(); if (Number(capacity) > 0) cap.mutate(); }}>
              <Input aria-label="Capacity per agent" type="number" min={1} className="h-8 w-24" placeholder={w ? String(w.capacity) : ""} value={capacity} onChange={(e) => setCapacity(e.target.value)} />
              <Button size="sm" variant="secondary" disabled={!capacity || cap.isPending}>Set capacity</Button>
            </form>
          )}
        </CardHeader>
        <CardContent>
          {!w ? <Skeleton className="h-32" /> : (
            <div className="grid gap-6 lg:grid-cols-2">
              <ul className="space-y-2">
                {w.agents.map((a) => (
                  <li key={a.user_id}>
                    <div className="flex items-center justify-between text-sm">
                      <span className="font-medium">{a.name} {a.overloaded && <Badge tone="danger" className="ml-1">Overloaded</Badge>}</span>
                      <span className="tabular-nums text-xs text-muted-foreground">{a.open_tickets}/{a.capacity}{a.at_risk ? ` · ${a.at_risk} at risk` : ""}{a.breached ? ` · ${a.breached} breached` : ""}</span>
                    </div>
                    <div className="mt-1 h-1.5 rounded-full bg-surface-muted" aria-hidden>
                      <div className={`h-1.5 rounded-full ${a.overloaded ? "bg-danger" : "bg-accent"}`} style={{ width: `${Math.min((a.utilisation ?? 0) * 100, 100)}%` }} />
                    </div>
                  </li>
                ))}
              </ul>
              <div>
                <p className="mb-2 text-sm font-medium">Suggested redistribution</p>
                {w.recommendations.length === 0 ? <p className="text-sm text-muted-foreground">No one is overloaded.</p> : (
                  <ul className="space-y-2">
                    {w.recommendations.map((r) => (
                      <li key={r.ticket_id} className="rounded-md border border-border p-2 text-sm">
                        <Link href={`/tickets/${r.ticket_id}`} className="font-medium hover:text-accent">#{r.number} {r.subject}</Link>
                        <p className="mt-0.5 flex items-center gap-1 text-xs text-muted-foreground">{r.from.name} <ArrowRight className="size-3" /> {r.to.name} · {r.reason}</p>
                        {can("tickets:assign") && <Button size="sm" variant="secondary" className="mt-1.5" disabled={move.isPending} onClick={() => move.mutate({ ticket_id: r.ticket_id, to: r.to.user_id })}>Reassign</Button>}
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

function Analytics() {
  const [days, setDays] = useState(30);
  const q = useQuery({ queryKey: ["sla", "analytics", days], queryFn: () => api<SLAAnalytics>("/sla/analytics", { query: { days } }) });
  const a = q.data;
  return (
    <div className="space-y-6">
      <div className="flex justify-end">
        <Select aria-label="Period" className="w-36" value={days} onChange={(e) => setDays(Number(e.target.value))}>
          {[7, 30, 90].map((d) => <option key={d} value={d}>Last {d} days</option>)}
        </Select>
      </div>
      {q.isError ? <ErrorState error={q.error} onRetry={() => q.refetch()} /> : !a ? <Skeleton className="h-64" /> : (
        <>
          <div className="grid grid-cols-2 gap-4 lg:grid-cols-5">
            <Tile label="Resolution compliance" value={pct(a.resolution.compliance)} hint={`${a.resolution.met} met · ${a.resolution.breached} breached`} />
            <Tile label="First-response compliance" value={pct(a.first_response.compliance)} hint={`${a.first_response.met} met · ${a.first_response.breached} breached`} />
            <Tile label="Open breaches" value={a.open_breaches} />
            <Tile label="At-risk alerts" value={a.at_risk_alerts} />
            <Tile label="Escalations" value={a.escalations} />
          </div>
          {a.daily.length === 0 ? (
            <Card><EmptyState icon={Gauge} title="No resolved tickets in this period" description="Compliance appears once tickets with SLA targets are resolved." /></Card>
          ) : (
            <div className="grid gap-6 xl:grid-cols-2">
              <Card>
                <CardHeader><CardTitle>Resolution compliance by day</CardTitle><CardDescription>{a.metric_note}</CardDescription></CardHeader>
                <CardContent>
                  <div className="h-56" role="img" aria-label="Daily resolution SLA compliance">
                    <ResponsiveContainer width="100%" height="100%">
                      <LineChart data={a.daily.map((d) => ({ ...d, pct: d.compliance == null ? null : Math.round(d.compliance * 100) }))} margin={{ top: 8, right: 12, left: -16, bottom: 0 }}>
                        <CartesianGrid stroke="var(--border)" vertical={false} />
                        <XAxis dataKey="date" tick={{ fontSize: 11, fill: "var(--muted-foreground)" }} tickLine={false} axisLine={false} />
                        <YAxis domain={[0, 100]} unit="%" tick={{ fontSize: 11, fill: "var(--muted-foreground)" }} tickLine={false} axisLine={false} />
                        <Tooltip cursor={{ stroke: "var(--border-strong)" }} content={({ active, payload, label }) => active && payload?.length ? (
                          <div className="rounded-md border border-border bg-surface px-2.5 py-1.5 text-xs shadow-sm"><p className="font-medium">{label}</p>
                            <p className="text-muted-foreground">{(payload[0].payload as { pct: number }).pct}% · {(payload[0].payload as { met: number }).met} met, {(payload[0].payload as { breached: number }).breached} breached</p></div>) : null} />
                        <Line type="linear" dataKey="pct" stroke="var(--accent)" strokeWidth={2} dot={{ r: 4, strokeWidth: 2, stroke: "var(--surface)", fill: "var(--accent)" }} isAnimationActive={false} />
                      </LineChart>
                    </ResponsiveContainer>
                  </div>
                </CardContent>
              </Card>
              <Card>
                <CardHeader><CardTitle>Breaches by priority</CardTitle><CardDescription>Resolved tickets that missed the resolution target.</CardDescription></CardHeader>
                <CardContent>
                  <div className="h-56" role="img" aria-label="Breached tickets per priority">
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart data={a.by_priority.map((p) => ({ ...p, label: humanize(p.priority) }))} margin={{ top: 8, right: 12, left: -16, bottom: 0 }}>
                        <CartesianGrid stroke="var(--border)" vertical={false} />
                        <XAxis dataKey="label" tick={{ fontSize: 11, fill: "var(--muted-foreground)" }} tickLine={false} axisLine={false} />
                        <YAxis allowDecimals={false} tick={{ fontSize: 11, fill: "var(--muted-foreground)" }} tickLine={false} axisLine={false} />
                        <Tooltip cursor={{ fill: "var(--surface-muted)" }} content={({ active, payload, label }) => active && payload?.length ? (
                          <div className="rounded-md border border-border bg-surface px-2.5 py-1.5 text-xs shadow-sm"><p className="font-medium">{label}</p>
                            <p className="text-muted-foreground">{(payload[0].payload as { breached: number }).breached} breached of {(payload[0].payload as { met: number }).met + (payload[0].payload as { breached: number }).breached}</p></div>) : null} />
                        <Bar dataKey="breached" fill="var(--accent)" radius={[4, 4, 0, 0]} isAnimationActive={false} />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                </CardContent>
              </Card>
            </div>
          )}
          {a.by_category.length > 0 && (
            <Card>
              <CardHeader><CardTitle>By category</CardTitle></CardHeader>
              <table className="w-full text-sm">
                <thead className="border-b border-border bg-surface-muted/60 text-left text-xs font-medium text-muted-foreground"><tr><th className="px-4 py-2">Category</th><th className="px-4 py-2 text-right">Met</th><th className="px-4 py-2 text-right">Breached</th><th className="px-4 py-2 text-right">Compliance</th></tr></thead>
                <tbody className="divide-y divide-border tabular-nums">{a.by_category.map((c) => <tr key={c.category}><td className="px-4 py-2">{humanize(c.category)}</td><td className="px-4 py-2 text-right">{c.met}</td><td className="px-4 py-2 text-right">{c.breached}</td><td className="px-4 py-2 text-right">{pct(c.compliance)}</td></tr>)}</tbody>
              </table>
            </Card>
          )}
        </>
      )}
    </div>
  );
}

export function SLAView() {
  const qc = useQueryClient();
  const [tab, setTab] = useState<(typeof TABS)[number][0]>("monitor");
  useRealtime((e) => { if (e.event.startsWith("ticket.") || e.event === "notification.created") qc.invalidateQueries({ queryKey: ["sla"] }); });
  return (
    <>
      <PageHeader title="SLA Management" description="Deadlines on your business calendar, live breach risk with the reasons behind it, workload and compliance." />
      <div role="tablist" aria-label="SLA sections" className="mb-5 inline-flex rounded-md border border-border bg-surface-muted p-0.5">
        {TABS.map(([k, label]) => (
          <button key={k} role="tab" aria-selected={tab === k} onClick={() => setTab(k)}
            className={cn("rounded px-3 py-1 text-sm font-medium", tab === k ? "bg-surface shadow-sm" : "text-muted-foreground hover:text-foreground")}>{label}</button>
        ))}
      </div>
      {tab === "monitor" ? <Monitor /> : tab === "analytics" ? <Analytics /> : <PoliciesPanel />}
    </>
  );
}
