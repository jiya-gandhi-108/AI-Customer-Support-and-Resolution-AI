"use client";

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ShieldCheck } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { Bar, BarChart, CartesianGrid, LabelList, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { PageHeader } from "@/components/layout/page-header";
import { QualityBadge } from "@/components/quality/quality-badge";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Checkbox, Field, Input, Select } from "@/components/ui/input";
import { Pagination } from "@/components/ui/pagination";
import { Skeleton, TableSkeleton } from "@/components/ui/skeleton";
import { useToast } from "@/components/ui/toast";
import { api, errorMessage } from "@/lib/api";
import { useSession } from "@/lib/auth";
import { dateTime, humanize, languageName, relativeTime } from "@/lib/format";
import { useRealtime } from "@/lib/realtime";
import type { AISettings, Calibration, Page, QualityOutcome, QualityScore, QualitySummary } from "@/lib/types";

const SERIES = "var(--accent)";
const pct = (v: number | null | undefined) => (v == null ? "—" : `${Math.round(v * 100)}`);
const OUTCOMES: QualityOutcome[] = ["pass", "review", "block"];
const DIMENSION_ORDER = ["relevance", "accuracy", "groundedness", "completeness", "clarity", "tone", "policy_compliance", "action_correctness", "language_consistency"];

function Tile({ label, value, hint }: { label: string; value: React.ReactNode; hint?: string }) {
  return (
    <Card><CardContent className="py-4">
      <p className="text-xs text-muted-foreground">{label}</p>
      <div className="mt-1 text-lg font-semibold tabular-nums">{value}</div>
      {hint && <p className="mt-0.5 text-[11px] text-muted-foreground">{hint}</p>}
    </CardContent></Card>
  );
}

function ChartTooltip({ active, payload, label, fmt }: { active?: boolean; payload?: { value: number; payload: Record<string, unknown> }[]; label?: string; fmt: (p: Record<string, unknown>) => string }) {
  if (!active || !payload?.length) return null;
  return (
    <div className="rounded-md border border-border bg-surface px-2.5 py-1.5 text-xs shadow-sm">
      <p className="font-medium">{label}</p>
      <p className="text-muted-foreground">{fmt(payload[0].payload)}</p>
    </div>
  );
}

export function QualityView() {
  const { can } = useSession();
  const qc = useQueryClient();
  const [days, setDays] = useState(30);
  const [f, setF] = useState({ outcome: "", labelled: "", page: 1 });
  const [openId, setOpenId] = useState<string | null>(null);
  const summary = useQuery({ queryKey: ["quality", "summary", days], queryFn: () => api<QualitySummary>("/quality/summary", { query: { days } }) });
  const calibration = useQuery({ queryKey: ["quality", "calibration"], queryFn: () => api<Calibration>("/quality/calibration") });
  const scores = useQuery({
    queryKey: ["quality", "scores", f],
    queryFn: () => api<Page<QualityScore>>("/quality/scores", { query: { outcome: f.outcome, labelled: f.labelled, page: f.page, page_size: 20 } }),
    placeholderData: keepPreviousData,
  });
  useRealtime((e) => { if (e.event === "ai.execution.completed" || e.event === "approval.decided") qc.invalidateQueries({ queryKey: ["quality"] }); });
  const s = summary.data;

  return (
    <>
      <PageHeader title="AI Quality" description="Every AI draft is scored on nine dimensions before it can be sent. Rule-based checks can block a reply on their own; scores are heuristics, calibrated against your team's labels."
        actions={
          <Select aria-label="Period" className="w-36" value={days} onChange={(e) => setDays(Number(e.target.value))}>
            {[7, 30, 90].map((d) => <option key={d} value={d}>Last {d} days</option>)}
          </Select>
        } />

      {summary.isError ? <ErrorState error={summary.error} onRetry={() => summary.refetch()} /> : (
        <div className="mb-6 grid grid-cols-2 gap-4 lg:grid-cols-5">
          {summary.isPending ? Array.from({ length: 5 }).map((_, i) => <Skeleton key={i} className="h-[88px]" />) : s && (
            <>
              <Tile label="Drafts evaluated" value={s.evaluated} hint={`${s.sent} sent to customers`} />
              <Tile label="Average score" value={pct(s.average_score)} hint="out of 100" />
              {OUTCOMES.map((o) => (
                <Tile key={o} label={humanize(o)} value={<span className="flex items-center gap-2">{s.outcomes[o]}<QualityBadge outcome={o} /></span>}
                  hint={s.evaluated ? `${Math.round((s.outcomes[o] / s.evaluated) * 100)}% of drafts` : undefined} />
              ))}
            </>
          )}
        </div>
      )}

      {s && s.evaluated === 0 ? (
        <Card className="mb-6"><EmptyState icon={ShieldCheck} title="No AI drafts evaluated yet" description="Scores appear here as soon as the AI drafts a reply in AI or Copilot mode." /></Card>
      ) : s && (
        <div className="mb-6 grid gap-6 xl:grid-cols-2">
          <Card>
            <CardHeader><CardTitle>Average score by day</CardTitle><CardDescription>Mean overall score of drafts evaluated each day.</CardDescription></CardHeader>
            <CardContent>
              <div className="h-56" role="img" aria-label={`Daily average quality score over the last ${days} days`}>
                <ResponsiveContainer width="100%" height="100%">
                  <LineChart data={s.daily.map((d) => ({ ...d, score: Math.round(d.average * 100) }))} margin={{ top: 8, right: 12, left: -16, bottom: 0 }}>
                    <CartesianGrid stroke="var(--border)" vertical={false} />
                    <XAxis dataKey="date" tick={{ fontSize: 11, fill: "var(--muted-foreground)" }} tickLine={false} axisLine={false} />
                    <YAxis domain={[0, 100]} tick={{ fontSize: 11, fill: "var(--muted-foreground)" }} tickLine={false} axisLine={false} />
                    <Tooltip cursor={{ stroke: "var(--border-strong)" }} content={<ChartTooltip fmt={(p) => `Score ${p.score} · ${p.count} draft(s)`} />} />
                    <Line type="monotone" dataKey="score" stroke={SERIES} strokeWidth={2} dot={{ r: 4, strokeWidth: 2, stroke: "var(--surface)", fill: SERIES }} activeDot={{ r: 5 }} isAnimationActive={false} />
                  </LineChart>
                </ResponsiveContainer>
              </div>
            </CardContent>
          </Card>
          <Card>
            <CardHeader><CardTitle>Average by dimension</CardTitle><CardDescription>0–100. Hover a bar for the exact value.</CardDescription></CardHeader>
            <CardContent>
              <div className="h-56" role="img" aria-label="Average score for each of the nine quality dimensions">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart layout="vertical" data={s.dimensions.map((d) => ({ label: d.label, score: d.average == null ? 0 : Math.round(d.average * 100) }))} margin={{ top: 0, right: 32, left: 8, bottom: 0 }} barCategoryGap={4}>
                    <XAxis type="number" domain={[0, 100]} hide />
                    <YAxis type="category" dataKey="label" width={130} tick={{ fontSize: 11, fill: "var(--foreground)" }} tickLine={false} axisLine={false} />
                    <Tooltip cursor={{ fill: "var(--surface-muted)" }} content={<ChartTooltip fmt={(p) => `Average ${p.score}`} />} />
                    <Bar dataKey="score" fill={SERIES} radius={[0, 4, 4, 0]} isAnimationActive={false}>
                      <LabelList dataKey="score" position="right" style={{ fontSize: 11, fill: "var(--muted-foreground)" }} />
                    </Bar>
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </CardContent>
          </Card>
        </div>
      )}

      {s && s.by_language.length > 0 && (
        <Card className="mb-6">
          <CardHeader><CardTitle>By reply language</CardTitle><CardDescription>Quality is tracked per language so weaker languages don&apos;t hide behind the average.</CardDescription></CardHeader>
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="border-b border-border bg-surface-muted/60 text-left text-xs font-medium text-muted-foreground">
                <tr><th className="px-4 py-2">Language</th><th className="px-4 py-2 text-right">Drafts</th><th className="px-4 py-2 text-right">Average score</th><th className="px-4 py-2 text-right">Pass rate</th><th className="px-4 py-2 text-right">Wrong-language drafts</th></tr>
              </thead>
              <tbody className="divide-y divide-border tabular-nums">
                {s.by_language.map((l) => (
                  <tr key={l.language}>
                    <td className="px-4 py-2">{l.language === "unknown" ? "Unknown" : languageName(l.language)}</td>
                    <td className="px-4 py-2 text-right">{l.evaluated}</td>
                    <td className="px-4 py-2 text-right">{pct(l.average)}</td>
                    <td className="px-4 py-2 text-right">{Math.round(l.pass_rate * 100)}%</td>
                    <td className="px-4 py-2 text-right">{l.language_mismatch}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}

      <div className="mb-6 grid gap-6 xl:grid-cols-3">
        <Card>
          <CardHeader><CardTitle>Most common issues</CardTitle></CardHeader>
          <CardContent>
            {!s ? <Skeleton className="h-28" /> : s.top_failed_checks.length === 0 ? <p className="text-sm text-muted-foreground">No failed checks in this period.</p> : (
              <ul className="space-y-1.5 text-sm">
                {s.top_failed_checks.map((c) => <li key={c.check} className="flex justify-between gap-2"><span>{humanize(c.check)}</span><span className="tabular-nums text-muted-foreground">{c.count}</span></li>)}
              </ul>
            )}
          </CardContent>
        </Card>
        <CalibrationCard data={calibration.data} pending={calibration.isPending} />
        <ThresholdsCard editable={can("quality:manage")} />
      </div>

      <Card>
        <div className="flex flex-wrap items-center gap-2 border-b border-border p-3">
          <p className="mr-auto text-sm font-medium">Evaluated drafts</p>
          <Select aria-label="Outcome" className="w-36" value={f.outcome} onChange={(e) => setF({ ...f, outcome: e.target.value, page: 1 })}>
            <option value="">All outcomes</option>
            {OUTCOMES.map((o) => <option key={o} value={o}>{humanize(o)}</option>)}
          </Select>
          <Select aria-label="Labelled" className="w-40" value={f.labelled} onChange={(e) => setF({ ...f, labelled: e.target.value, page: 1 })}>
            <option value="">Labelled or not</option>
            <option value="false">Needs a label</option>
            <option value="true">Labelled</option>
          </Select>
        </div>
        {scores.isPending ? <TableSkeleton /> : scores.isError ? <ErrorState error={scores.error} onRetry={() => scores.refetch()} /> :
          scores.data.items.length === 0 ? <EmptyState icon={ShieldCheck} title="Nothing here" description="No evaluated drafts match these filters." /> : (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead className="border-b border-border bg-surface-muted/60 text-left text-xs font-medium text-muted-foreground">
                  <tr><th className="px-4 py-2.5">Draft</th><th className="px-4 py-2.5">Outcome</th><th className="px-4 py-2.5">Sent</th><th className="px-4 py-2.5">Human label</th><th className="px-4 py-2.5">When</th></tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {scores.data.items.map((r) => (
                    <tr key={r.id} className="cursor-pointer hover:bg-surface-muted/50" onClick={() => setOpenId(r.id)}>
                      <td className="max-w-md px-4 py-2.5"><p className="truncate" dir="auto">{r.draft_text}</p><p className="text-xs text-muted-foreground">{r.customer_name ?? "—"}{r.failed_checks.length ? ` · ${r.failed_checks.map(humanize).join(", ")}` : ""}</p></td>
                      <td className="px-4 py-2.5"><QualityBadge outcome={r.outcome} score={r.overall_score} /></td>
                      <td className="px-4 py-2.5">{r.sent ? "Yes" : <span className="text-muted-foreground">Not sent</span>}</td>
                      <td className="px-4 py-2.5">{r.human_label ? <QualityBadge outcome={r.human_label} /> : <span className="text-muted-foreground">—</span>}</td>
                      <td className="px-4 py-2.5 text-muted-foreground">{relativeTime(r.created_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        {scores.data && scores.data.total > 0 && <Pagination page={f.page} pageSize={20} total={scores.data.total} onPage={(p) => setF({ ...f, page: p })} />}
      </Card>
      <ScoreDialog id={openId} onClose={() => setOpenId(null)} canLabel={can("quality:manage")} />
    </>
  );
}

function CalibrationCard({ data, pending }: { data?: Calibration; pending: boolean }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>Calibration</CardTitle>
        <CardDescription>How often the evaluator agrees with your team&apos;s labels.</CardDescription>
      </CardHeader>
      <CardContent className="text-sm">
        {pending || !data ? <Skeleton className="h-28" /> : data.labelled === 0 ? (
          <p className="text-muted-foreground">No labels yet. Open a draft below and record what the outcome should have been.</p>
        ) : (
          <div className="space-y-2">
            <p><span className="text-lg font-semibold tabular-nums">{pct(data.agreement)}%</span> agreement on {data.labelled} labelled draft(s)</p>
            {data.evaluator_pass_human_block > 0 && (
              <p className="rounded-md bg-danger-soft px-2 py-1 text-xs text-danger">⛔ {data.evaluator_pass_human_block} draft(s) passed that a person would have blocked</p>
            )}
            <table className="w-full text-xs tabular-nums" aria-label="Confusion matrix: rows are human labels, columns are evaluator outcomes">
              <thead><tr><th className="text-left font-normal text-muted-foreground">Human ↓ / AI →</th>{OUTCOMES.map((o) => <th key={o} className="font-medium">{humanize(o)}</th>)}</tr></thead>
              <tbody>{OUTCOMES.map((h) => <tr key={h}><td className="text-muted-foreground">{humanize(h)}</td>{OUTCOMES.map((e) => <td key={e} className={`text-center ${h === e ? "font-semibold" : ""}`}>{data.confusion[h][e]}</td>)}</tr>)}</tbody>
            </table>
            {data.enough_data && data.recommended ? (
              <p className="text-xs">Suggested pass threshold: <span className="font-medium">{Math.round(data.recommended.pass_min * 100)}</span> ({pct(data.recommended.accuracy)}% match on your labels)</p>
            ) : <p className="text-xs text-muted-foreground">Label at least 20 drafts for a threshold suggestion ({data.labelled}/20).</p>}
          </div>
        )}
      </CardContent>
    </Card>
  );
}

function ThresholdsCard({ editable }: { editable: boolean }) {
  const qc = useQueryClient();
  const toast = useToast();
  const settings = useQuery({ queryKey: ["ai", "settings"], queryFn: () => api<AISettings>("/ai/settings") });
  const save = useMutation({
    mutationFn: (body: Record<string, unknown>) => api<AISettings>("/ai/settings", { method: "PUT", body }),
    onSuccess: (d) => { qc.setQueryData(["ai", "settings"], d); toast.success("Quality settings saved"); },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const q = settings.data?.quality;
  return (
    <Card>
      <CardHeader><CardTitle>Outcome thresholds</CardTitle><CardDescription>Critical rule failures always block, whatever the score.</CardDescription></CardHeader>
      <CardContent>
        {!q ? <Skeleton className="h-36" /> : (
          <form key={JSON.stringify(q)} className="space-y-3 text-sm" onSubmit={(e) => {
            e.preventDefault();
            const fd = new FormData(e.currentTarget);
            save.mutate({
              quality_pass_min: Number(fd.get("pass")) / 100, quality_review_min: Number(fd.get("review")) / 100,
              quality_review_action: fd.get("action"), quality_llm_judge: fd.get("judge") === "on",
            });
          }}>
            <div className="grid grid-cols-2 gap-3">
              <Field label="Pass at or above" htmlFor="q-pass"><Input id="q-pass" name="pass" type="number" min={0} max={100} defaultValue={Math.round(q.pass_min * 100)} disabled={!editable} /></Field>
              <Field label="Review at or above" htmlFor="q-review" hint="Below this: block"><Input id="q-review" name="review" type="number" min={0} max={100} defaultValue={Math.round(q.review_min * 100)} disabled={!editable} /></Field>
            </div>
            <Field label="When a draft needs review" htmlFor="q-action">
              <Select id="q-action" name="action" defaultValue={q.review_action} disabled={!editable}>
                <option value="hold">Hold it for a person to send</option>
                <option value="send">Send it and flag it for review</option>
              </Select>
            </Field>
            <label className="flex items-start gap-2">
              <Checkbox name="judge" defaultChecked={q.llm_judge} disabled={!editable} />
              <span>Use the LLM as a second opinion on relevance, completeness, clarity and tone<span className="block text-xs text-muted-foreground">{settings.data?.provider.configured ? "It can only lower scores." : "Needs a Gemini key; rule-based checks only for now."}</span></span>
            </label>
            {editable ? <Button type="submit" size="sm" disabled={save.isPending}>Save</Button> : <p className="text-xs text-muted-foreground">Managers can change these.</p>}
          </form>
        )}
      </CardContent>
    </Card>
  );
}

function ScoreDialog({ id, onClose, canLabel }: { id: string | null; onClose: () => void; canLabel: boolean }) {
  const qc = useQueryClient();
  const toast = useToast();
  const q = useQuery({ queryKey: ["quality", "score", id], queryFn: () => api<QualityScore>(`/quality/scores/${id}`), enabled: !!id });
  const label = useMutation({
    mutationFn: (l: QualityOutcome) => api<QualityScore>(`/quality/scores/${id}/label`, { method: "POST", body: { label: l } }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["quality"] }); toast.success("Label saved"); },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const r = q.data;
  return (
    <Dialog open={!!id} onOpenChange={(o) => !o && onClose()}>
      <DialogContent title="Quality evaluation" description={r ? `${dateTime(r.created_at)} · ${r.evaluator_model ?? "evaluator"}` : undefined} className="max-w-2xl">
        {q.isPending ? <Skeleton className="h-64" /> : q.isError ? <ErrorState error={q.error} /> : r && (
          <div className="space-y-4 text-sm">
            <div className="flex flex-wrap items-center gap-2">
              <QualityBadge outcome={r.outcome} score={r.overall_score} />
              <Badge>{r.sent ? "Sent" : "Not sent"}</Badge>
              <span className="text-xs text-muted-foreground">Pass ≥ {pct(r.thresholds.pass_min)} · Review ≥ {pct(r.thresholds.review_min)}</span>
              {r.conversation_id && <Link href={`/inbox?c=${r.conversation_id}`} className="ml-auto text-xs text-accent hover:underline">Open conversation</Link>}
            </div>
            <blockquote className="whitespace-pre-wrap rounded-md border-l-4 border-border bg-surface-muted px-3 py-2" dir="auto">{r.draft_text}</blockquote>
            <div>
              <p className="mb-1.5 font-medium">Dimensions</p>
              <ul className="space-y-2">
                {Object.entries(r.dimensions).sort(([a], [b]) => DIMENSION_ORDER.indexOf(a) - DIMENSION_ORDER.indexOf(b)).map(([k, d]) => (
                  <li key={k}>
                    <div className="flex items-center justify-between gap-2 text-xs">
                      <span className="font-medium">{d.passed ? "✓" : "✗"} {d.label}</span>
                      <span className="tabular-nums">{pct(d.score)}</span>
                    </div>
                    <div className="mt-0.5 h-1.5 rounded-full bg-surface-muted" aria-hidden>
                      <div className="h-1.5 rounded-full" style={{ width: `${d.score * 100}%`, background: SERIES }} />
                    </div>
                    <p className="mt-0.5 text-xs text-muted-foreground">{d.evidence}</p>
                  </li>
                ))}
              </ul>
            </div>
            {r.failed_checks.length > 0 && (
              <div><p className="mb-1 font-medium">Failed checks</p>
                <ul className="space-y-0.5 text-xs">{r.deterministic_checks.filter((c) => !c.passed).map((c) => <li key={c.name}>{c.critical ? "⛔ critical" : "⚠️"} · {humanize(c.name)}: {c.evidence}</li>)}</ul>
              </div>
            )}
            {r.suggestions.length > 0 && (
              <div><p className="mb-1 font-medium">Suggested improvements</p><ul className="list-disc space-y-0.5 pl-5 text-xs">{r.suggestions.map((x) => <li key={x}>{x}</li>)}</ul></div>
            )}
            <div className="rounded-md border border-border p-3">
              <p className="font-medium">What should the outcome have been?</p>
              <p className="text-xs text-muted-foreground">Your labels calibrate the evaluator. They don&apos;t change what was sent.</p>
              <div className="mt-2 flex gap-2">
                {OUTCOMES.map((o) => (
                  <Button key={o} size="sm" variant={r.human_label === o ? "primary" : "secondary"} disabled={!canLabel || label.isPending} onClick={() => label.mutate(o)}>{humanize(o)}</Button>
                ))}
              </div>
              {!canLabel && <p className="mt-1 text-xs text-muted-foreground">Managers can label drafts.</p>}
            </div>
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}
