"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, FlaskConical } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useState } from "react";
import { compactMinutes, TrendChart } from "@/components/analytics/charts";
import { ChartCard, fmtMinutes, fmtValue, KeyBars, KindNote, MetricTile, PeriodPicker, SERIES, usePeriod } from "@/components/analytics/kit";
import { PageHeader } from "@/components/layout/page-header";
import { withRates } from "@/components/overview/overview-view";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { ErrorState } from "@/components/ui/error-state";
import { Skeleton } from "@/components/ui/skeleton";
import { useToast } from "@/components/ui/toast";
import { api, apiBlob, errorMessage } from "@/lib/api";
import { useSession } from "@/lib/auth";
import { dateTime, humanize } from "@/lib/format";
import type { AgentRow, AIData, KnowledgeData, SupportData } from "@/lib/types";
import { cn } from "@/lib/utils";

const TABS = [["support", "Support"], ["ai", "AI"], ["knowledge", "Knowledge"], ["agents", "Agents"]] as const;
type Tab = (typeof TABS)[number][0];
const pct = (v: number) => `${Math.round(v * 100)}%`;

function useSection<T>(tab: Tab) {
  const { query } = usePeriod();
  return useQuery({ queryKey: ["analytics", tab, query], queryFn: () => api<T>(`/analytics/${tab}`, { query }) });
}

function Grid({ children }: { children: React.ReactNode }) {
  return <div className="grid grid-cols-2 gap-4 md:grid-cols-3 xl:grid-cols-5">{children}</div>;
}

function Loading() {
  return <div className="space-y-6"><div className="grid grid-cols-2 gap-4 md:grid-cols-5">{Array.from({ length: 10 }).map((_, i) => <Skeleton key={i} className="h-[92px]" />)}</div><Skeleton className="h-72" /></div>;
}

function Support() {
  const q = useSection<SupportData>("support");
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  if (!q.data) return <Loading />;
  const m = q.data.metrics;
  return (
    <div className="space-y-6">
      <Grid>
        <MetricTile label="Tickets created" metric={m.tickets_created} />
        <MetricTile label="Tickets resolved" metric={m.tickets_resolved} />
        <MetricTile label="Open now" metric={m.open_tickets} />
        <MetricTile label="Escalated" metric={m.escalated} goodWhenUp={false} />
        <MetricTile label="Backlog at period end" metric={m.backlog} goodWhenUp={false} />
        <MetricTile label="Avg first response" metric={m.first_response_minutes} goodWhenUp={false} />
        <MetricTile label="Median first response" metric={m.first_response_median_minutes} />
        <MetricTile label="Avg resolution time" metric={m.resolution_minutes} goodWhenUp={false} />
        <MetricTile label="CSAT" metric={m.csat} emptyHint="No ratings yet" />
        <MetricTile label="SLA compliance (resolution)" metric={m.sla_compliance} />
      </Grid>
      <div className="grid gap-6 lg:grid-cols-2">
        <TrendChart title="Created vs resolved" kind="bar" rows={q.data.daily}
          series={[{ key: "created", label: "Created", color: SERIES.a }, { key: "resolved", label: "Resolved", color: SERIES.b }]} />
        <TrendChart title="Backlog" description="Open tickets at the end of each day" rows={q.data.daily} series={[{ key: "backlog", label: "Open", color: SERIES.one }]} />
        <TrendChart title="Median resolution time" rows={q.data.daily} series={[{ key: "resolution_median_min", label: "Resolution", color: SERIES.one }]} format={fmtMinutes} axisFormat={compactMinutes} />
        <TrendChart title="CSAT" description="Average customer rating per day" rows={q.data.daily} domain={[1, 5]} series={[{ key: "csat", label: "Rating", color: SERIES.one }]} format={(v) => v.toFixed(1)} emptyText="No customer ratings in this period." />
        <ChartCard title="Categories" empty={!q.data.categories.length} rows={q.data.categories} columns={[{ key: "key", label: "Category", format: (v) => humanize(String(v)) }, { key: "count", label: "Tickets" }]}>
          <div className="h-full overflow-y-auto pr-1"><KeyBars items={q.data.categories} /></div>
        </ChartCard>
        <TrendChart title="SLA compliance" rows={q.data.daily} domain={[0, 1]} series={[{ key: "sla_rate", label: "Met", color: SERIES.one }]} format={pct} emptyText="No SLA deadlines were decided in this period." />
      </div>
    </div>
  );
}

function Evaluation({ data }: { data: AIData }) {
  const qc = useQueryClient();
  const toast = useToast();
  const { can } = useSession();
  const ev = data.evaluation;
  const running = ev?.status === "running";
  useQuery({
    queryKey: ["analytics", "evaluation-poll"],
    queryFn: async () => { const r = await api<{ evaluation: AIData["evaluation"] }>("/analytics/evaluations/latest"); if (r.evaluation?.status !== "running") qc.invalidateQueries({ queryKey: ["analytics", "ai"] }); return r; },
    enabled: running, refetchInterval: 2000,
  });
  const run = useMutation({
    mutationFn: () => api("/analytics/evaluations", { method: "POST" }),
    onSuccess: () => { toast.success("Evaluation started"); qc.invalidateQueries({ queryKey: ["analytics", "ai"] }); },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const m = ev?.metrics ?? {};
  const rows: [string, string][] = [
    ["intent_top1", "Intent accuracy (top 1)"], ["entity_order_id_precision", "Order ID precision"], ["entity_order_id_recall", "Order ID recall"],
    ["language", "Language detection"], ["multi_intent_all_found", "Multi-intent found"], ["follow_up_detected", "Follow-ups detected"],
    ["injection_recall", "Prompt injections caught"], ["injection_false_positive_rate", "Injection false alarms"],
  ];
  return (
    <Card>
      <CardHeader className="flex-row items-start justify-between gap-3">
        <div>
          <CardTitle className="flex items-center gap-2"><FlaskConical className="size-4" />Evaluation on the labelled test set</CardTitle>
          <CardDescription>Intent and entity accuracy can&apos;t be read off live traffic (there are no answer keys), so they&apos;re measured here.</CardDescription>
        </div>
        {can("quality:manage") && <Button size="sm" variant="secondary" disabled={running || run.isPending} onClick={() => run.mutate()}>{running ? "Running…" : "Run evaluation"}</Button>}
      </CardHeader>
      <CardContent>
        {!ev ? <p className="text-sm text-muted-foreground">Not measured yet. Run the evaluation to score the AI&apos;s understanding with the provider this workspace uses.</p>
          : ev.status === "failed" ? <p className="text-sm text-danger">The last run failed ({ev.error ?? "unknown error"}).</p>
          : running ? <Skeleton className="h-24" /> : (
            <>
              <p className="mb-3 text-xs text-muted-foreground">
                {ev.cases} cases · {ev.provider} ({ev.model}) · {dateTime(ev.finished_at)} · {ev.failures} misses ·{" "}
                {ev.human_reviewed_cases ? `${ev.human_reviewed_cases} labels human-reviewed` : <span className="text-warning">labels are drafts, not yet human-reviewed</span>}
              </p>
              <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
                {rows.filter(([k]) => m[k]).map(([k, label]) => (
                  <div key={k} className="rounded-lg border border-border px-3 py-2">
                    <p className="text-[11px] text-muted-foreground">{label}</p>
                    <p className="text-base font-semibold tabular-nums">{fmtValue(m[k].value, "ratio")}</p>
                    <p className="text-[11px] text-muted-foreground">n = {m[k].n}</p>
                  </div>
                ))}
              </div>
            </>
          )}
      </CardContent>
    </Card>
  );
}

function AI() {
  const q = useSection<AIData>("ai");
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  if (!q.data) return <Loading />;
  const d = q.data;
  const m = d.metrics;
  return (
    <div className="space-y-6">
      <Grid>
        <MetricTile label="AI-handled conversations" metric={m.ai_handled_conversations} />
        <MetricTile label="Resolved by AI" metric={m.ai_resolved_conversations} hint="no agent reply" />
        <MetricTile label="AI resolution rate" metric={m.ai_resolution_rate} />
        <MetricTile label="Human takeover rate" metric={m.human_takeover_rate} goodWhenUp={false} />
        <MetricTile label="Clarification rate" metric={m.clarification_rate} />
        <MetricTile label="Intent accuracy" metric={m.intent_accuracy} emptyHint="Run the evaluation below" />
        <MetricTile label="Entity recall (order IDs)" metric={m.entity_recall} emptyHint="Run the evaluation below" />
        <MetricTile label="Retrieval found a relevant source" metric={m.retrieval_relevant_rate} />
        <MetricTile label="Tool success" metric={m.tool_success} emptyHint="No tools ran" />
        <MetricTile label="Response quality (avg)" metric={m.quality_score} />
        <MetricTile label="Latency p50" metric={m.latency_p50_ms} goodWhenUp={false} />
        <MetricTile label="Latency p95" metric={m.latency_p95_ms} goodWhenUp={false} />
        <MetricTile label="Tokens" metric={m.tokens} hint={`${d.tokens.input.toLocaleString()} in · ${d.tokens.output.toLocaleString()} out`} />
        <MetricTile label="Estimated cost" metric={m.estimated_cost_usd} emptyHint="Not estimated" />
        <MetricTile label="Executions" metric={m.executions} />
      </Grid>
      {d.cost_note && <p className="text-xs text-muted-foreground">{d.cost_note}</p>}
      <Evaluation data={d} />
      <div className="grid gap-6 lg:grid-cols-2">
        <TrendChart title="AI vs human resolution" kind="bar" rows={d.daily}
          series={[{ key: "ai_resolved", label: "AI only", color: SERIES.a }, { key: "human_resolved", label: "With an agent", color: SERIES.b }]} />
        <TrendChart title="Execution success rate" rows={withRates(d.daily)} domain={[0, 1]} series={[{ key: "exec_success", label: "Success", color: SERIES.one }]} format={pct} emptyText="The AI didn't run in this period." />
        <ChartCard title="Outcomes" description="What each execution ended with" empty={!d.outcomes.length} rows={d.outcomes} columns={[{ key: "key", label: "Outcome", format: (v) => humanize(String(v)) }, { key: "count", label: "Executions" }]}>
          <KeyBars items={d.outcomes} />
        </ChartCard>
        <ChartCard title="Quality checks" description="Outcome of the response quality engine" empty={!d.quality_outcomes.some((x) => x.count)} rows={d.quality_outcomes} columns={[{ key: "key", label: "Outcome", format: (v) => humanize(String(v)) }, { key: "count", label: "Replies" }]}>
          <KeyBars items={d.quality_outcomes} />
        </ChartCard>
      </div>
      <Card>
        <CardHeader><CardTitle>Tools</CardTitle><CardDescription>Calls in this period, by tool</CardDescription></CardHeader>
        <CardContent>
          {!d.tools.length ? <p className="text-sm text-muted-foreground">No tools ran in this period.</p> : (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead className="text-left text-xs text-muted-foreground"><tr><th className="py-1.5">Tool</th><th>Calls</th><th>Succeeded</th><th>Failed</th><th>Blocked by policy</th><th>Success</th><th>p50 latency</th></tr></thead>
                <tbody className="divide-y divide-border">
                  {d.tools.map((t) => (
                    <tr key={t.tool}><td className="py-1.5 font-mono text-xs">{t.tool}</td><td>{t.calls}</td><td>{t.succeeded}</td><td>{t.failed}</td><td>{t.blocked}</td><td>{fmtValue(t.success_rate, "ratio")}</td><td>{fmtValue(t.latency_p50_ms, "ms")}</td></tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </CardContent>
      </Card>
      {d.providers.length > 0 && <p className="text-xs text-muted-foreground">Providers: {d.providers.map((p) => `${p.key} (${p.count})`).join(", ")}</p>}
    </div>
  );
}

function Knowledge() {
  const q = useSection<KnowledgeData>("knowledge");
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  if (!q.data) return <Loading />;
  const d = q.data;
  const m = d.metrics;
  const rows = d.daily.map((r) => ({ ...r, rate: Number(r.asked) ? Number(r.answered) / Number(r.asked) : null }));
  return (
    <div className="space-y-6">
      <Grid>
        <MetricTile label="Retrieval success" metric={m.retrieval_success} hint="knowledge questions with a relevant source" />
        <MetricTile label="Unanswered questions" metric={m.unanswered_questions} goodWhenUp={false} />
        <MetricTile label="Open knowledge gaps" metric={m.open_gaps} goodWhenUp={false} />
        <MetricTile label="Active documents" metric={m.active_documents} />
        <MetricTile label="Never retrieved" metric={m.documents_never_retrieved} goodWhenUp={false} />
      </Grid>
      <div className="grid gap-6 lg:grid-cols-2">
        <TrendChart title="Retrieval success" description="Share of knowledge questions the AI found a relevant source for" rows={rows} domain={[0, 1]}
          series={[{ key: "rate", label: "Found a source", color: SERIES.one }]} format={pct} emptyText="No knowledge questions in this period." />
        <Card>
          <CardHeader><CardTitle>Most cited articles</CardTitle><CardDescription>Sources quoted in AI replies this period</CardDescription></CardHeader>
          <CardContent>
            {!d.cited_articles.length ? <p className="text-sm text-muted-foreground">No articles were cited in this period.</p> : (
              <ul className="space-y-1.5 text-sm">{d.cited_articles.map((a) => <li key={a.document_id} className="flex justify-between gap-2"><span className="truncate">{a.title}{a.category && <span className="text-muted-foreground"> · {a.category}</span>}</span><span className="tabular-nums text-muted-foreground">{a.citations}</span></li>)}</ul>
            )}
          </CardContent>
        </Card>
        <Card>
          <CardHeader><CardTitle>Unanswered questions</CardTitle><CardDescription>No relevant source, or too weak a match</CardDescription></CardHeader>
          <CardContent>
            {!d.unanswered.length ? <p className="text-sm text-muted-foreground">None in this period.</p> : (
              <ul className="space-y-1.5 text-sm">{d.unanswered.map((u, i) => <li key={i} className="flex justify-between gap-2"><span className="truncate" dir="auto">&ldquo;{u.question}&rdquo;</span><span className="tabular-nums text-muted-foreground">{u.count}×</span></li>)}</ul>
            )}
          </CardContent>
        </Card>
        <Card>
          <CardHeader className="flex-row items-center justify-between"><div><CardTitle>Open gaps</CardTitle><CardDescription>By affected conversations</CardDescription></div><Link href="/knowledge?tab=gaps" className="text-xs text-accent hover:underline">Knowledge gaps</Link></CardHeader>
          <CardContent>
            {!d.top_gaps.length ? <p className="text-sm text-muted-foreground">No open gaps.</p> : (
              <ul className="space-y-1.5 text-sm">{d.top_gaps.map((g) => <li key={g.id} className="flex justify-between gap-2"><span className="truncate">{g.topic}</span><span className="tabular-nums text-muted-foreground">{g.conversations}</span></li>)}</ul>
            )}
            {d.never_retrieved.length > 0 && <p className="mt-3 text-xs text-muted-foreground">Never retrieved: {d.never_retrieved.map((x) => x.title).join(", ")}</p>}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}

function Agents() {
  const q = useSection<{ agents: AgentRow[] }>("agents");
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  if (!q.data) return <Loading />;
  return (
    <Card>
      <CardHeader><CardTitle>Agents</CardTitle><CardDescription>Resolved, replies, CSAT and escalation for this period; workload is current</CardDescription></CardHeader>
      <CardContent className="overflow-x-auto">
        {!q.data.agents.length ? <p className="text-sm text-muted-foreground">No agents yet.</p> : (
          <table className="w-full text-sm">
            <thead className="text-left text-xs text-muted-foreground">
              <tr><th className="py-1.5">Agent</th><th>Resolved</th><th>Median resolution</th><th>Replies</th><th>Open now</th><th>CSAT</th><th>SLA met</th><th>Escalation rate</th></tr>
            </thead>
            <tbody className="divide-y divide-border">
              {q.data.agents.map((a) => (
                <tr key={a.user_id}>
                  <td className="py-2"><p className="font-medium">{a.name}</p><p className="text-xs text-muted-foreground">{humanize(a.role)}</p></td>
                  <td className="tabular-nums">{a.tickets_resolved}</td>
                  <td className="tabular-nums">{fmtMinutes(a.resolution_median_min)}</td>
                  <td className="tabular-nums">{a.replies}</td>
                  <td className="tabular-nums">{a.open_workload}</td>
                  <td className="tabular-nums">{a.csat == null ? "—" : `${a.csat.toFixed(1)} (n=${a.csat_n})`}</td>
                  <td className="tabular-nums">{fmtValue(a.sla_rate, "ratio")}</td>
                  <td className="tabular-nums" title={`${a.assigned_in_period} tickets assigned in this period`}>{fmtValue(a.escalation_rate, "ratio")}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </CardContent>
    </Card>
  );
}

export function AnalyticsView() {
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const toast = useToast();
  const { can } = useSession();
  const { query } = usePeriod();
  const tab = (TABS.find(([k]) => k === params.get("tab"))?.[0] ?? "support") as Tab;
  const [exporting, setExporting] = useState(false);
  const go = (t: Tab) => {
    const p = new URLSearchParams(params.toString());
    p.set("tab", t);
    router.replace(`${pathname}?${p.toString()}`, { scroll: false });
  };
  const download = async () => {
    setExporting(true);
    try {
      const blob = await apiBlob(`/analytics/${tab}/export?start=${query.start}&end=${query.end}`);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `resolveai-${tab}-${query.start}-to-${query.end}.csv`;
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 30_000);
    } catch (e) { toast.error(errorMessage(e)); } finally { setExporting(false); }
  };
  return (
    <>
      <PageHeader title="Analytics" description="Support, AI, knowledge and agent metrics from recorded events."
        actions={<>
          <PeriodPicker />
          {can("analytics:export") && <Button variant="secondary" size="sm" disabled={exporting} onClick={download}><Download className="size-4" />{exporting ? "Exporting…" : "Export CSV"}</Button>}
        </>} />
      <div className="mb-4 flex gap-1 border-b border-border" role="tablist">
        {TABS.map(([k, label]) => (
          <button key={k} role="tab" aria-selected={tab === k} onClick={() => go(k)}
            className={cn("-mb-px border-b-2 px-3 py-2 text-sm font-medium", tab === k ? "border-accent text-foreground" : "border-transparent text-muted-foreground hover:text-foreground")}>{label}</button>
        ))}
      </div>
      <div className="mb-4"><KindNote /></div>
      {tab === "support" ? <Support /> : tab === "ai" ? <AI /> : tab === "knowledge" ? <Knowledge /> : <Agents />}
      {tab === "support" && <p className="mt-4 text-xs text-muted-foreground"><Badge className="mr-1">Note</Badge>CSAT counts only ratings customers gave in the chat widget after their conversation was resolved.</p>}
    </>
  );
}
