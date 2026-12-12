"use client";

import { useQuery } from "@tanstack/react-query";
import { CheckCircle2, ChevronDown, CircleDot, XCircle } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { ErrorState } from "@/components/ui/error-state";
import { Skeleton } from "@/components/ui/skeleton";
import { api } from "@/lib/api";
import { dateTime, humanize } from "@/lib/format";
import type { ExecutionTrail, TimelineEvent } from "@/lib/types";
import { cn } from "@/lib/utils";

const time = (iso: string) => new Date(iso).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit", second: "2-digit" });

function Step({ n, title, children, empty }: { n: number; title: string; children?: React.ReactNode; empty?: string }) {
  const hasContent = children !== null && children !== undefined && children !== false;
  return (
    <li className="grid grid-cols-[28px_1fr] gap-2 py-2.5">
      <span className="flex size-6 items-center justify-center rounded-full bg-surface-muted text-[11px] font-semibold text-muted-foreground">{n}</span>
      <div className="min-w-0">
        <p className="text-sm font-medium">{title}</p>
        <div className="mt-0.5 text-sm text-muted-foreground">{hasContent ? children : <span className="italic">{empty ?? "Not applicable to this request"}</span>}</div>
      </div>
    </li>
  );
}

function Json({ value }: { value: unknown }) {
  return <pre className="mt-1 max-h-60 overflow-auto rounded-md bg-slate-900 p-2 text-[11px] leading-relaxed text-slate-100">{JSON.stringify(value, null, 2)}</pre>;
}

const KIND_ICON: Record<string, string> = { message: "bg-sky-500", node: "bg-slate-400", tool: "bg-amber-500", approval: "bg-violet-500", quality: "bg-emerald-500", reply: "bg-accent", audit: "bg-slate-300", execution: "bg-slate-600" };

export function Timeline({ events }: { events: TimelineEvent[] }) {
  return (
    <ol className="relative space-y-2 border-l border-border pl-4">
      {events.map((e, i) => (
        <li key={i} className="relative">
          <span className={cn("absolute -left-[21px] top-1.5 size-2.5 rounded-full ring-2 ring-surface", KIND_ICON[e.kind] ?? "bg-slate-400", e.status === "error" || e.status === "failed" ? "bg-danger" : "")} />
          <p className="text-sm">
            <span className="mr-2 font-mono text-xs text-muted-foreground">{time(e.at)}</span>
            {e.label}
            {e.duration_ms != null && <span className="ml-1 text-xs text-muted-foreground">· {e.duration_ms}ms</span>}
            {e.attempt && e.attempt > 1 && <Badge tone="warning" className="ml-1">retry {e.attempt}</Badge>}
            {(e.status === "error" || e.status === "failed") && <Badge tone="danger" className="ml-1">{e.status}</Badge>}
          </p>
        </li>
      ))}
    </ol>
  );
}

export function ExecutionInspector({ id }: { id: string }) {
  const q = useQuery({ queryKey: ["audit", "execution", id], queryFn: () => api<ExecutionTrail>(`/audit/executions/${id}`) });
  const [tab, setTab] = useState<"trail" | "timeline" | "debug">("trail");
  const [open, setOpen] = useState<string | null>(null);
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  if (!q.data) return <div className="space-y-3"><Skeleton className="h-8 w-60" /><Skeleton className="h-96" /></div>;
  const { execution: ex, trail: t, timeline, debug } = q.data;
  const tabs = [["trail", "Decision trail"], ["timeline", `Timeline (${timeline.length})`], ...(debug ? [["debug", "Developer"]] : [])] as [typeof tab, string][];
  return (
    <div>
      <div className="mb-3 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
        <Badge tone={ex.status === "failed" ? "danger" : ex.status === "escalated" ? "warning" : ex.status === "waiting_approval" ? "accent" : "success"}>{humanize(ex.status)}</Badge>
        <span>{dateTime(ex.started_at)}</span>
        <span>· {ex.duration_ms ?? "—"}ms</span>
        <span>· {ex.provider} / {ex.model}</span>
        <span>· graph {q.data.graph_version}</span>
        {ex.conversation_id && <Link href={`/inbox?c=${ex.conversation_id}`} className="text-accent hover:underline">Open conversation</Link>}
      </div>
      <p className="mb-3 break-all font-mono text-[11px] text-muted-foreground">Execution {ex.id}</p>
      <div className="mb-3 flex gap-1 border-b border-border" role="tablist">
        {tabs.map(([k, label]) => (
          <button key={k} role="tab" aria-selected={tab === k} onClick={() => setTab(k)}
            className={cn("-mb-px border-b-2 px-3 py-1.5 text-sm", tab === k ? "border-accent font-medium" : "border-transparent text-muted-foreground hover:text-foreground")}>{label}</button>
        ))}
      </div>

      {tab === "trail" && (
        <>
          <p className="mb-1 text-xs text-muted-foreground">Recorded decisions, evidence and validation results. Private model reasoning isn&apos;t stored or shown.</p>
          <ol className="divide-y divide-border">
            <Step n={1} title="Original customer message">{t.original_message.text && <span dir="auto" className="text-foreground">&ldquo;{t.original_message.text}&rdquo;</span>}</Step>
            <Step n={2} title="Detected language">{t.language.code && <span>{t.language.code}</span>}</Step>
            <Step n={3} title="Normalized interpretation">{t.normalized && t.normalized !== t.original_message.text ? <span dir="auto">{t.normalized}</span> : t.normalized ? "Same as the original" : null}</Step>
            <Step n={4} title="Detected intent">{t.intents.length > 0 && <span>{t.intents.map((i) => `${humanize(i.label)} (${i.score.toFixed(2)})`).join(", ")}</span>}</Step>
            <Step n={5} title="Extracted entities" empty="None found">{t.entities.length > 0 && (
              <ul>{t.entities.map((e, i) => <li key={i}><span className="font-mono text-xs text-foreground">{e.normalized ?? e.value}</span> · {humanize(e.type)} · {e.verified ? <span className="text-success">verified</span> : <span className="text-warning">not verified</span>}{e.reason ? ` (${e.reason})` : ""}</li>)}</ul>
            )}</Step>
            <Step n={6} title="Sentiment and urgency">{(t.sentiment.sentiment || t.sentiment.urgency) && <span>{humanize(t.sentiment.sentiment)}{t.sentiment.urgency ? ` · urgency ${t.sentiment.urgency}` : ""}</span>}</Step>
            <Step n={7} title="Conversation context">{t.context.summary && <span>{t.context.summary}</span>}</Step>
            <Step n={8} title="Knowledge retrieved" empty="Nothing retrieved">{t.knowledge.length > 0 && (
              <ul>{t.knowledge.map((k, i) => <li key={i}>{k.title} › {k.section?.split(" > ").pop()}</li>)}</ul>
            )}</Step>
            <Step n={9} title="Retrieval relevance">{t.knowledge.length > 0 || t.retrieval.relevant != null ? (
              <div>
                <p>{t.retrieval.relevant == null ? "Not assessed" : t.retrieval.relevant ? "A relevant source was found" : "No source was relevant enough to use"}{t.retrieval.best_score != null ? ` · best score ${t.retrieval.best_score.toFixed(2)}` : ""}</p>
                {t.knowledge.length > 0 && <table className="mt-1 text-xs"><thead><tr className="text-left"><th className="pr-3 font-medium">Source</th><th className="pr-3 font-medium">Score</th><th className="pr-3 font-medium">Keyword</th><th className="font-medium">Semantic</th></tr></thead>
                  <tbody>{t.knowledge.map((k, i) => <tr key={i}><td className="pr-3">{k.title}</td><td className="pr-3 tabular-nums">{k.score?.toFixed(3)}</td><td className="pr-3 tabular-nums">{k.keyword?.toFixed(2)}</td><td className="tabular-nums">{k.semantic?.toFixed(2)}</td></tr>)}</tbody></table>}
              </div>
            ) : null}</Step>
            <Step n={10} title="Resolution plan">{t.plan?.action && <span>{humanize(t.plan.action)}{t.plan.reason ? ` — ${t.plan.reason}` : ""}{t.plan.tool_calls?.length ? ` · tools: ${t.plan.tool_calls.map((c) => c.tool).join(", ")}` : ""}</span>}</Step>
            <Step n={11} title="Policy validation">{t.policy.summary && <span>{t.policy.summary}</span>}</Step>
            <Step n={12} title="Tool calls" empty="No tools were called">{t.tool_calls.length > 0 && (
              <ul className="space-y-1">{t.tool_calls.map((c) => (
                <li key={c.id}>
                  <button type="button" className="inline-flex items-center gap-1 text-left" aria-expanded={open === c.id} onClick={() => setOpen(open === c.id ? null : c.id)}>
                    <span className="font-mono text-xs text-foreground">{c.tool}</span>
                    <span className="text-xs">({Object.entries(c.arguments).map(([k, v]) => `${k}=${String(v)}`).join(", ")})</span>
                    {c.state_changing && <Badge tone="warning" className="ml-1">changes data</Badge>}
                    <ChevronDown className="size-3" />
                  </button>
                  {open === c.id && <Json value={{ policy_decision: c.policy_decision, requested_by: c.requested_by, attempt: c.attempt }} />}
                </li>
              ))}</ul>
            )}</Step>
            <Step n={13} title="Tool outcomes" empty="No tools were called">{t.tool_calls.length > 0 && (
              <ul>{t.tool_calls.map((c) => (
                <li key={c.id} className="flex items-center gap-1.5">
                  {c.status === "succeeded" ? <CheckCircle2 className="size-3.5 text-success" /> : c.status === "failed" || c.status === "blocked" ? <XCircle className="size-3.5 text-danger" /> : <CircleDot className="size-3.5 text-warning" />}
                  <span className="font-mono text-xs">{c.tool}</span> {humanize(c.status)}{c.duration_ms != null ? ` · ${c.duration_ms}ms` : ""}{c.error ? ` · ${c.error}` : ""}
                </li>
              ))}</ul>
            )}</Step>
            <Step n={14} title="Approval decisions" empty="No approval was needed">{t.approvals.length > 0 && (
              <ul>{t.approvals.map((a) => <li key={a.id}>{a.action} · risk {a.risk} · <strong className="text-foreground">{humanize(a.status)}</strong>{a.decided_by ? ` by ${a.decided_by}` : ""}{a.decided_at ? ` (${dateTime(a.decided_at)})` : ""}{a.note ? ` — “${a.note}”` : ""}</li>)}</ul>
            )}</Step>
            <Step n={15} title="Final response" empty="No reply was sent">{t.response.text ? <span dir="auto" className="whitespace-pre-wrap text-foreground">{t.response.text}</span> : t.response.suggested ? <span><Badge className="mr-1">Suggested only</Badge>{t.response.suggested}</span> : null}</Step>
            <Step n={16} title="Response quality">{t.quality.outcome && (
              <div>
                <p>{humanize(t.quality.outcome)}{t.quality.score != null ? ` · score ${t.quality.score.toFixed(2)}` : ""}{t.quality.failed_checks.length ? ` · failed: ${t.quality.failed_checks.join(", ")}` : ""}</p>
                {Object.keys(t.quality.dimensions).length > 0 && <p className="mt-0.5 text-xs">{Object.values(t.quality.dimensions).map((d) => `${d.label} ${d.score.toFixed(1)}`).join(" · ")}</p>}
              </div>
            )}</Step>
            <Step n={17} title="Escalation or resolution reason">{(t.outcome.outcome || t.outcome.reason) && <span>{humanize(t.outcome.outcome)}{t.outcome.reason ? ` — ${t.outcome.reason}` : ""}</span>}</Step>
          </ol>
        </>
      )}

      {tab === "timeline" && (
        <>
          <p className="mb-3 text-xs text-muted-foreground">Every entry is a stored record (message, node trace, tool call, approval, quality score, audit entry) in time order.</p>
          <Timeline events={timeline} />
        </>
      )}

      {tab === "debug" && debug && (
        <div className="space-y-4">
          <div className="grid grid-cols-2 gap-2 text-sm md:grid-cols-4">
            <div className="rounded-lg border border-border p-2"><p className="text-[11px] text-muted-foreground">Tokens</p><p className="tabular-nums">{debug.tokens.input} in · {debug.tokens.output} out</p></div>
            <div className="rounded-lg border border-border p-2"><p className="text-[11px] text-muted-foreground">Estimated cost</p><p>{debug.cost_known && debug.estimated_cost_usd != null ? `$${debug.estimated_cost_usd.toFixed(5)}` : "Not estimated"}</p></div>
            <div className="rounded-lg border border-border p-2"><p className="text-[11px] text-muted-foreground">Retries</p><p className="tabular-nums">{debug.retries}</p></div>
            <div className="rounded-lg border border-border p-2"><p className="text-[11px] text-muted-foreground">Fallback</p><p className="truncate">{debug.fallback_reason ?? "None"}</p></div>
          </div>
          {debug.error && <div className="rounded-lg border border-red-200 bg-danger-soft p-2 font-mono text-xs text-danger">{debug.error}</div>}
          <div className="overflow-x-auto rounded-lg border border-border">
            <table className="w-full text-xs">
              <thead className="bg-surface-muted text-left text-muted-foreground"><tr><th className="px-2 py-1.5">#</th><th>Node</th><th>Status</th><th>Duration</th><th>Attempt</th><th>Model</th><th>Tokens</th><th /></tr></thead>
              <tbody className="divide-y divide-border">
                {debug.nodes.map((n) => (
                  <NodeRow key={n.sequence} n={n} />
                ))}
              </tbody>
            </table>
          </div>
          <p className="text-xs text-muted-foreground">Final state keys: {debug.state_keys.join(", ") || "—"}</p>
        </div>
      )}
    </div>
  );
}

function NodeRow({ n }: { n: NonNullable<ExecutionTrail["debug"]>["nodes"][number] }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <tr className={cn(n.status === "error" && "bg-danger-soft/40")}>
        <td className="px-2 py-1.5 tabular-nums">{n.sequence}</td>
        <td className="font-mono">{n.node}</td>
        <td>{n.status}</td>
        <td className="tabular-nums">{n.duration_ms}ms</td>
        <td className="tabular-nums">{n.attempt}</td>
        <td>{n.model_provider ? `${n.model_provider}/${n.model_name}` : "—"}</td>
        <td className="tabular-nums">{n.input_tokens + n.output_tokens || "—"}</td>
        <td><button type="button" className="text-accent hover:underline" onClick={() => setOpen((o) => !o)}>{open ? "Hide" : "I/O"}</button></td>
      </tr>
      {open && (
        <tr><td colSpan={8} className="px-2 pb-2">
          {n.error && <p className="font-mono text-danger">{n.error}</p>}
          <p className="mt-1 font-medium">Input summary</p><Json value={n.input_summary} />
          <p className="mt-1 font-medium">Output</p><Json value={n.output} />
        </td></tr>
      )}
    </>
  );
}
