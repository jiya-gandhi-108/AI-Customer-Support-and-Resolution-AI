"use client";

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2, FileQuestion, Lightbulb, RefreshCw, SearchX, Sparkles } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Checkbox, Field, Input, Select, Textarea } from "@/components/ui/input";
import { Pagination } from "@/components/ui/pagination";
import { Skeleton } from "@/components/ui/skeleton";
import { useToast } from "@/components/ui/toast";
import { api, errorMessage } from "@/lib/api";
import { useSession } from "@/lib/auth";
import { dateTime, humanize, languageName, relativeTime } from "@/lib/format";
import { useRealtime } from "@/lib/realtime";
import type { Gap, GapDetail, GapSignal, GapSummary, Page } from "@/lib/types";

export const SIGNAL_LABEL: Record<GapSignal, string> = {
  no_retrieval: "No answer found",
  low_confidence: "Weak match",
  repeated_clarification: "Repeated clarification",
  escalated_topic: "Often escalated",
  unresolved: "Answer didn't help",
  contradictory_docs: "Documents disagree",
};
const SIGNAL_TONE: Record<GapSignal, "danger" | "warning" | "neutral" | "accent"> = {
  no_retrieval: "danger", contradictory_docs: "danger", unresolved: "warning", low_confidence: "warning",
  repeated_clarification: "neutral", escalated_topic: "neutral",
};

function SignalBadge({ s }: { s: GapSignal }) {
  return <Badge tone={SIGNAL_TONE[s]}>{SIGNAL_LABEL[s]}</Badge>;
}

function Tile({ label, value, hint }: { label: string; value: React.ReactNode; hint?: string }) {
  return (
    <Card><CardContent className="py-4">
      <p className="text-xs text-muted-foreground">{label}</p>
      <div className="mt-1 text-lg font-semibold tabular-nums">{value}</div>
      {hint && <p className="mt-0.5 text-[11px] text-muted-foreground">{hint}</p>}
    </CardContent></Card>
  );
}

export function GapsView() {
  const qc = useQueryClient();
  const [days, setDays] = useState(30);
  const [f, setF] = useState({ signal: "", status: "", page: 1 });
  const [openId, setOpenId] = useState<string | null>(null);
  const summary = useQuery({ queryKey: ["gaps", "summary", days], queryFn: () => api<GapSummary>("/knowledge/gaps/summary", { query: { days } }) });
  const list = useQuery({
    queryKey: ["gaps", "list", f],
    queryFn: () => api<Page<Gap>>("/knowledge/gaps", { query: { signal: f.signal, status: f.status, page: f.page, page_size: 10 } }),
    placeholderData: keepPreviousData,
  });
  useRealtime((e) => { if (e.event === "ai.execution.completed" || e.event === "knowledge.updated") qc.invalidateQueries({ queryKey: ["gaps"] }); });
  const s = summary.data;
  const unanswered = s ? s.signals.no_retrieval + s.signals.low_confidence : 0;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="max-w-3xl text-sm text-muted-foreground">
          Questions the AI couldn&apos;t answer reliably, grouped by topic. Drafts are never published on their own: a person fills in the real policy, approves and publishes.
        </p>
        <Select aria-label="Period" className="w-36" value={days} onChange={(e) => setDays(Number(e.target.value))}>
          {[7, 30, 90].map((d) => <option key={d} value={d}>Last {d} days</option>)}
        </Select>
      </div>

      {summary.isError ? <ErrorState error={summary.error} onRetry={() => summary.refetch()} /> : (
        <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
          {!s ? Array.from({ length: 4 }).map((_, i) => <Skeleton key={i} className="h-[88px]" />) : (
            <>
              <Tile label="Open gaps" value={s.open_gaps} />
              <Tile label="Affected conversations" value={s.affected_conversations} hint={`last ${days} days`} />
              <Tile label="Unanswered questions" value={unanswered} hint="no or weak knowledge match" />
              <Tile label="Knowledge coverage" value={s.coverage.rate == null ? "—" : `${Math.round(s.coverage.rate * 100)}%`}
                hint={s.coverage.total ? `${s.coverage.answered} of ${s.coverage.total} knowledge questions had a source` : "no knowledge questions yet"} />
            </>
          )}
        </div>
      )}

      {s && s.coverage.daily.length > 0 && (
        <Card>
          <CardHeader><CardTitle>Knowledge coverage by day</CardTitle><CardDescription>Share of knowledge questions the AI found a relevant source for. Rising means gaps are being closed.</CardDescription></CardHeader>
          <CardContent>
            <div className="h-48" role="img" aria-label="Daily knowledge coverage percentage">
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={s.coverage.daily.map((d) => ({ ...d, pct: Math.round(d.rate * 100) }))} margin={{ top: 8, right: 12, left: -16, bottom: 0 }}>
                  <CartesianGrid stroke="var(--border)" vertical={false} />
                  <XAxis dataKey="date" tick={{ fontSize: 11, fill: "var(--muted-foreground)" }} tickLine={false} axisLine={false} />
                  <YAxis domain={[0, 100]} tick={{ fontSize: 11, fill: "var(--muted-foreground)" }} tickLine={false} axisLine={false} unit="%" />
                  <Tooltip cursor={{ stroke: "var(--border-strong)" }} content={({ active, payload, label }) => active && payload?.length ? (
                    <div className="rounded-md border border-border bg-surface px-2.5 py-1.5 text-xs shadow-sm">
                      <p className="font-medium">{label}</p>
                      <p className="text-muted-foreground">{(payload[0].payload as { pct: number }).pct}% · {(payload[0].payload as { answered: number }).answered}/{(payload[0].payload as { total: number }).total} answered</p>
                    </div>) : null} />
                  <Line type="linear" dataKey="pct" stroke="var(--accent)" strokeWidth={2} dot={{ r: 4, strokeWidth: 2, stroke: "var(--surface)", fill: "var(--accent)" }} isAnimationActive={false} />
                </LineChart>
              </ResponsiveContainer>
            </div>
          </CardContent>
        </Card>
      )}

      <div className="grid gap-6 xl:grid-cols-[1fr_360px]">
        <Card>
          <div className="flex flex-wrap items-center gap-2 border-b border-border p-3">
            <p className="mr-auto text-sm font-medium">Gaps</p>
            <Select aria-label="Signal" className="w-48" value={f.signal} onChange={(e) => setF({ ...f, signal: e.target.value, page: 1 })}>
              <option value="">All signals</option>
              {(Object.keys(SIGNAL_LABEL) as GapSignal[]).map((k) => <option key={k} value={k}>{SIGNAL_LABEL[k]}</option>)}
            </Select>
            <Select aria-label="Status" className="w-36" value={f.status} onChange={(e) => setF({ ...f, status: e.target.value, page: 1 })}>
              <option value="">Active</option>
              {["resolved", "dismissed"].map((x) => <option key={x} value={x}>{humanize(x)}</option>)}
            </Select>
          </div>
          {list.isPending ? <div className="space-y-3 p-4"><Skeleton className="h-20" /><Skeleton className="h-20" /></div> :
            list.isError ? <ErrorState error={list.error} onRetry={() => list.refetch()} /> :
              list.data.items.length === 0 ? <EmptyState icon={CheckCircle2} title={f.status ? `No ${f.status} gaps` : "No open knowledge gaps"} description="Gaps appear when the AI can't find a reliable answer." /> : (
                <ul className="divide-y divide-border">
                  {list.data.items.map((g) => (
                    <li key={g.id}>
                      <button type="button" onClick={() => setOpenId(g.id)} className="w-full px-4 py-3 text-left hover:bg-surface-muted/50">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-medium">{g.topic}</span>
                          <SignalBadge s={g.primary_signal} />
                          {g.status !== "open" && <Badge tone={g.status === "resolved" ? "success" : "neutral"}>{humanize(g.status)}</Badge>}
                          <span className="ml-auto text-xs tabular-nums text-muted-foreground">{g.affected_conversations} conversation{g.affected_conversations === 1 ? "" : "s"} · {relativeTime(g.last_seen_at)}</span>
                        </div>
                        <p className="mt-1 text-sm text-muted-foreground">{g.recommendation}</p>
                        {g.sample_questions[0] && <p className="mt-1 truncate text-xs italic text-muted-foreground" dir="auto">“{g.sample_questions[0]}”</p>}
                      </button>
                    </li>
                  ))}
                </ul>
              )}
          {list.data && list.data.total > 10 && <Pagination page={f.page} pageSize={10} total={list.data.total} onPage={(p) => setF({ ...f, page: p })} />}
        </Card>

        <div className="space-y-6">
          <SideList icon={SearchX} title="Frequently unanswered" empty="Nothing unanswered in this period."
            items={(s?.unanswered_questions ?? []).map((q) => ({ key: q.question, text: q.question, meta: `${q.count}×` }))} />
          <SideList icon={Lightbulb} title="Recommended FAQ additions" empty="No suggestions yet."
            items={(s?.recommended_faqs ?? []).map((r) => ({ key: r.gap_id, text: r.question, meta: `${r.conversations}`, onClick: () => setOpenId(r.gap_id) }))} />
          <SideList icon={FileQuestion} title="Suggested new articles" empty="No suggestions yet."
            items={(s?.suggested_articles ?? []).map((r) => ({ key: r.gap_id, text: r.topic, meta: `${r.conversations}`, onClick: () => setOpenId(r.gap_id) }))} />
          {!!s?.missing_categories.length && (
            <SideList icon={AlertTriangle} title="Missing document categories" empty=""
              items={s.missing_categories.map((m) => ({ key: m.category, text: humanize(m.category), meta: `${m.conversations} conv.` }))} />
          )}
        </div>
      </div>
      <GapDialog id={openId} onClose={() => setOpenId(null)} />
    </div>
  );
}

function SideList({ icon: Icon, title, items, empty }: { icon: React.ElementType; title: string; empty: string; items: { key: string; text: string; meta?: string; onClick?: () => void }[] }) {
  return (
    <Card>
      <CardHeader><CardTitle className="flex items-center gap-2 text-sm"><Icon className="size-4" />{title}</CardTitle></CardHeader>
      <CardContent>
        {items.length === 0 ? <p className="text-sm text-muted-foreground">{empty}</p> : (
          <ul className="space-y-1.5 text-sm">
            {items.map((it) => (
              <li key={it.key} className="flex items-start justify-between gap-2">
                {it.onClick ? <button type="button" className="text-left hover:text-accent" onClick={it.onClick} dir="auto">{it.text}</button> : <span dir="auto">{it.text}</span>}
                {it.meta && <span className="shrink-0 tabular-nums text-xs text-muted-foreground">{it.meta}</span>}
              </li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}

function GapDialog({ id, onClose }: { id: string | null; onClose: () => void }) {
  const q = useQuery({ queryKey: ["gaps", "detail", id], queryFn: () => api<GapDetail>(`/knowledge/gaps/${id}`), enabled: !!id });
  return (
    <Dialog open={!!id} onOpenChange={(o) => !o && onClose()}>
      <DialogContent title={q.data?.topic ?? "Knowledge gap"} description={q.data ? `First seen ${dateTime(q.data.first_seen_at)} · last ${relativeTime(q.data.last_seen_at)}` : undefined} className="max-w-3xl">
        {q.isPending ? <Skeleton className="h-72" /> : q.isError ? <ErrorState error={q.error} /> : <GapBody key={`${q.data.id}-${q.data.status}`} g={q.data} />}
      </DialogContent>
    </Dialog>
  );
}

function GapBody({ g }: { g: GapDetail }) {
  const qc = useQueryClient();
  const toast = useToast();
  const { can } = useSession();
  const [title, setTitle] = useState(g.draft_title ?? g.topic);
  const [content, setContent] = useState(g.draft_content ?? "");
  const [category, setCategory] = useState(g.suggested_category ?? "");
  const [confirm, setConfirm] = useState(false);
  const refresh = (d?: GapDetail) => {
    if (d) { qc.setQueryData(["gaps", "detail", g.id], d); setTitle(d.draft_title ?? d.topic); setContent(d.draft_content ?? ""); }
    qc.invalidateQueries({ queryKey: ["gaps", "list"] });
    qc.invalidateQueries({ queryKey: ["gaps", "summary"] });
  };
  const generate = useMutation({
    mutationFn: (use_ai: boolean) => api<GapDetail>(`/knowledge/gaps/${g.id}/draft`, { method: "POST", body: { use_ai } }),
    onSuccess: (d) => { refresh(d); toast.success(d.draft_origin === "llm" ? "AI draft ready. Fill in every placeholder before publishing." : "Draft started from the customers' questions"); },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const save = useMutation({
    mutationFn: () => api<GapDetail>(`/knowledge/gaps/${g.id}/draft`, { method: "PUT", body: { title, content, category } }),
    onSuccess: (d) => { refresh(d); toast.success("Draft saved"); },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const publish = useMutation({
    mutationFn: async () => {
      await api(`/knowledge/gaps/${g.id}/draft`, { method: "PUT", body: { title, content, category } });
      return api<GapDetail>(`/knowledge/gaps/${g.id}/publish`, { method: "POST", body: { confirm_accurate: confirm } });
    },
    onSuccess: (d) => { refresh(d); qc.invalidateQueries({ queryKey: ["knowledge"] }); toast.success("Published to the knowledge base"); },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const status = useMutation({
    mutationFn: (s: "open" | "dismissed") => api<Gap>(`/knowledge/gaps/${g.id}`, { method: "PATCH", body: { status: s } }),
    onSuccess: (_d, s) => { refresh(); qc.invalidateQueries({ queryKey: ["gaps", "detail", g.id] }); toast.success(s === "dismissed" ? "Dismissed" : "Reopened"); },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const recheck = useMutation({
    mutationFn: () => api<{ covered: number; total: number; results: { question: string; covered: boolean; best: { title: string; score: number } | null }[] }>(`/knowledge/gaps/${g.id}/recheck`, { method: "POST" }),
    onError: (e) => toast.error(errorMessage(e)),
  });
  const placeholders = (content.match(/\[(write the answer|confirm)[^\]]*\]/gi) ?? []).length;
  const editable = can("knowledge:write") && g.status !== "resolved";

  return (
    <div className="space-y-5 text-sm">
      <div className="flex flex-wrap items-center gap-1.5">
        {g.signals.map((s) => <SignalBadge key={s} s={s} />)}
        <Badge>{humanize(g.status)}</Badge>
        <span className="text-xs text-muted-foreground">{g.affected_conversations} conversation(s){g.suggested_category ? ` · ${humanize(g.suggested_category)}` : ""}</span>
      </div>
      {g.recommendation && <p className="rounded-md bg-accent-soft px-3 py-2 text-accent"><Lightbulb className="mr-1 inline size-3.5" />{g.recommendation}</p>}

      {g.evidence.conflicts?.map((c) => (
        <div key={c.unit} className="rounded-md border border-red-200 bg-danger-soft px-3 py-2 text-xs">
          <p className="font-medium text-danger">Documents disagree ({c.unit})</p>
          <ul className="mt-1">{Object.entries(c.values).map(([v, docs]) => <li key={v}><span className="font-semibold">{v} {c.unit}</span> in {docs.join(", ")}</li>)}</ul>
        </div>
      ))}

      <div>
        <p className="mb-1 font-medium">What customers asked</p>
        <ul className="space-y-1">
          {g.recent_events.slice(0, 8).map((e, i) => (
            <li key={i} className="flex flex-wrap items-baseline gap-2 text-xs">
              <span className="italic" dir="auto">“{e.question}”</span>
              <span className="text-muted-foreground">{SIGNAL_LABEL[e.signal]}{e.language ? ` · ${languageName(e.language)}` : ""} · {relativeTime(e.created_at)}</span>
              {e.conversation_id && <Link href={`/inbox?c=${e.conversation_id}`} className="text-accent hover:underline">open</Link>}
            </li>
          ))}
        </ul>
        {Object.keys(g.events_by_language).length > 1 && (
          <p className="mt-1 text-xs text-muted-foreground">Languages: {Object.entries(g.events_by_language).map(([l, n]) => `${languageName(l)} ${n}`).join(" · ")}</p>
        )}
      </div>

      {g.impact && (
        <div className="rounded-md border border-border p-3">
          <p className="font-medium">Impact since publishing</p>
          <p className="mt-1 text-xs">Questions on this topic: <span className="font-semibold">{g.impact.before}</span> in the {g.impact.window_days} days before · <span className="font-semibold">{g.impact.after}</span> in the {g.impact.days_since_publish} day(s) since</p>
          {!g.impact.enough_time && <p className="mt-0.5 text-xs text-muted-foreground">Too early to judge; check again after {g.impact.window_days} days.</p>}
          {g.published_document_id && <p className="mt-1 text-xs">Published article: <Link className="text-accent hover:underline" href="/knowledge">view in Knowledge Base</Link></p>}
        </div>
      )}

      <div className="flex flex-wrap gap-2">
        <Button size="sm" variant="secondary" onClick={() => recheck.mutate()} disabled={recheck.isPending}><RefreshCw />Recheck coverage</Button>
        {can("knowledge:write") && g.status !== "resolved" && (
          g.status === "dismissed"
            ? <Button size="sm" variant="ghost" onClick={() => status.mutate("open")}>Reopen</Button>
            : <Button size="sm" variant="ghost" onClick={() => status.mutate("dismissed")}>Dismiss</Button>
        )}
      </div>
      {recheck.data && (
        <div className="rounded-md bg-surface-muted p-2 text-xs">
          <p className="font-medium">{recheck.data.covered} of {recheck.data.total} sample questions now find a relevant source</p>
          <ul className="mt-1 space-y-0.5">{recheck.data.results.map((r) => <li key={r.question}>{r.covered ? "✓" : "✗"} <span dir="auto">{r.question}</span>{r.best && <span className="text-muted-foreground"> → {r.best.title} ({Math.round(r.best.score * 100)})</span>}</li>)}</ul>
        </div>
      )}

      {g.status !== "resolved" && g.status !== "dismissed" && (
        <div className="rounded-md border border-border p-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="font-medium">Draft article</p>
            {editable && (
              <div className="flex gap-2">
                <Button size="sm" variant="secondary" disabled={generate.isPending} onClick={() => generate.mutate(true)}><Sparkles />{g.draft_content ? "Regenerate" : "Generate draft"}</Button>
              </div>
            )}
          </div>
          {!g.draft_content && !content ? (
            <p className="mt-2 text-xs text-muted-foreground">Start a draft from the customers&apos; real questions. With a Gemini key the AI drafts the wording; facts are always left as [CONFIRM: …] placeholders for you to fill.</p>
          ) : (
            <div className="mt-3 space-y-3">
              {g.draft_origin && <p className="text-xs text-muted-foreground">Started by: {g.draft_origin === "llm" ? "AI (unverified until you review it)" : g.draft_origin === "template" ? "template from customer questions" : "a teammate"}</p>}
              <div className="grid gap-3 sm:grid-cols-[1fr_180px]">
                <Field label="Title" htmlFor="gap-title"><Input id="gap-title" value={title} onChange={(e) => setTitle(e.target.value)} disabled={!editable} /></Field>
                <Field label="Category" htmlFor="gap-cat"><Input id="gap-cat" value={category} onChange={(e) => setCategory(e.target.value)} disabled={!editable} /></Field>
              </div>
              <Field label="Content" htmlFor="gap-content" hint="Q:/A: pairs become an FAQ; anything else becomes an article.">
                <Textarea id="gap-content" className="min-h-48 font-mono text-xs" value={content} onChange={(e) => setContent(e.target.value)} disabled={!editable} />
              </Field>
              {placeholders > 0 && <p className="rounded-md bg-warning-soft px-2 py-1 text-xs text-amber-800">{placeholders} placeholder(s) left. Replace each with your real policy; drafts with placeholders can&apos;t be published.</p>}
              {editable && (
                <div className="flex flex-wrap items-center gap-3">
                  <Button size="sm" variant="secondary" onClick={() => save.mutate()} disabled={save.isPending || content.trim().length < 10}>Save draft</Button>
                  {can("knowledge:publish") && (
                    <>
                      <label className="flex items-center gap-1.5 text-xs">
                        <Checkbox checked={confirm} onChange={(e) => setConfirm(e.target.checked)} />
                        I confirm this is accurate company policy
                      </label>
                      <Button size="sm" disabled={!confirm || placeholders > 0 || publish.isPending || content.trim().length < 10} onClick={() => publish.mutate()}>Approve and publish</Button>
                    </>
                  )}
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
