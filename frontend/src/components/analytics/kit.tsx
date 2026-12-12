"use client";

import { ArrowDownRight, ArrowUpRight, Table2 } from "lucide-react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { humanize } from "@/lib/format";
import type { Metric, MetricUnit } from "@/lib/types";
import { cn } from "@/lib/utils";

/** Chart colours: two validated categorical slots (CVD-safe pair) plus the app accent for single series. */
export const SERIES = { a: "#257de0", b: "#f47230", one: "var(--accent)" } as const;

// ---------------------------------------------------------------- formatting

export function fmtMinutes(m: number | null | undefined): string {
  if (m == null) return "—";
  if (m < 60) return `${Math.round(m)}m`;
  if (m < 60 * 24) {
    const h = Math.floor(m / 60);
    const r = Math.round(m % 60);
    return r ? `${h}h ${r}m` : `${h}h`;
  }
  const d = Math.floor(m / 1440);
  const h = Math.round((m % 1440) / 60);
  return h ? `${d}d ${h}h` : `${d}d`;
}

export function fmtValue(value: number | null | undefined, unit: MetricUnit): string {
  if (value == null) return "—";
  switch (unit) {
    case "ratio": return `${(value * 100).toFixed(value >= 0.995 || value === 0 ? 0 : 1)}%`;
    case "minutes": return fmtMinutes(value);
    case "ms": return value >= 1000 ? `${(value / 1000).toFixed(1)}s` : `${Math.round(value)}ms`;
    case "score_5": return `${value.toFixed(1)} / 5`;
    case "score_1": return value.toFixed(2);
    case "usd": return value < 0.01 && value > 0 ? `$${value.toFixed(4)}` : `$${value.toFixed(2)}`;
    case "tokens": return value >= 10_000 ? `${(value / 1000).toFixed(1)}k` : value.toLocaleString();
    default: return value.toLocaleString();
  }
}

/** Change vs the previous period: null when either side has no data (never a fake "+100 %"). */
export function delta(m: Metric): { text: string; up: boolean } | null {
  if (m.value == null || m.previous == null) return null;
  if (m.unit === "ratio") {
    const pts = (m.value - m.previous) * 100;
    if (Math.abs(pts) < 0.05) return { text: "no change", up: true };
    return { text: `${pts > 0 ? "+" : ""}${pts.toFixed(1)} pts`, up: pts > 0 };
  }
  if (m.previous === 0) return m.value === 0 ? { text: "no change", up: true } : { text: `+${fmtValue(m.value, m.unit)} (none before)`, up: true };
  const pct = ((m.value - m.previous) / m.previous) * 100;
  if (Math.abs(pct) < 0.5) return { text: "no change", up: true };
  return { text: `${pct > 0 ? "+" : ""}${Math.round(pct)}%`, up: pct > 0 };
}

// ---------------------------------------------------------------- period

export const PRESETS = [7, 30, 90] as const;

export function isoDay(d: Date): string {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

/** The selected period lives in the URL (?days= or ?start=&end=) so views are shareable. */
export function usePeriod() {
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const start = params.get("start");
  const end = params.get("end");
  const days = Number(params.get("days") ?? 30);
  const query = start && end ? { start, end } : (() => {
    const e = new Date();
    const s = new Date();
    s.setDate(e.getDate() - ((PRESETS as readonly number[]).includes(days) ? days : 30) + 1);
    return { start: isoDay(s), end: isoDay(e) };
  })();
  const set = (next: Record<string, string | null>) => {
    const p = new URLSearchParams(params.toString());
    for (const [k, v] of Object.entries(next)) if (v == null) p.delete(k); else p.set(k, v);
    router.replace(`${pathname}?${p.toString()}`, { scroll: false });
  };
  return { query, custom: !!(start && end), days, set };
}

export function PeriodPicker() {
  const { query, custom, days, set } = usePeriod();
  const [open, setOpen] = useState(false);
  const [from, setFrom] = useState(query.start);
  const [to, setTo] = useState(query.end);
  return (
    <div className="flex flex-wrap items-center gap-2">
      <div className="inline-flex rounded-lg border border-border bg-surface p-0.5" role="group" aria-label="Period">
        {PRESETS.map((d) => (
          <button key={d} type="button" aria-pressed={!custom && days === d}
            onClick={() => { setOpen(false); set({ days: String(d), start: null, end: null }); }}
            className={cn("rounded-md px-2.5 py-1 text-xs font-medium", !custom && days === d ? "bg-accent text-white" : "text-muted-foreground hover:text-foreground")}>
            {d} days
          </button>
        ))}
        <button type="button" aria-pressed={custom} onClick={() => setOpen((o) => !o)}
          className={cn("rounded-md px-2.5 py-1 text-xs font-medium", custom ? "bg-accent text-white" : "text-muted-foreground hover:text-foreground")}>
          {custom ? `${query.start} → ${query.end}` : "Custom"}
        </button>
      </div>
      {open && (
        <form className="flex items-center gap-1.5" onSubmit={(e) => { e.preventDefault(); if (from && to) { set({ start: from <= to ? from : to, end: from <= to ? to : from, days: null }); setOpen(false); } }}>
          <Input type="date" aria-label="From" className="h-8 w-36 text-xs" value={from} max={isoDay(new Date())} onChange={(e) => setFrom(e.target.value)} />
          <Input type="date" aria-label="To" className="h-8 w-36 text-xs" value={to} max={isoDay(new Date())} onChange={(e) => setTo(e.target.value)} />
          <Button size="sm" type="submit">Apply</Button>
        </form>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- tiles

const KIND_LABEL: Record<string, string> = { evaluation: "Test set", estimate: "Estimate" };

export function MetricTile({ label, metric, hint, emptyHint, goodWhenUp = true }: {
  label: string; metric?: Metric; hint?: string; emptyHint?: string; goodWhenUp?: boolean;
}) {
  if (!metric) return <Skeleton className="h-[92px]" />;
  const d = delta(metric);
  const empty = metric.value == null;
  return (
    <Card>
      <CardContent className="py-4">
        <div className="flex items-start justify-between gap-2">
          <p className="text-xs text-muted-foreground">{label}</p>
          {KIND_LABEL[metric.kind] && <Badge tone={metric.kind === "estimate" ? "warning" : "accent"} className="px-1.5 py-0 text-[10px]">{KIND_LABEL[metric.kind]}</Badge>}
        </div>
        <p className={cn("mt-1 text-xl font-semibold tabular-nums", empty && "text-muted-foreground")}>{fmtValue(metric.value, metric.unit)}</p>
        <p className="mt-0.5 flex flex-wrap items-center gap-x-2 text-[11px] text-muted-foreground">
          {empty ? <span>{emptyHint ?? "No data in this period"}</span> : (
            <>
              {metric.n != null && metric.unit !== "count" && <span>n = {metric.n.toLocaleString()}</span>}
              {d && (
                <span className={cn("inline-flex items-center", d.text === "no change" ? "" : d.up === goodWhenUp ? "text-success" : "text-danger")}>
                  {d.text !== "no change" && (d.up ? <ArrowUpRight className="size-3" /> : <ArrowDownRight className="size-3" />)}
                  {d.text} vs previous
                </span>
              )}
              {hint && <span>{hint}</span>}
            </>
          )}
        </p>
      </CardContent>
    </Card>
  );
}

// ---------------------------------------------------------------- chart frame

export type Column = { key: string; label: string; format?: (v: unknown) => string };

/** A chart with title, legend, an honest empty state and a table view of the same numbers. */
export function ChartCard({ title, description, legend, empty, emptyText, rows, columns, children, className }: {
  title: string; description?: string; legend?: { label: string; color: string }[]; empty?: boolean; emptyText?: string;
  rows?: Record<string, unknown>[]; columns?: Column[]; children: React.ReactNode; className?: string;
}) {
  const [table, setTable] = useState(false);
  return (
    <Card className={className}>
      <CardHeader className="flex-row items-start justify-between gap-2">
        <div>
          <CardTitle>{title}</CardTitle>
          {description && <CardDescription>{description}</CardDescription>}
        </div>
        {rows && columns && !empty && (
          <Button variant="ghost" size="icon-sm" aria-pressed={table} aria-label={table ? "Show chart" : "Show as table"} title={table ? "Show chart" : "Show as table"} onClick={() => setTable((t) => !t)}>
            <Table2 className="size-4" />
          </Button>
        )}
      </CardHeader>
      <CardContent>
        {empty ? (
          <div className="flex h-48 items-center justify-center rounded-lg border border-dashed border-border text-center text-sm text-muted-foreground">
            {emptyText ?? "No data in this period yet."}
          </div>
        ) : table && rows && columns ? (
          <div className="max-h-64 overflow-auto rounded-lg border border-border">
            <table className="w-full text-xs">
              <thead className="sticky top-0 bg-surface-muted text-left text-muted-foreground">
                <tr>{columns.map((c) => <th key={c.key} className="px-3 py-1.5 font-medium">{c.label}</th>)}</tr>
              </thead>
              <tbody className="divide-y divide-border">
                {rows.map((r, i) => (
                  <tr key={i}>{columns.map((c) => <td key={c.key} className="px-3 py-1.5 tabular-nums">{c.format ? c.format(r[c.key]) : String(r[c.key] ?? "—")}</td>)}</tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <>
            {legend && legend.length > 1 && (
              <ul className="mb-2 flex flex-wrap gap-4 text-xs text-muted-foreground" aria-label="Legend">
                {legend.map((l) => <li key={l.label} className="flex items-center gap-1.5"><span className="inline-block size-2.5 rounded-sm" style={{ background: l.color }} />{l.label}</li>)}
              </ul>
            )}
            <div className="h-56">{children}</div>
          </>
        )}
      </CardContent>
    </Card>
  );
}

export const axis = { stroke: "var(--muted-foreground)", fontSize: 11, tickLine: false, axisLine: false } as const;
export const tooltipStyle = {
  contentStyle: { background: "var(--surface)", border: "1px solid var(--border)", borderRadius: 8, fontSize: 12 },
  labelStyle: { color: "var(--foreground)", fontWeight: 600 },
  cursor: { stroke: "var(--border-strong)", fill: "var(--surface-muted)" },
} as const;

export function shortDate(iso: string): string {
  const d = new Date(`${iso}T00:00:00`);
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

export function KindNote() {
  return (
    <p className="text-xs text-muted-foreground">
      All figures are computed from recorded tickets, conversations and AI executions. Widget test chats are excluded.
      <Badge tone="accent" className="mx-1 px-1.5 py-0 text-[10px]">Test set</Badge> figures are measured on the labelled evaluation set;
      <Badge tone="warning" className="mx-1 px-1.5 py-0 text-[10px]">Estimate</Badge> figures are derived from configured prices.
    </p>
  );
}

export function KeyBars({ items, label = humanize }: { items: { key: string; count: number }[]; label?: (k: string) => string }) {
  const max = Math.max(1, ...items.map((i) => i.count));
  return (
    <ul className="space-y-2">
      {items.map((i) => (
        <li key={i.key} className="text-sm">
          <div className="mb-0.5 flex justify-between gap-2"><span className="truncate">{label(i.key)}</span><span className="tabular-nums text-muted-foreground">{i.count}</span></div>
          <div className="h-2 rounded bg-surface-muted"><div className="h-2 rounded" style={{ width: `${(i.count / max) * 100}%`, background: SERIES.one }} /></div>
        </li>
      ))}
    </ul>
  );
}
