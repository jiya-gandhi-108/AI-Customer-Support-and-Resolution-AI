"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BookOpen, ClipboardList, FileText, HelpCircle, RefreshCw, Sparkles, Wrench } from "lucide-react";
import { useState } from "react";
import { QualityBadge } from "@/components/quality/quality-badge";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ErrorState } from "@/components/ui/error-state";
import { Textarea } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { useToast } from "@/components/ui/toast";
import { api, errorMessage } from "@/lib/api";
import { useSession } from "@/lib/auth";
import { insertIntoComposer } from "@/lib/composer-bridge";
import { humanize, languageName, relativeTime } from "@/lib/format";
import { useRealtime } from "@/lib/realtime";
import type { CopilotView } from "@/lib/types";

function Section({ icon: Icon, title, children }: { icon: React.ElementType; title: string; children: React.ReactNode }) {
  return (
    <section className="border-b border-border px-4 py-3 last:border-0">
      <h3 className="mb-2 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-muted-foreground"><Icon className="size-3.5" />{title}</h3>
      {children}
    </section>
  );
}

/** Editable suggestions for a human agent. Nothing here sends or executes without the agent clicking. */
export function CopilotPanel({ conversationId }: { conversationId: string }) {
  const qc = useQueryClient();
  const toast = useToast();
  const { can } = useSession();
  const key = ["copilot", conversationId];
  const q = useQuery({ queryKey: key, queryFn: () => api<CopilotView>(`/conversations/${conversationId}/copilot`) });
  useRealtime((e) => {
    const cid = (e.data.conversation_id ?? e.data.id) as string | undefined;
    if (cid === conversationId && ["ai.execution.completed", "approval.requested", "approval.decided", "message.created"].includes(e.event)) {
      qc.invalidateQueries({ queryKey: key });
    }
  });
  const refresh = useMutation({
    mutationFn: () => api(`/conversations/${conversationId}/ai/run`, { method: "POST" }),
    onSuccess: () => toast.success("Analysing the latest customer message…"),
    onError: (e) => toast.error(errorMessage(e)),
  });
  const runTool = useMutation({
    mutationFn: (a: { tool: string; args: Record<string, unknown> }) =>
      api<{ status: string; error: string | null }>(`/tools/${a.tool}/execute`, {
        method: "POST", body: { arguments: a.args, conversation_id: conversationId }, headers: { "Idempotency-Key": crypto.randomUUID() },
      }),
    onSuccess: (r) => {
      qc.invalidateQueries({ queryKey: key });
      qc.invalidateQueries({ queryKey: ["approvals"] });
      if (r.status === "awaiting_approval") toast.success("Sent for approval");
      else if (r.status === "succeeded") toast.success("Done");
      else toast.error(r.error ?? `Not done (${r.status})`);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const saveNote = useMutation({
    mutationFn: (body: string) => api(`/conversations/${conversationId}/notes`, { method: "POST", body: { body } }),
    onSuccess: () => { toast.success("Note added"); qc.invalidateQueries({ queryKey: ["conversations", "detail", conversationId] }); },
    onError: (e) => toast.error(errorMessage(e)),
  });

  if (q.isPending) return <div className="space-y-3 p-4"><Skeleton className="h-20" /><Skeleton className="h-32" /><Skeleton className="h-24" /></div>;
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  const v = q.data;
  const canReply = can("conversations:reply");

  return (
    <div className="text-sm">
      <div className="flex items-center justify-between gap-2 border-b border-border px-4 py-2.5">
        <p className="text-xs text-muted-foreground">
          {v.analysed ? <>Analysed {relativeTime(v.analysed_at!)}{v.stale && <span className="text-amber-700"> · newer message not analysed</span>}</> : "Not analysed yet"}
        </p>
        {canReply && (
          <Button size="sm" variant="ghost" onClick={() => refresh.mutate()} disabled={refresh.isPending}><RefreshCw />{v.analysed ? "Refresh" : "Analyse"}</Button>
        )}
      </div>

      <Section icon={ClipboardList} title="Summary">
        {v.summary.text ? <p>{v.summary.text}</p> : <p className="text-muted-foreground">No summary yet.</p>}
        <div className="mt-1.5 flex flex-wrap gap-1">
          {v.summary.intents.slice(0, 3).map((i) => <Badge key={i} tone="accent">{humanize(i)}</Badge>)}
          {v.summary.sentiment && <Badge>{humanize(v.summary.sentiment)}</Badge>}
          {v.summary.language && <Badge>{languageName(v.summary.language)}</Badge>}
        </div>
      </Section>

      {v.missing_information.length > 0 && (
        <Section icon={HelpCircle} title="Missing information">
          <ul className="space-y-1.5">
            {v.missing_information.map((m, i) => (
              <li key={i}>
                <p>{m.detail}</p>
                {m.options.length > 0 && <p className="mt-0.5 text-xs text-muted-foreground">Options: {m.options.join(" · ")}</p>}
              </li>
            ))}
          </ul>
        </Section>
      )}

      {v.suggested_reply && (
        <SuggestedReply key={v.execution_id ?? "none"} conversationId={conversationId} reply={v.suggested_reply} canReply={canReply} />
      )}

      <Section icon={Wrench} title="Recommended resolution">
        {v.resolution.recommended ? <p className="font-medium">{v.resolution.recommended}</p> : <p className="text-muted-foreground">Analyse the conversation to get a recommendation.</p>}
        {v.resolution.reason && <p className="mt-0.5 text-xs text-muted-foreground">{v.resolution.reason}</p>}
        {v.resolution.facts.length > 0 && (
          <ul className="mt-2 space-y-1 rounded-md bg-surface-muted p-2 text-xs">{v.resolution.facts.map((f) => <li key={f}>{f}</li>)}</ul>
        )}
        {v.resolution.next_steps.length > 0 && (
          <ul className="mt-2 list-disc space-y-0.5 pl-4 text-xs">{v.resolution.next_steps.map((s) => <li key={s}>{s}</li>)}</ul>
        )}
        {v.resolution.suggested_actions.map((a) => (
          <div key={a.tool} className="mt-2 rounded-md border border-border p-2">
            <p className="font-mono text-xs">{a.tool}</p>
            <p className="text-xs text-muted-foreground">{a.description}</p>
            <p className="mt-0.5 text-xs">{Object.entries(a.args).map(([k, val]) => `${humanize(k)}: ${String(val)}`).join(" · ")}</p>
            {can("tools:execute_write") && (
              <Button size="sm" variant="secondary" className="mt-1.5" disabled={runTool.isPending} onClick={() => runTool.mutate(a)}>
                {a.needs_approval ? "Request approval" : "Run"}
              </Button>
            )}
          </div>
        ))}
        {v.resolution.pending_approvals.length > 0 && (
          <p className="mt-2 text-xs text-amber-800">Waiting on approval: {v.resolution.pending_approvals.map((p) => p.summary).join("; ")}</p>
        )}
      </Section>

      <Section icon={BookOpen} title="Relevant articles">
        {v.articles.length === 0 ? <p className="text-muted-foreground">No knowledge-base article matches this question.</p> : (
          <ul className="space-y-2">
            {v.articles.map((a) => (
              <li key={a.document_id + a.section} className="rounded-md border border-border p-2">
                <p className="text-xs font-medium">{a.title} › {a.section}</p>
                <p className="mt-0.5 text-xs text-muted-foreground">{a.excerpt}</p>
                {canReply && (
                  <button type="button" className="mt-1 text-xs text-accent hover:underline" onClick={() => insertIntoComposer(conversationId, a.excerpt, "reply", "append")}>Quote in reply</button>
                )}
              </li>
            ))}
          </ul>
        )}
      </Section>

      <NoteDraft key={v.note_draft} initial={v.note_draft} canReply={canReply} saving={saveNote.isPending} onSave={(t) => saveNote.mutate(t)} />
    </div>
  );
}

function SuggestedReply({ conversationId, reply, canReply }: { conversationId: string; reply: NonNullable<CopilotView["suggested_reply"]>; canReply: boolean }) {
  const [text, setText] = useState(reply.text);
  return (
    <Section icon={Sparkles} title={reply.origin === "held_draft" ? "Held AI draft" : "Suggested reply"}>
      {reply.quality && (
        <div className="mb-1.5 flex flex-wrap items-center gap-1.5 text-xs">
          <QualityBadge outcome={reply.quality.outcome} score={reply.quality.score} />
          {reply.quality.failed_checks.length > 0 && <span className="text-muted-foreground">Flagged: {reply.quality.failed_checks.map(humanize).join(", ")}</span>}
        </div>
      )}
      <Textarea aria-label="Suggested reply" dir="auto" className="min-h-24 text-sm" value={text} onChange={(e) => setText(e.target.value)} disabled={!canReply} />
      {reply.quality?.suggestions.length ? <p className="mt-1 text-xs text-muted-foreground">Tip: {reply.quality.suggestions[0]}</p> : null}
      {canReply && (
        <Button size="sm" variant="secondary" className="mt-2" disabled={!text.trim()} onClick={() => insertIntoComposer(conversationId, text, "reply")}>Use in reply</Button>
      )}
    </Section>
  );
}

function NoteDraft({ initial, canReply, saving, onSave }: { initial: string; canReply: boolean; saving: boolean; onSave: (t: string) => void }) {
  const [text, setText] = useState(initial);
  return (
    <Section icon={FileText} title="Internal note draft">
      <Textarea aria-label="Internal note draft" className="min-h-24 font-mono text-xs" value={text} onChange={(e) => setText(e.target.value)} disabled={!canReply} />
      {canReply && <Button size="sm" variant="secondary" className="mt-2" disabled={!text.trim() || saving} onClick={() => onSave(text)}>Save as note</Button>}
    </Section>
  );
}
