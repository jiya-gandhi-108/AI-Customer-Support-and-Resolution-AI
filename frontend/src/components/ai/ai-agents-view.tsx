"use client";

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bot, Cpu, Wrench, Workflow } from "lucide-react";
import { useState } from "react";
import { ExecutionDrawer } from "@/components/ai/execution-drawer";
import { PageHeader } from "@/components/layout/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Checkbox, Field, Input } from "@/components/ui/input";
import { Pagination } from "@/components/ui/pagination";
import { Skeleton, TableSkeleton } from "@/components/ui/skeleton";
import { useToast } from "@/components/ui/toast";
import { api, errorMessage } from "@/lib/api";
import { useSession } from "@/lib/auth";
import { humanize, relativeTime } from "@/lib/format";
import { useRealtime } from "@/lib/realtime";
import type { AISettings, ExecutionBrief, Page, ToolInfo } from "@/lib/types";

const CURRENT_PHASE = 5;

function Thresholds({ settings }: { settings: AISettings }) {
  const { can } = useSession();
  const qc = useQueryClient();
  const toast = useToast();
  const [form, setForm] = useState({ ...settings.thresholds, analyze_in_human_mode: settings.analyze_in_human_mode });
  const editable = can("workspace:manage");
  const save = useMutation({
    mutationFn: () => api<AISettings>("/ai/settings", { method: "PUT", body: form }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["ai-settings"] }); toast.success("AI settings saved"); },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <Card>
      <CardHeader>
        <CardTitle>Decision thresholds</CardTitle>
        <CardDescription>Calibrate these with the evaluation runner (eval/README.md). Don&apos;t rely on the model&apos;s self-reported confidence.</CardDescription>
      </CardHeader>
      <CardContent>
        <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
          <Field label="Minimum intent score to act" htmlFor="th-intent" hint="Below this, the AI asks a clarifying question.">
            <Input id="th-intent" type="number" step="0.05" min={0} max={1} value={form.intent_min} disabled={!editable}
              onChange={(e) => setForm({ ...form, intent_min: Number(e.target.value) })} />
          </Field>
          <Field label="Minimum language confidence" htmlFor="th-lang" hint="Below this, replies use the workspace default language.">
            <Input id="th-lang" type="number" step="0.05" min={0} max={1} value={form.language_min} disabled={!editable}
              onChange={(e) => setForm({ ...form, language_min: Number(e.target.value) })} />
          </Field>
          <Field label="Clarifications before hand-off" htmlFor="th-clar" hint="After this many unanswered clarifications, a person takes over.">
            <Input id="th-clar" type="number" min={1} max={5} value={form.max_clarifications} disabled={!editable}
              onChange={(e) => setForm({ ...form, max_clarifications: Number(e.target.value) })} />
          </Field>
          <label className="flex items-center gap-2 text-sm">
            <Checkbox checked={form.analyze_in_human_mode} disabled={!editable}
              onChange={(e) => setForm({ ...form, analyze_in_human_mode: e.target.checked })} />
            Annotate messages in Human mode (intent, entities, sentiment — no replies)
          </label>
          {editable && <div className="flex justify-end"><Button type="submit" disabled={save.isPending}>Save</Button></div>}
        </form>
      </CardContent>
    </Card>
  );
}

export function AIAgentsView() {
  const qc = useQueryClient();
  const [page, setPage] = useState(1);
  const [traceId, setTraceId] = useState<string | null>(null);
  const settings = useQuery({ queryKey: ["ai-settings"], queryFn: () => api<AISettings>("/ai/settings") });
  const runs = useQuery({
    queryKey: ["executions", "list", page],
    queryFn: () => api<Page<ExecutionBrief>>("/ai/executions", { query: { page, page_size: 15 } }),
    placeholderData: keepPreviousData,
  });
  useRealtime((e) => { if (e.event === "ai.execution.completed") qc.invalidateQueries({ queryKey: ["executions", "list"] }); });
  const s = settings.data;
  const tools = useQuery({ queryKey: ["tools"], queryFn: () => api<ToolInfo[]>("/tools") });

  return (
    <>
      <PageHeader title="AI Agents" description="How the resolution engine understands, decides and hands off. Every run is recorded." />
      <div className="grid gap-6 lg:grid-cols-3">
        <Card>
          <CardHeader><CardTitle className="flex items-center gap-2"><Cpu className="size-4" />Model</CardTitle></CardHeader>
          <CardContent>
            {!s ? <Skeleton className="h-24" /> : (
              <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 text-sm">
                <dt className="text-muted-foreground">Provider</dt>
                <dd className="flex items-center gap-2">{humanize(s.provider.provider)}
                  {s.provider.configured ? <Badge tone="success">Connected</Badge> : <Badge tone="warning">No API key — rule-based fallback</Badge>}</dd>
                <dt className="text-muted-foreground">Model</dt><dd className="font-mono text-xs">{s.provider.model}</dd>
                <dt className="text-muted-foreground">Fallback</dt><dd>{humanize(s.provider.fallback)}</dd>
                <dt className="text-muted-foreground">Runs in</dt><dd>{s.execution_mode === "celery" ? "Background worker" : s.execution_mode === "inline" ? "API process" : "Disabled"}</dd>
                <dt className="text-muted-foreground">Cost tracking</dt><dd>{s.provider.pricing_configured ? "Estimated from configured prices" : "Prices not configured"}</dd>
                <dt className="text-muted-foreground">Graph</dt><dd className="font-mono text-xs">{s.graph_version}</dd>
              </dl>
            )}
          </CardContent>
        </Card>
        <div className="lg:col-span-2">{s ? <Thresholds key={JSON.stringify(s.thresholds)} settings={s} /> : <Skeleton className="h-64" />}</div>
      </div>

      <Card className="mt-6">
        <CardHeader><CardTitle className="flex items-center gap-2"><Workflow className="size-4" />Resolution pipeline</CardTitle>
          <CardDescription>The LangGraph steps, in order. Steps planned for later phases are recorded as skipped in every run, so traces already show the full path.</CardDescription></CardHeader>
        <CardContent>
          {!s ? <Skeleton className="h-40" /> : (
            <ol className="grid gap-2 sm:grid-cols-2 xl:grid-cols-4">
              {s.pipeline.map((p, i) => (
                <li key={p.node} className="rounded-md border border-border p-3">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono text-xs font-medium">{i + 1}. {p.node}</span>
                    {p.phase <= CURRENT_PHASE ? <Badge tone="success">Active</Badge> : <Badge>Phase {p.phase}</Badge>}
                  </div>
                  <p className="mt-1 text-xs text-muted-foreground">{p.description}</p>
                </li>
              ))}
            </ol>
          )}
        </CardContent>
      </Card>

      <Card className="mt-6">
        <CardHeader><CardTitle className="flex items-center gap-2"><Wrench className="size-4" />Tool registry</CardTitle>
          <CardDescription>Everything the AI and agents can do. Arguments are validated, identifiers verified, and every call is audited. The AI only touches verified records of the current customer.</CardDescription></CardHeader>
        {!tools.data ? <CardContent><Skeleton className="h-40" /></CardContent> : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="border-b border-border bg-surface-muted/60 text-left text-xs font-medium text-muted-foreground">
                <tr><th className="px-4 py-2.5">Tool</th><th className="px-4 py-2.5">Category</th><th className="px-4 py-2.5">Type</th><th className="px-4 py-2.5">AI may use</th><th className="px-4 py-2.5">Approval</th></tr>
              </thead>
              <tbody className="divide-y divide-border">
                {tools.data.map((t) => (
                  <tr key={t.name}>
                    <td className="px-4 py-2"><p className="font-mono text-xs font-medium">{t.name}</p><p className="text-xs text-muted-foreground">{t.description}</p></td>
                    <td className="px-4 py-2 text-muted-foreground">{humanize(t.category)}</td>
                    <td className="px-4 py-2">{t.read_only ? <Badge>Read-only</Badge> : <Badge tone="warning">Changes data</Badge>}</td>
                    <td className="px-4 py-2">{t.ai_allowed ? "Yes" : "Agents only"}</td>
                    <td className="px-4 py-2">{t.approval === "policy" ? <Badge tone="danger">Required (policy)</Badge> : t.approval === "always" ? <Badge tone="danger">Always</Badge> : "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <Card className="mt-6">
        <CardHeader><CardTitle className="flex items-center gap-2"><Bot className="size-4" />Recent executions</CardTitle></CardHeader>
        {runs.isPending ? <TableSkeleton rows={5} /> : runs.isError ? <ErrorState error={runs.error} onRetry={() => runs.refetch()} /> :
          !runs.data.items.length ? <EmptyState icon={Bot} title="No AI runs yet" description="Runs appear when customers send messages, or when an agent asks Copilot for a suggestion." /> : (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead className="border-b border-border bg-surface-muted/60 text-left text-xs font-medium text-muted-foreground">
                  <tr><th className="px-4 py-2.5">When</th><th className="px-4 py-2.5">Status</th><th className="px-4 py-2.5">Outcome</th>
                    <th className="px-4 py-2.5">Intent</th><th className="px-4 py-2.5">Language</th><th className="px-4 py-2.5">Provider</th>
                    <th className="px-4 py-2.5 text-right">Latency</th><th className="px-4 py-2.5 text-right">Tokens</th><th className="px-4 py-2.5 text-right">Est. cost</th></tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {runs.data.items.map((r) => (
                    <tr key={r.id} className="cursor-pointer hover:bg-surface-muted/50" onClick={() => setTraceId(r.id)}>
                      <td className="px-4 py-2.5 text-muted-foreground">{relativeTime(r.started_at)}</td>
                      <td className="px-4 py-2.5"><Badge tone={r.status === "failed" ? "danger" : r.status === "escalated" ? "warning" : r.status === "running" ? "accent" : "success"}>{humanize(r.status)}</Badge></td>
                      <td className="max-w-xs truncate px-4 py-2.5" title={r.outcome_reason ?? undefined}>{humanize(r.outcome)}</td>
                      <td className="px-4 py-2.5">{humanize(r.top_intent)}</td>
                      <td className="px-4 py-2.5 uppercase text-muted-foreground">{r.language ?? "—"}</td>
                      <td className="px-4 py-2.5 text-muted-foreground">{r.provider ?? "—"}</td>
                      <td className="px-4 py-2.5 text-right tabular-nums">{r.duration_ms != null ? `${r.duration_ms} ms` : "—"}</td>
                      <td className="px-4 py-2.5 text-right tabular-nums">{r.total_input_tokens + r.total_output_tokens}</td>
                      <td className="px-4 py-2.5 text-right tabular-nums">{r.estimated_cost_usd != null ? `$${Number(r.estimated_cost_usd).toFixed(5)}` : "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        {runs.data && runs.data.total > 0 && <Pagination page={page} pageSize={15} total={runs.data.total} onPage={setPage} />}
      </Card>
      <ExecutionDrawer executionId={traceId} onClose={() => setTraceId(null)} />
    </>
  );
}
