"use client";

import { Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { axis, ChartCard, shortDate, tooltipStyle, type Column } from "@/components/analytics/kit";
import type { DailyRow } from "@/lib/types";

export type Series = { key: string; label: string; color: string };

/** A daily trend: lines (rates, durations) or grouped bars (counts). Gaps stay gaps: days without data aren't zero. */
/** Compact axis labels: whole hours for durations, so ticks never wrap. */
export function compactMinutes(v: number): string {
  if (v < 60) return `${Math.round(v)}m`;
  if (v < 1440 * 2) return `${Math.round(v / 60)}h`;
  return `${Math.round(v / 1440)}d`;
}

export function TrendChart({ title, description, rows, series, kind = "line", format = (v) => String(v), axisFormat, emptyText, domain }: {
  title: string; description?: string; rows: DailyRow[]; series: Series[]; kind?: "line" | "bar";
  format?: (v: number) => string; axisFormat?: (v: number) => string; emptyText?: string; domain?: [number, number];
}) {
  const hasData = rows.some((r) => series.some((s) => r[s.key] != null && r[s.key] !== 0));
  const columns: Column[] = [
    { key: "date", label: "Date", format: (v) => shortDate(String(v)) },
    ...series.map((s) => ({ key: s.key, label: s.label, format: (v: unknown) => (v == null ? "—" : format(Number(v))) })),
  ];
  const tick = (v: string) => shortDate(v);
  const fmt = (v: unknown) => (v == null ? "No data" : format(Number(v)));
  return (
    <ChartCard title={title} description={description} legend={series.map((s) => ({ label: s.label, color: s.color }))}
      empty={!hasData} emptyText={emptyText} rows={rows} columns={columns}>
      <ResponsiveContainer width="100%" height="100%">
        {kind === "bar" ? (
          <BarChart data={rows} margin={{ top: 4, right: 4, bottom: 0, left: -12 }} barGap={2}>
            <CartesianGrid stroke="var(--border)" vertical={false} />
            <XAxis dataKey="date" tickFormatter={tick} {...axis} minTickGap={16} />
            <YAxis allowDecimals={false} {...axis} width={40} />
            <Tooltip {...tooltipStyle} labelFormatter={(l) => shortDate(String(l))} formatter={(v, n) => [fmt(v), series.find((s) => s.key === n)?.label ?? n]} />
            {series.map((s) => <Bar key={s.key} dataKey={s.key} fill={s.color} radius={[4, 4, 0, 0]} maxBarSize={18} isAnimationActive={false} />)}
          </BarChart>
        ) : (
          <LineChart data={rows} margin={{ top: 4, right: 8, bottom: 0, left: -12 }}>
            <CartesianGrid stroke="var(--border)" vertical={false} />
            <XAxis dataKey="date" tickFormatter={tick} {...axis} minTickGap={16} />
            <YAxis {...axis} width={48} tickFormatter={(v) => (axisFormat ?? format)(Number(v))} domain={domain ?? ["auto", "auto"]} />
            <Tooltip {...tooltipStyle} labelFormatter={(l) => shortDate(String(l))} formatter={(v, n) => [fmt(v), series.find((s) => s.key === n)?.label ?? n]} />
            {series.map((s) => (
              <Line key={s.key} type="linear" dataKey={s.key} stroke={s.color} strokeWidth={2} connectNulls={false}
                dot={{ r: 3, strokeWidth: 2, stroke: "var(--surface)", fill: s.color }} activeDot={{ r: 5 }} isAnimationActive={false} />
            ))}
          </LineChart>
        )}
      </ResponsiveContainer>
    </ChartCard>
  );
}
