"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { Download, ScrollText, Search, ShieldCheck, ShieldX, X } from "lucide-react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useState } from "react";
import { isoDay } from "@/components/analytics/kit";
import { ExecutionInspector } from "@/components/audit/execution-inspector";
import { PageHeader } from "@/components/layout/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Checkbox, Input, Select } from "@/components/ui/input";
import { Pagination } from "@/components/ui/pagination";
import { TableSkeleton } from "@/components/ui/skeleton";
import { useToast } from "@/components/ui/toast";
import { api, apiBlob, errorMessage, toQuery } from "@/lib/api";
import { useSession } from "@/lib/auth";
import { dateTime, humanize } from "@/lib/format";
import type { AuditLogRow, ExecutionRow } from "@/lib/types";
import { cn } from "@/lib/utils";

const EX_STATUS = ["succeeded", "escalated", "waiting_approval", "failed", "running"];
const OUTCOMES = ["answered", "clarified", "escalated", "awaiting_approval", "resolved_with_data", "blocked"];

function useParam() {
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const set = (next: Record<string, string | null>) => {
    const p = new URLSearchParams(params.toString());
    for (const [k, v] of Object.entries(next)) if (v == null || v === "") p.delete(k); else p.set(k, v);
    router.replace(`${pathname}?${p.toString()}`, { scroll: false });
  };
  return { params, set };
}

async function download(path: string, name: string, onError: (m: string) => void) {
  try {
    const url = URL.createObjectURL(await apiBlob(path));
    const a = document.createElement("a");
    a.href = url;
    a.download = name;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 30_000);
  } catch (e) { onError(errorMessage(e)); }
}

function DateRange({ start, end, onChange }: { start: string; end: string; onChange: (s: string, e: string) => void }) {
  return (
    <div className="flex items-center gap-1">
      <Input type="date" aria-label="From date" className="h-9 w-36 text-xs" value={start} max={isoDay(new Date())} onChange={(e) => onChange(e.target.value, end)} />
      <span className="text-xs text-muted-foreground">to</span>
      <Input type="date" aria-label="To date" className="h-9 w-36 text-xs" value={end} max={isoDay(new Date())} onChange={(e) => onChange(start, e.target.value)} />
    </div>
  );
}

function Executions() {
  const { params, set } = useParam();
  const toast = useToast();
  const { can } = useSession();
  const [search, setSearch] = useState(params.get("q") ?? "");
  const f = {
    q: params.get("q") ?? "", status: params.get("status") ?? "", outcome: params.get("outcome") ?? "", node: params.get("node") ?? "",
    errors_only: params.get("errors") === "1" ? "true" : "", start: params.get("start") ?? "", end: params.get("end") ?? "",
  };
  const page = Number(params.get("page") ?? 1);
  const selected = params.get("execution");
  const q = useQuery({
    queryKey: ["audit", "executions", f, page],
    queryFn: () => api<{ items: ExecutionRow[]; total: number; page: number; page_size: number; nodes: string[] }>("/audit/executions", { query: { ...f, page, page_size: 25 } }),
  });
  const filtered = Object.values(f).some(Boolean);
  return (
    <div className={cn("grid gap-6", selected && "xl:grid-cols-[minmax(0,1fr)_minmax(0,1.1fr)]")}>
      <div>
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <form className="relative" onSubmit={(e) => { e.preventDefault(); set({ q: search.trim() || null, page: null }); }}>
            <Search className="pointer-events-none absolute left-2.5 top-2.5 size-4 text-muted-foreground" />
            <Input className="w-72 pl-8 font-mono text-xs" placeholder="Execution or conversation ID" value={search} onChange={(e) => setSearch(e.target.value)} aria-label="Search by execution or conversation ID" />
          </form>
          <Select className="w-40" aria-label="Status" value={f.status} onChange={(e) => set({ status: e.target.value, page: null })}>
            <option value="">Any status</option>{EX_STATUS.map((s) => <option key={s} value={s}>{humanize(s)}</option>)}
          </Select>
          <Select className="w-44" aria-label="Outcome" value={f.outcome} onChange={(e) => set({ outcome: e.target.value, page: null })}>
            <option value="">Any outcome</option>{OUTCOMES.map((s) => <option key={s} value={s}>{humanize(s)}</option>)}
          </Select>
          <Select className="w-48" aria-label="Node" value={f.node} onChange={(e) => set({ node: e.target.value, page: null })}>
            <option value="">Any node</option>{(q.data?.nodes ?? []).map((n) => <option key={n} value={n}>{n}</option>)}
          </Select>
          <DateRange start={f.start} end={f.end} onChange={(s, e) => set({ start: s, end: e, page: null })} />
          <label className="flex items-center gap-1.5 text-sm"><Checkbox checked={f.errors_only === "true"} onChange={(e) => set({ errors: e.target.checked ? "1" : null, page: null })} />Errors only</label>
          {filtered && <Button variant="ghost" size="sm" onClick={() => { setSearch(""); set({ q: null, status: null, outcome: null, node: null, errors: null, start: null, end: null, page: null }); }}>Clear</Button>}
          {can("audit:export") && (
            <Button variant="secondary" size="sm" className="ml-auto" onClick={() => download(`/audit/executions/export${toQuery({ ...f, format: "csv" })}`, `resolveai-executions-${isoDay(new Date())}.csv`, toast.error)}>
              <Download className="size-4" />Export
            </Button>
          )}
        </div>
        {q.isError ? <ErrorState error={q.error} onRetry={() => q.refetch()} /> : !q.data ? <TableSkeleton /> : !q.data.items.length ? (
          <EmptyState icon={ScrollText} title={filtered ? "No executions match" : "No AI executions yet"} description={filtered ? "Try a different filter or a full ID." : "Every AI run on a customer message is recorded here."} />
        ) : (
          <Card className="overflow-hidden">
            <table className="w-full text-sm">
              <thead className="border-b border-border bg-surface-muted text-left text-xs text-muted-foreground">
                <tr><th className="px-3 py-2">When</th><th>Intent</th><th>Status</th><th>Outcome</th><th className="text-right pr-3">Duration</th></tr>
              </thead>
              <tbody className="divide-y divide-border">
                {q.data.items.map((r) => (
                  <tr key={r.id} className={cn("cursor-pointer hover:bg-surface-muted/50", selected === r.id && "bg-accent-soft/60")} onClick={() => set({ execution: r.id })}
                    tabIndex={0} onKeyDown={(e) => e.key === "Enter" && set({ execution: r.id })} aria-selected={selected === r.id}>
                    <td className="px-3 py-2 text-xs text-muted-foreground">{dateTime(r.started_at)}</td>
                    <td>{humanize(r.intent)}{r.language && r.language !== "en" ? <span className="text-xs text-muted-foreground"> · {r.language}</span> : null}</td>
                    <td><Badge tone={r.status === "failed" ? "danger" : r.status === "escalated" ? "warning" : r.status === "succeeded" ? "success" : "accent"}>{humanize(r.status)}</Badge>{r.has_error && <Badge tone="danger" className="ml-1">error</Badge>}</td>
                    <td className="text-xs">{humanize(r.outcome)}</td>
                    <td className="pr-3 text-right text-xs tabular-nums text-muted-foreground">{r.duration_ms ?? "—"}ms</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <div className="border-t border-border px-3 py-2"><Pagination page={q.data.page} pageSize={q.data.page_size} total={q.data.total} onPage={(p) => set({ page: String(p) })} /></div>
          </Card>
        )}
      </div>
      {selected && (
        <Card className="relative p-5 xl:sticky xl:top-4 xl:max-h-[calc(100vh-2rem)] xl:overflow-y-auto">
          <Button variant="ghost" size="icon-sm" className="absolute right-3 top-3" aria-label="Close inspector" onClick={() => set({ execution: null })}><X className="size-4" /></Button>
          <ExecutionInspector id={selected} />
        </Card>
      )}
    </div>
  );
}

function AuditLog() {
  const { params, set } = useParam();
  const toast = useToast();
  const { can } = useSession();
  const [action, setAction] = useState(params.get("action") ?? "");
  const [ref, setRef] = useState(params.get("ref") ?? "");
  const [expanded, setExpanded] = useState<number | null>(null);
  const f = {
    action: params.get("action") ?? "", actor_type: params.get("actor") ?? "", entity_type: params.get("entity") ?? "",
    ref: params.get("ref") ?? "", start: params.get("start") ?? "", end: params.get("end") ?? "",
  };
  const page = Number(params.get("page") ?? 1);
  const q = useQuery({
    queryKey: ["audit", "logs", f, page],
    queryFn: () => api<{ items: AuditLogRow[]; total: number; page: number; page_size: number; facets: { actor_types: string[]; entity_types: string[] } }>("/audit/logs", { query: { ...f, page, page_size: 50 } }),
  });
  const verify = useMutation({
    mutationFn: () => api<{ ok: boolean; checked: number; first_broken_id: number | null; verified_at: string }>("/audit/logs/verify"),
    onError: (e) => toast.error(errorMessage(e)),
  });
  const filtered = Object.values(f).some(Boolean);
  return (
    <div>
      <div className="mb-4 flex flex-wrap items-center gap-3 rounded-lg border border-border bg-surface px-4 py-3 text-sm">
        <ShieldCheck className="size-4 text-accent" />
        <p className="flex-1 text-muted-foreground">Entries are append-only (the database rejects edits and deletes) and each one includes a hash of the one before, so any change breaks the chain.</p>
        {verify.data && (
          verify.data.ok
            ? <span className="flex items-center gap-1 text-success"><ShieldCheck className="size-4" />Intact · {verify.data.checked} entries checked</span>
            : <span className="flex items-center gap-1 text-danger"><ShieldX className="size-4" />Chain broken at entry #{verify.data.first_broken_id}</span>
        )}
        <Button size="sm" variant="secondary" disabled={verify.isPending} onClick={() => verify.mutate()}>{verify.isPending ? "Verifying…" : "Verify integrity"}</Button>
      </div>
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <form onSubmit={(e) => { e.preventDefault(); set({ action: action.trim() || null, ref: ref.trim() || null, page: null }); }} className="flex flex-wrap gap-2">
          <Input className="w-52" placeholder="Action, e.g. tool. or ticket." value={action} onChange={(e) => setAction(e.target.value)} aria-label="Action starts with" />
          <Input className="w-64 font-mono text-xs" placeholder="Conversation, execution or record ID" value={ref} onChange={(e) => setRef(e.target.value)} aria-label="Related ID" />
          <Button type="submit" size="sm" variant="secondary">Search</Button>
        </form>
        <Select className="w-36" aria-label="Actor" value={f.actor_type} onChange={(e) => set({ actor: e.target.value, page: null })}>
          <option value="">Any actor</option>{(q.data?.facets.actor_types ?? []).map((a) => <option key={a} value={a}>{humanize(a)}</option>)}
        </Select>
        <Select className="w-44" aria-label="Record type" value={f.entity_type} onChange={(e) => set({ entity: e.target.value, page: null })}>
          <option value="">Any record type</option>{(q.data?.facets.entity_types ?? []).map((a) => <option key={a} value={a}>{humanize(a)}</option>)}
        </Select>
        <DateRange start={f.start} end={f.end} onChange={(s, e) => set({ start: s, end: e, page: null })} />
        {filtered && <Button variant="ghost" size="sm" onClick={() => { setAction(""); setRef(""); set({ action: null, ref: null, actor: null, entity: null, start: null, end: null, page: null }); }}>Clear</Button>}
        {can("audit:export") && (
          <div className="ml-auto flex gap-1">
            <Button variant="secondary" size="sm" onClick={() => download(`/audit/logs/export${toQuery({ ...f, format: "csv" })}`, `resolveai-audit-log-${isoDay(new Date())}.csv`, toast.error)}><Download className="size-4" />CSV</Button>
            <Button variant="secondary" size="sm" onClick={() => download(`/audit/logs/export${toQuery({ ...f, format: "json" })}`, `resolveai-audit-log-${isoDay(new Date())}.json`, toast.error)}>JSON</Button>
          </div>
        )}
      </div>
      {q.isError ? <ErrorState error={q.error} onRetry={() => q.refetch()} /> : !q.data ? <TableSkeleton /> : !q.data.items.length ? (
        <EmptyState icon={ScrollText} title={filtered ? "No entries match" : "No audit entries yet"} description="Sign-ins, changes, AI executions, tool calls, approvals and exports are recorded here." />
      ) : (
        <Card className="overflow-hidden">
          <table className="w-full text-sm">
            <thead className="border-b border-border bg-surface-muted text-left text-xs text-muted-foreground">
              <tr><th className="px-3 py-2">#</th><th>When</th><th>Actor</th><th>Action</th><th>Record</th><th /></tr>
            </thead>
            <tbody className="divide-y divide-border">
              {q.data.items.map((r) => (
                <LogRow key={r.id} r={r} open={expanded === r.id} onToggle={() => setExpanded(expanded === r.id ? null : r.id)} onExecution={(id) => set({ tab: "executions", execution: id })} />
              ))}
            </tbody>
          </table>
          <div className="border-t border-border px-3 py-2"><Pagination page={q.data.page} pageSize={q.data.page_size} total={q.data.total} onPage={(p) => set({ page: String(p) })} /></div>
        </Card>
      )}
    </div>
  );
}

function LogRow({ r, open, onToggle, onExecution }: { r: AuditLogRow; open: boolean; onToggle: () => void; onExecution: (id: string) => void }) {
  return (
    <>
      <tr className="hover:bg-surface-muted/40">
        <td className="px-3 py-2 font-mono text-xs text-muted-foreground">{r.id}</td>
        <td className="text-xs text-muted-foreground">{dateTime(r.created_at)}</td>
        <td className="text-xs">{r.actor ?? (r.actor_type === "ai" ? "AI" : humanize(r.actor_type))}</td>
        <td className="font-mono text-xs">{r.action}</td>
        <td className="text-xs text-muted-foreground">{r.entity_type ? `${humanize(r.entity_type)}` : "—"}{r.execution_id && <button type="button" className="ml-2 text-accent hover:underline" onClick={() => onExecution(r.execution_id!)}>execution</button>}</td>
        <td className="pr-3 text-right"><button type="button" className="text-xs text-accent hover:underline" aria-expanded={open} onClick={onToggle}>{open ? "Hide" : "Details"}</button></td>
      </tr>
      {open && (
        <tr><td colSpan={6} className="bg-surface-muted/40 px-3 py-2 text-xs">
          <dl className="grid grid-cols-[120px_1fr] gap-x-3 gap-y-1">
            <dt className="text-muted-foreground">Record ID</dt><dd className="break-all font-mono">{r.entity_id ?? "—"}</dd>
            <dt className="text-muted-foreground">Conversation</dt><dd className="break-all font-mono">{r.conversation_id ?? "—"}</dd>
            <dt className="text-muted-foreground">Request</dt><dd className="font-mono">{r.request_id ?? "—"}</dd>
            <dt className="text-muted-foreground">Entry hash</dt><dd className="break-all font-mono">{r.row_hash}</dd>
          </dl>
          <pre className="mt-2 max-h-56 overflow-auto rounded-md bg-slate-900 p-2 text-[11px] text-slate-100">{JSON.stringify(r.data, null, 2)}</pre>
        </td></tr>
      )}
    </>
  );
}

export function AuditView() {
  const { params, set } = useParam();
  const { can } = useSession();
  const tab = params.get("tab") === "log" ? "log" : "executions";
  if (!can("audit:read")) {
    return (
      <>
        <PageHeader title="Audit Logs" />
        <EmptyState icon={ShieldCheck} title="You don't have access to audit logs" description="Managers, administrators and owners can inspect AI decisions and the audit trail." />
      </>
    );
  }
  return (
    <>
      <PageHeader title="Audit Logs" description="Trace every AI decision from the customer's message to the reply, and review every recorded change." />
      <div className="mb-4 flex gap-1 border-b border-border" role="tablist">
        {([["executions", "AI decisions"], ["log", "Audit log"]] as const).map(([k, label]) => (
          <button key={k} role="tab" aria-selected={tab === k}
            onClick={() => set({ tab: k === "executions" ? null : k, page: null, execution: null, q: null, status: null, outcome: null, node: null, errors: null, action: null, ref: null, actor: null, entity: null, start: null, end: null })}
            className={cn("-mb-px border-b-2 px-3 py-2 text-sm font-medium", tab === k ? "border-accent text-foreground" : "border-transparent text-muted-foreground hover:text-foreground")}>{label}</button>
        ))}
      </div>
      {tab === "executions" ? <Executions /> : <AuditLog />}
    </>
  );
}
