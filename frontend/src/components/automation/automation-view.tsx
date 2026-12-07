"use client";

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Workflow } from "lucide-react";
import { useState } from "react";
import { OP_LABEL, RuleDialog, type RuleDraft } from "@/components/automation/rule-builder";
import { PageHeader } from "@/components/layout/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Checkbox, Select } from "@/components/ui/input";
import { Pagination } from "@/components/ui/pagination";
import { Skeleton, TableSkeleton } from "@/components/ui/skeleton";
import { useToast } from "@/components/ui/toast";
import { api, errorMessage } from "@/lib/api";
import { useSession } from "@/lib/auth";
import { humanize, relativeTime } from "@/lib/format";
import type { AutomationCatalogue, AutomationExecution, AutomationRule, Page } from "@/lib/types";

const BLANK: RuleDraft = { name: "", description: null, trigger: "ticket.created", conditions: { match: "all", conditions: [] }, actions: [{ type: "add_tag", tag: "" }], is_enabled: true, run_order: 100, stop_processing: false };

function summarise(r: Pick<AutomationRule, "conditions" | "actions">, cat: AutomationCatalogue): string {
  const conds = r.conditions.conditions.map((c) => {
    const f = cat.fields.find((x) => x.key === c.field);
    const v = Array.isArray(c.value) ? c.value.map((x) => humanize(String(x))).join(", ") : c.value == null ? "" : humanize(String(c.value));
    return `${f?.label ?? c.field} ${OP_LABEL[c.op] ?? c.op} ${v}`.trim();
  });
  const acts = r.actions.map((a) => cat.actions.find((x) => x.type === a.type)?.label ?? a.type);
  return `${conds.length ? `If ${conds.join(r.conditions.match === "all" ? " and " : " or ")}` : "Always"} → ${acts.join(", ")}`;
}

export function AutomationView() {
  const qc = useQueryClient();
  const toast = useToast();
  const { can } = useSession();
  const cat = useQuery({ queryKey: ["automation", "catalogue"], queryFn: () => api<AutomationCatalogue>("/automation/catalogue"), staleTime: Infinity });
  const rules = useQuery({ queryKey: ["automation", "rules"], queryFn: () => api<AutomationRule[]>("/automation/rules") });
  const [hist, setHist] = useState({ status: "", page: 1 });
  const execs = useQuery({
    queryKey: ["automation", "executions", hist],
    queryFn: () => api<Page<AutomationExecution>>("/automation/executions", { query: { status: hist.status, page: hist.page, page_size: 15 } }),
    placeholderData: keepPreviousData,
  });
  const [editing, setEditing] = useState<{ id: string | null; draft: RuleDraft } | null>(null);
  const toggle = useMutation({
    mutationFn: (r: AutomationRule) => api(`/automation/rules/${r.id}`, { method: "PATCH", body: { is_enabled: !r.is_enabled } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["automation", "rules"] }),
    onError: (e) => toast.error(errorMessage(e)),
  });
  const remove = useMutation({
    mutationFn: (id: string) => api(`/automation/rules/${id}`, { method: "DELETE" }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["automation"] }); toast.success("Rule deleted"); },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const editable = can("automation:manage");
  const c = cat.data;
  const triggerLabel = (k: string) => c?.triggers.find((t) => t.key === k)?.label ?? k;

  return (
    <>
      <PageHeader title="Automation Rules" description="Trigger → conditions → actions. Rules are structured settings checked against an allow-list; nothing user-written ever runs as code."
        actions={editable && c ? <Button onClick={() => setEditing({ id: null, draft: { ...BLANK, name: "New rule" } })}><Plus />New rule</Button> : undefined} />
      <div className="grid gap-6 xl:grid-cols-[1fr_340px]">
        <Card>
          <CardHeader><CardTitle>Rules</CardTitle><CardDescription>Run in order for each event. Actions taken by rules don&apos;t trigger other rules.</CardDescription></CardHeader>
          {rules.isPending || !c ? <TableSkeleton /> : rules.isError ? <ErrorState error={rules.error} onRetry={() => rules.refetch()} /> :
            rules.data.length === 0 ? <EmptyState icon={Workflow} title="No rules yet" description="Start from a template on the right, or build your own." /> : (
              <ul className="divide-y divide-border">
                {rules.data.map((r) => (
                  <li key={r.id} className="flex items-start gap-3 px-4 py-3">
                    <Checkbox aria-label={`Enable ${r.name}`} className="mt-1" checked={r.is_enabled} disabled={!editable || toggle.isPending} onChange={() => toggle.mutate(r)} />
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-medium">{r.name}</span>
                        <Badge>{triggerLabel(r.trigger)}</Badge>
                        {!r.is_enabled && <Badge>Off</Badge>}
                        {r.failures_7d > 0 && <Badge tone="danger">{r.failures_7d} failure(s) this week</Badge>}
                      </div>
                      <p className="mt-0.5 text-xs text-muted-foreground">{summarise(r, c)}</p>
                      <p className="mt-0.5 text-[11px] text-muted-foreground">Ran {r.execution_count}×{r.last_executed_at ? ` · last ${relativeTime(r.last_executed_at)}` : ""} · order {r.run_order}{r.stop_processing ? " · stops later rules" : ""}</p>
                    </div>
                    {editable && (
                      <div className="flex gap-1">
                        <Button size="sm" variant="secondary" onClick={() => setEditing({ id: r.id, draft: { name: r.name, description: r.description, trigger: r.trigger, conditions: r.conditions, actions: r.actions, is_enabled: r.is_enabled, run_order: r.run_order, stop_processing: r.stop_processing } })}>Edit</Button>
                        <Button size="sm" variant="ghost" className="text-danger" disabled={remove.isPending} onClick={() => remove.mutate(r.id)}>Delete</Button>
                      </div>
                    )}
                  </li>
                ))}
              </ul>
            )}
        </Card>
        <Card>
          <CardHeader><CardTitle>Templates</CardTitle><CardDescription>Common rules to start from. You can edit everything before saving.</CardDescription></CardHeader>
          <CardContent>
            {!c ? <Skeleton className="h-40" /> : (
              <ul className="space-y-3">
                {c.templates.map((t) => (
                  <li key={t.key} className="text-sm">
                    <p className="font-medium">{t.name}</p>
                    <p className="text-xs text-muted-foreground">{t.description}</p>
                    {editable && <Button size="sm" variant="ghost" className="-ml-2 mt-0.5 text-accent" onClick={() => setEditing({ id: null, draft: { ...BLANK, name: t.name, description: t.description, trigger: t.trigger, conditions: t.conditions, actions: t.actions } })}>Use template</Button>}
                  </li>
                ))}
              </ul>
            )}
          </CardContent>
        </Card>
      </div>

      <Card className="mt-6">
        <div className="flex flex-wrap items-center gap-2 border-b border-border p-3">
          <p className="mr-auto text-sm font-medium">Execution history</p>
          <Select aria-label="Status" className="w-36" value={hist.status} onChange={(e) => setHist({ status: e.target.value, page: 1 })}>
            <option value="">All</option><option value="succeeded">Succeeded</option><option value="failed">Failed</option>
          </Select>
        </div>
        {execs.isPending ? <TableSkeleton /> : execs.isError ? <ErrorState error={execs.error} onRetry={() => execs.refetch()} /> :
          execs.data.items.length === 0 ? <EmptyState icon={Workflow} title="No runs yet" description="Runs appear here when a rule's conditions match." /> : (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead className="border-b border-border bg-surface-muted/60 text-left text-xs font-medium text-muted-foreground">
                  <tr><th className="px-4 py-2">Rule</th><th className="px-4 py-2">Event</th><th className="px-4 py-2">Result</th><th className="px-4 py-2">Details</th><th className="px-4 py-2">When</th></tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {execs.data.items.map((e) => (
                    <tr key={e.id}>
                      <td className="px-4 py-2 font-medium">{e.rule_name}</td>
                      <td className="px-4 py-2 text-xs">{triggerLabel(e.trigger_event)} · <a className="text-accent hover:underline" href={e.subject_type === "ticket" ? `/tickets/${e.subject_id}` : `/inbox?c=${e.subject_id}`}>{e.subject_type}</a></td>
                      <td className="px-4 py-2">{e.status === "succeeded" ? <Badge tone="success">Succeeded</Badge> : <Badge tone="danger">Failed</Badge>}</td>
                      <td className="max-w-md px-4 py-2 text-xs text-muted-foreground">
                        {e.error ?? e.actions_result.slice(1).map((r) => `${humanize(String(r.action))}${r.skipped ? ` (skipped: ${String(r.skipped)})` : ""}`).join(" · ")}
                      </td>
                      <td className="px-4 py-2 text-xs text-muted-foreground">{relativeTime(e.created_at)}{e.duration_ms != null ? ` · ${e.duration_ms} ms` : ""}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        {execs.data && execs.data.total > 15 && <Pagination page={hist.page} pageSize={15} total={execs.data.total} onPage={(p) => setHist({ ...hist, page: p })} />}
      </Card>
      {editing && c && <RuleDialog id={editing.id} initial={editing.draft} cat={c} onClose={() => setEditing(null)} />}
    </>
  );
}
