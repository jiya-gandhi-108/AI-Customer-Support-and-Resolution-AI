"use client";

import { useQuery } from "@tanstack/react-query";
import { fmtMinutes, SLABadge } from "@/components/sla/sla-badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { ErrorState } from "@/components/ui/error-state";
import { Skeleton } from "@/components/ui/skeleton";
import { api } from "@/lib/api";
import { dateTime, humanize, relativeTime } from "@/lib/format";
import { useRealtime } from "@/lib/realtime";
import type { SLAMetricView, TicketSLA } from "@/lib/types";

function Metric({ label, m }: { label: string; m: SLAMetricView }) {
  if (!m.due_at) return null;
  const pct = m.target_minutes && m.elapsed_minutes != null ? Math.min(m.elapsed_minutes / m.target_minutes, 1) : 0;
  const done = !!m.completed_at;
  return (
    <div>
      <div className="flex items-center justify-between text-xs">
        <span className="font-medium">{label}</span>
        <span className="text-muted-foreground">{done ? `${humanize(m.status)} · ${dateTime(m.completed_at)}` : m.status === "paused" ? "Paused" : `due ${dateTime(m.due_at)}`}</span>
      </div>
      <div className="mt-1 h-1.5 rounded-full bg-surface-muted" role="progressbar" aria-label={`${label} time used`} aria-valuenow={Math.round(pct * 100)} aria-valuemin={0} aria-valuemax={100}>
        <div className={`h-1.5 rounded-full ${m.status === "breached" ? "bg-danger" : pct >= 0.75 ? "bg-warning" : "bg-accent"}`} style={{ width: `${Math.max(pct * 100, 2)}%` }} />
      </div>
      <p className="mt-0.5 text-[11px] text-muted-foreground">
        Target {fmtMinutes(m.target_minutes)} · elapsed {fmtMinutes(m.elapsed_minutes)}{!done && m.remaining_minutes != null ? ` · ${m.remaining_minutes >= 0 ? `${fmtMinutes(m.remaining_minutes)} left` : fmtMinutes(m.remaining_minutes)}` : ""}
      </p>
    </div>
  );
}

/** SLA target, elapsed and remaining time, status, explained breach risk and escalation for one ticket. */
export function TicketSLACard({ ticketId }: { ticketId: string }) {
  const q = useQuery({ queryKey: ["tickets", "sla", ticketId], queryFn: () => api<TicketSLA>(`/tickets/${ticketId}/sla`), refetchInterval: 60_000 });
  useRealtime((e) => { if (e.event.startsWith("ticket.") || e.event === "notification.created") q.refetch(); });
  return (
    <Card>
      <CardHeader><CardTitle className="flex items-center justify-between">SLA {q.data && <SLABadge status={q.data.status} />}</CardTitle></CardHeader>
      <CardContent className="space-y-4 text-sm">
        {q.isPending ? <Skeleton className="h-32" /> : q.isError ? <ErrorState error={q.error} /> : !q.data.policy ? (
          <p className="text-muted-foreground">No SLA policy applies to this ticket.</p>
        ) : (
          <>
            <p className="text-xs text-muted-foreground">{q.data.policy.name} · {q.data.policy.business_hours ? `business hours (${q.data.policy.timezone})` : "24/7"}{q.data.paused_minutes ? ` · paused ${fmtMinutes(q.data.paused_minutes)} in total` : ""}</p>
            <Metric label="First response" m={q.data.first_response} />
            <Metric label="Resolution" m={q.data.resolution} />
            {q.data.risk != null && (
              <div>
                <p className="text-xs font-medium">Breach risk: {Math.round(q.data.risk * 100)}% <span className="font-normal text-muted-foreground">({q.data.risk_level}; alert at {Math.round((q.data.policy.at_risk_threshold) * 100)}%)</span></p>
                <ul className="mt-1 space-y-0.5 text-xs">
                  {q.data.factors.map((f) => (
                    <li key={f.key} className="flex justify-between gap-2"><span>{f.detail}</span><span className="tabular-nums text-muted-foreground">+{Math.round(f.weight * 100)}</span></li>
                  ))}
                </ul>
                <p className="mt-1 text-[10px] text-muted-foreground">Rule-based score from these factors; not a trained prediction.</p>
              </div>
            )}
            {q.data.escalated_at && <p className="text-xs text-danger">Escalated by SLA policy {relativeTime(q.data.escalated_at)}</p>}
            {q.data.events.length > 0 && (
              <details className="text-xs">
                <summary className="cursor-pointer text-muted-foreground">SLA history ({q.data.events.length})</summary>
                <ul className="mt-1 space-y-0.5">{q.data.events.map((e, i) => <li key={i}>{humanize(e.type)} · {humanize(e.metric)} · {dateTime(e.at)}{e.detail ? ` — ${e.detail}` : ""}</li>)}</ul>
              </details>
            )}
          </>
        )}
      </CardContent>
    </Card>
  );
}
