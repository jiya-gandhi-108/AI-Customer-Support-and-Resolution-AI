"use client";

import { useQuery } from "@tanstack/react-query";
import { CheckCircle2, CircleSlash, XCircle } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { ErrorState } from "@/components/ui/error-state";
import { Skeleton } from "@/components/ui/skeleton";
import { api } from "@/lib/api";
import { dateTime, humanize } from "@/lib/format";
import type { ExecutionDetail } from "@/lib/types";

const ICON = { ok: CheckCircle2, skipped: CircleSlash, error: XCircle } as const;
const TONE = { ok: "text-success", skipped: "text-muted-foreground", error: "text-danger" } as const;

export function ExecutionDrawer({ executionId, onClose }: { executionId: string | null; onClose: () => void }) {
  const q = useQuery({
    queryKey: ["executions", executionId],
    queryFn: () => api<ExecutionDetail>(`/ai/executions/${executionId}`),
    enabled: !!executionId,
  });
  const ex = q.data;
  return (
    <Dialog open={!!executionId} onOpenChange={(o) => !o && onClose()}>
      <DialogContent title="AI execution" description="Each step the system took for this message, with real timings. Decisions are summarized; no hidden reasoning is stored." className="max-w-2xl">
        {q.isPending ? <Skeleton className="h-64" /> : q.isError ? <ErrorState error={q.error} /> : ex && (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center gap-2 text-sm">
              <Badge tone={ex.status === "failed" ? "danger" : ex.status === "escalated" ? "warning" : "success"}>{humanize(ex.status)}</Badge>
              {ex.outcome && <Badge tone="accent">{humanize(ex.outcome)}</Badge>}
              <span className="text-muted-foreground">{dateTime(ex.started_at)} · {ex.duration_ms ?? "—"} ms · {ex.provider ?? "—"}</span>
              {ex.debug && <span className="text-muted-foreground">· {ex.total_input_tokens + ex.total_output_tokens} tokens · {ex.estimated_cost_usd ? `$${Number(ex.estimated_cost_usd).toFixed(5)}` : "cost not configured"}</span>}
            </div>
            {ex.outcome_reason && <p className="rounded-md bg-surface-muted px-3 py-2 text-sm">{ex.outcome_reason}</p>}
            {typeof ex.summary.fallback_reason === "string" && ex.summary.fallback_reason && (
              <p className="rounded-md bg-warning-soft px-3 py-2 text-xs text-amber-800">Model unavailable, deterministic fallback used: {ex.summary.fallback_reason}</p>
            )}
            <ol className="relative space-y-3 border-l border-border pl-5">
              {ex.traces.map((t) => {
                const Icon = ICON[t.status as keyof typeof ICON] ?? CheckCircle2;
                return (
                  <li key={t.sequence} className="text-sm">
                    <Icon className={`absolute -left-[9px] mt-0.5 size-4 bg-surface ${TONE[t.status as keyof typeof TONE] ?? ""}`} />
                    <div className="flex items-baseline justify-between gap-3">
                      <span className="font-mono text-xs font-medium">{t.node}</span>
                      <span className="shrink-0 text-xs tabular-nums text-muted-foreground">{t.duration_ms} ms</span>
                    </div>
                    <p className={t.status === "skipped" ? "text-muted-foreground" : ""}>{t.decision_summary}</p>
                    {t.error && <p className="text-xs text-danger">{t.error}</p>}
                    {ex.debug && (t.model_name || (t.input_tokens ?? 0) > 0) && (
                      <p className="text-xs text-muted-foreground">{t.model_provider} · {t.model_name} · {t.input_tokens}+{t.output_tokens} tokens</p>
                    )}
                    {ex.debug && t.output && Object.keys(t.output).length > 0 && (
                      <details className="mt-1">
                        <summary className="cursor-pointer text-xs text-accent">Output</summary>
                        <pre className="mt-1 max-h-48 overflow-auto rounded bg-surface-muted p-2 text-[11px] leading-snug">{JSON.stringify(t.output, null, 2)}</pre>
                      </details>
                    )}
                  </li>
                );
              })}
            </ol>
            {!ex.debug && <p className="text-xs text-muted-foreground">Model metadata, token usage and raw step outputs are visible to administrators.</p>}
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}
