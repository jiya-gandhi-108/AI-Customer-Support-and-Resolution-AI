"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Bot, CheckCircle2, FlaskConical, Lock, Mail, MessageSquare, Paperclip, Pencil, RotateCcw, Send, ShieldCheck, Sparkles } from "lucide-react";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { MessageAnnotationsView } from "@/components/ai/annotations";
import { ApprovalsPanel } from "@/components/ai/approvals-panel";
import { CopilotPanel } from "@/components/ai/copilot-panel";
import { QualityBadge } from "@/components/quality/quality-badge";
import { ExecutionDrawer } from "@/components/ai/execution-drawer";
import { ConversationStatusBadge, PRIORITIES, SentimentBadge } from "@/components/support/badges";
import { Avatar } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter } from "@/components/ui/dialog";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Field, Select, Textarea } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { useToast } from "@/components/ui/toast";
import { api, apiBlob, errorMessage } from "@/lib/api";
import { useSession } from "@/lib/auth";
import { dateTime, humanize, languageName } from "@/lib/format";
import { useAssignableAgents } from "@/lib/queries";
import { onComposerInsert } from "@/lib/composer-bridge";
import { useRealtime } from "@/lib/realtime";
import type { ConversationDetail, DraftCheck, ExecutionBrief, HandlingMode, Message, MessageAnnotations, Note } from "@/lib/types";
import { cn } from "@/lib/utils";

const MODES: { value: HandlingMode; label: string; hint: string }[] = [
  { value: "ai", label: "AI", hint: "AI answers eligible messages" },
  { value: "copilot", label: "Copilot", hint: "AI suggests, you send" },
  { value: "human", label: "Human", hint: "Agents handle everything" },
];
const EDIT_WINDOW_MS = 15 * 60 * 1000;

function MessageBubble({ m, mine, customerName, onEdit, onTrace, conversationId }: { m: Message; mine: boolean; customerName: string; onEdit?: () => void; onTrace: (id: string) => void; conversationId: string }) {
  const fromCustomer = m.sender_type === "customer";
  const text = m.edited_text ?? m.original_text;
  return (
    <div className={cn("flex gap-2", fromCustomer ? "justify-start" : "justify-end")}>
      {fromCustomer && <Avatar name={customerName} className="mt-5 size-7 text-[10px]" />}
      <div className={cn("max-w-[75%]", !fromCustomer && "items-end text-right")}>
        <p className="mb-1 text-[11px] text-muted-foreground">
          {m.sender_type === "ai" ? "AI assistant" : fromCustomer ? customerName : m.sender_name ?? "Agent"} · {dateTime(m.created_at)}
          {m.language && m.language !== "en" ? ` · ${languageName(m.language)}` : ""}
          {m.ai_annotations?.test_channel ? " · test message" : ""}
        </p>
        <div dir="auto" className={cn(
          "inline-block whitespace-pre-wrap rounded-2xl px-3.5 py-2 text-left text-sm leading-relaxed",
          fromCustomer ? "rounded-tl-sm border border-border bg-surface" :
            m.sender_type === "ai" ? "rounded-tr-sm border border-indigo-200 bg-accent-soft" : "rounded-tr-sm bg-accent text-white",
        )}>
          {text}
        </div>
        {m.attachments?.length > 0 && <Attachments items={m.attachments as AttachmentMeta[]} conversationId={conversationId} />}
        {!fromCustomer && <EmailDelivery ann={m.ai_annotations} />}
        {fromCustomer && <Translation m={m} conversationId={conversationId} />}
        {fromCustomer && (
          <MessageAnnotationsView ann={m.ai_annotations as MessageAnnotations | null} normalized={m.normalized_text}
            original={m.original_text} onTrace={onTrace} />
        )}
        {m.sender_type === "ai" && typeof m.ai_annotations?.execution_id === "string" && (() => {
          const ann = m.ai_annotations as MessageAnnotations;
          return (
            <div className="mt-1 flex flex-wrap items-center justify-end gap-1 text-[11px]">
              {ann.sources?.map((s) => <Badge key={s.document_id + s.section} className="text-[10px]" title="Knowledge source">📄 {s.title} › {s.section}</Badge>)}
              {ann.quality && ann.quality.outcome !== "pass" && <QualityBadge outcome={ann.quality.outcome} score={ann.quality.score} />}
              {ann.tools?.map((t, i) => <Badge key={t.tool + i} tone={t.status === "succeeded" ? "success" : t.status === "awaiting_approval" ? "warning" : "neutral"} className="text-[10px] font-mono">{t.tool}</Badge>)}
              <button type="button" className="text-accent hover:underline" onClick={() => onTrace(ann.execution_id!)}>Why this reply?</button>
            </div>
          );
        })()}
        {(m.edited_at || (mine && onEdit)) && (
          <p className="mt-1 text-[11px] text-muted-foreground">
            {m.edited_at && <span title={`Original: ${m.original_text}`}>Edited · original kept</span>}
            {mine && onEdit && <button className="ml-2 inline-flex items-center gap-1 hover:text-foreground" onClick={onEdit}><Pencil className="size-3" />Edit</button>}
          </p>
        )}
      </div>
    </div>
  );
}

type AttachmentMeta = { id: string; name?: string; mime?: string; size?: number };

/** Visitor uploads, fetched with the agent's credentials (never a public link). */
function Attachments({ items, conversationId }: { items: AttachmentMeta[]; conversationId: string }) {
  const toast = useToast();
  const [busy, setBusy] = useState<string | null>(null);
  const open = async (a: AttachmentMeta) => {
    setBusy(a.id);
    try {
      const url = URL.createObjectURL(await apiBlob(`/conversations/${conversationId}/attachments/${a.id}`));
      const link = document.createElement("a");
      link.href = url;
      if (a.mime?.startsWith("image/") || a.mime === "application/pdf") link.target = "_blank";
      else link.download = a.name ?? "attachment";
      link.rel = "noopener";
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 60_000);
    } catch (e) { toast.error(errorMessage(e)); } finally { setBusy(null); }
  };
  return (
    <div className="mt-1 flex flex-wrap gap-1.5">
      {items.map((a) => (
        <button key={a.id} type="button" onClick={() => open(a)} disabled={busy === a.id}
          className="inline-flex items-center gap-1 rounded-md border border-border bg-surface px-2 py-1 text-xs hover:bg-surface-muted disabled:opacity-60">
          <Paperclip className="size-3" />{a.name ?? "Attachment"}
          {a.size ? <span className="text-muted-foreground">· {a.size < 1024 * 1024 ? `${Math.max(1, Math.round(a.size / 1024))} KB` : `${(a.size / 1048576).toFixed(1)} MB`}</span> : null}
          {busy === a.id && <span className="text-muted-foreground">…</span>}
        </button>
      ))}
    </div>
  );
}

/** Outcome of sending a reply by email: shown honestly, including "not sent". */
function EmailDelivery({ ann }: { ann: Record<string, unknown> | null }) {
  const d = ann?.email_delivery as { status: string; detail?: string } | undefined;
  if (!d) return null;
  const label = d.status === "sent" ? "Emailed to customer" : d.status === "not_configured" ? "Not emailed: email isn't connected" : `Email failed${d.detail ? ` (${d.detail})` : ""}`;
  return (
    <p className={cn("mt-1 inline-flex items-center gap-1 text-[11px]", d.status === "sent" ? "text-muted-foreground" : "text-danger")}>
      <Mail className="size-3" />{label}
      {d.status !== "sent" && <Link href="/integrations" className="ml-1 underline">Integrations</Link>}
    </p>
  );
}

/** Agent-side translation; the customer's original text is never changed. */
function Translation({ m, conversationId }: { m: Message; conversationId: string }) {
  const { workspace } = useSession();
  const qc = useQueryClient();
  const target = workspace?.default_language || "en";
  const ann = m.ai_annotations as MessageAnnotations | null;
  const existing = ann?.translations?.[target];
  const [shown, setShown] = useState(false);
  const t = useMutation({
    mutationFn: () => api<{ text: string }>(`/conversations/${conversationId}/messages/${m.id}/translate`, { method: "POST", body: { target } }),
    onSuccess: () => { setShown(true); qc.invalidateQueries({ queryKey: ["conversations", "detail", conversationId] }); },
  });
  if (!m.language || m.language === target) return null;
  const text = existing?.text ?? t.data?.text;
  return (
    <div className="mt-1 text-[11px]">
      {text && (shown || existing) ? (
        <p className="max-w-full rounded-md bg-surface-muted px-2 py-1 text-xs text-foreground" dir="auto">
          <span className="text-muted-foreground">{languageName(target)}: </span>{text}
        </p>
      ) : (
        <button type="button" className="text-accent hover:underline disabled:opacity-50" disabled={t.isPending} onClick={() => t.mutate()}>
          {t.isPending ? "Translating…" : `Translate to ${languageName(target)}`}
        </button>
      )}
      {t.isError && <p className="mt-0.5 text-muted-foreground">{errorMessage(t.error)}</p>}
    </div>
  );
}

function NoteBubble({ n }: { n: Note }) {
  return (
    <div className="mx-auto max-w-[85%] rounded-md border border-amber-200 bg-warning-soft px-3 py-2 text-sm">
      <p className="mb-0.5 flex items-center gap-1 text-[11px] font-medium text-amber-800"><Lock className="size-3" />Internal note · {n.author_name ?? "Teammate"} · {dateTime(n.created_at)}</p>
      <p className="whitespace-pre-wrap">{n.body}</p>
    </div>
  );
}

export function ConversationPane({ id }: { id: string }) {
  const qc = useQueryClient();
  const toast = useToast();
  const { user, can } = useSession();
  const { agents } = useAssignableAgents();
  const [tab, setTab] = useState<"reply" | "note" | "customer">("reply");
  const [text, setText] = useState("");
  const [typing, setTyping] = useState<string | null>(null);
  const [escalating, setEscalating] = useState(false);
  const [editing, setEditing] = useState<Message | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const [traceId, setTraceId] = useState<string | null>(null);
  const [dismissed, setDismissed] = useState<string | null>(null);
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 30_000);
    return () => clearInterval(t);
  }, []);
  const [check, setCheck] = useState<DraftCheck | null>(null);
  const [copilotOpen, setCopilotOpen] = useState(false);
  useEffect(() => onComposerInsert(id, (t, target, mode) => {
    setTab(target);
    setText((cur) => (mode === "append" && cur.trim() ? `${cur.trimEnd()}\n\n${t}` : t));
    setCheck(null);
  }), [id]);
  const bottomRef = useRef<HTMLDivElement>(null);
  const lastTypingSent = useRef(0);
  const typingTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const conv = useQuery({ queryKey: ["conversations", "detail", id], queryFn: () => api<ConversationDetail>(`/conversations/${id}`) });
  const executions = useQuery({
    queryKey: ["conversations", "executions", id],
    queryFn: () => api<ExecutionBrief[]>(`/conversations/${id}/executions`, { query: { limit: 5 } }),
  });
  const invalidate = () => qc.invalidateQueries({ queryKey: ["conversations"] });

  useEffect(() => {
    if (conv.data?.unread_count) {
      void api(`/conversations/${id}/read`, { method: "POST" }).then(() => {
        qc.invalidateQueries({ queryKey: ["conversations", "list"] });
        qc.invalidateQueries({ queryKey: ["conversations", "counts"] });
      });
    }
  }, [conv.data?.unread_count, id, qc]);

  const messageCount = (conv.data?.messages.length ?? 0) + (conv.data?.notes.length ?? 0);
  useEffect(() => {
    bottomRef.current?.scrollIntoView({ block: "end" });
  }, [messageCount, id]);

  useRealtime((e) => {
    const cid = (e.data.conversation_id ?? e.data.id) as string | undefined;
    if (e.event === "typing" && cid === id && e.data.user_id !== user.id) {
      setTyping(e.data.is_typing ? (e.data.name as string) : null);
      if (typingTimer.current) clearTimeout(typingTimer.current);
      typingTimer.current = setTimeout(() => setTyping(null), 6000);
      return;
    }
    if (e.event === "ai.execution.completed" && cid === id) {
      qc.invalidateQueries({ queryKey: ["conversations", "executions", id] });
      qc.invalidateQueries({ queryKey: ["conversations", "detail", id] });
      return;
    }
    if (["message.created", "message.updated", "note.created", "conversation.updated"].includes(e.event) && cid === id) {
      if (e.event === "message.created") setTyping(null);
      qc.invalidateQueries({ queryKey: ["conversations", "detail", id] });
    }
  });

  const sendTyping = (isTyping: boolean) => {
    const now = Date.now();
    if (isTyping && now - lastTypingSent.current < 3000) return;
    lastTypingSent.current = isTyping ? now : 0;
    void api(`/conversations/${id}/typing`, { method: "POST", body: { is_typing: isTyping } }).catch(() => {});
  };

  const update = useMutation({
    mutationFn: (body: Record<string, unknown>) => api(`/conversations/${id}`, { method: "PATCH", body }),
    onSuccess: invalidate,
    onError: (e) => toast.error(errorMessage(e)),
  });
  const runAi = useMutation({
    mutationFn: () => api(`/conversations/${id}/ai/run`, { method: "POST" }),
    onSuccess: () => toast.success("Analysing the latest customer message…"),
    onError: (e) => toast.error(errorMessage(e)),
  });
  const send = useMutation({
    mutationFn: async () => {
      const body = text.trim();
      if (tab === "note") return api(`/conversations/${id}/notes`, { method: "POST", body: { body } });
      if (tab === "customer") return api(`/conversations/${id}/customer-messages`, { method: "POST", body: { text: body } });
      return api(`/conversations/${id}/messages`, { method: "POST", body: { text: body, client_message_id: crypto.randomUUID() } });
    },
    onSuccess: () => { setText(""); setCheck(null); sendTyping(false); invalidate(); },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const checkDraft = useMutation({
    mutationFn: () => api<DraftCheck>(`/conversations/${id}/copilot/check`, { method: "POST", body: { text: text.trim() } }),
    onSuccess: setCheck,
    onError: (e) => toast.error(errorMessage(e)),
  });

  if (conv.isPending) return <div className="space-y-4 p-6"><Skeleton className="h-10 w-2/3" /><Skeleton className="h-40" /><Skeleton className="h-24" /></div>;
  if (conv.isError) return <ErrorState error={conv.error} onRetry={() => conv.refetch()} />;
  const c = conv.data;
  const canReply = can("conversations:reply");
  const closed = c.status === "resolved" || c.status === "archived";

  const lastCustomer = [...c.messages].reverse().find((m) => m.sender_type === "customer");
  const lastOutbound = [...c.messages].reverse().find((m) => m.sender_type !== "customer");
  const latestExec = executions.data?.[0];
  const suggestion = latestExec?.suggested_reply && latestExec.id !== dismissed
    && (!lastOutbound || new Date(latestExec.started_at) > new Date(lastOutbound.created_at)) ? latestExec : null;
  const analysing = !!lastCustomer && !(lastCustomer.ai_annotations as MessageAnnotations | null)?.execution_id
    && now - new Date(lastCustomer.created_at).getTime() >= 0 && now - new Date(lastCustomer.created_at).getTime() < 90_000
    && c.handling_mode !== "human" && !lastCustomer.ai_annotations?.seeded_demo;

  type Item = { at: string; m?: Message; n?: Note };
  const items: Item[] = [...c.messages.map((m) => ({ at: m.created_at, m })), ...c.notes.map((n) => ({ at: n.created_at, n }))]
    .sort((a, b) => a.at.localeCompare(b.at));

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="space-y-3 border-b border-border px-5 py-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="min-w-0">
            <h2 className="truncate text-base font-semibold">{c.subject ?? `Conversation with ${c.customer.name}`}</h2>
            <div className="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
              <ConversationStatusBadge value={c.status} />
              <SentimentBadge value={c.sentiment} />
              <span>{humanize(c.channel)}</span>
              {c.language && <span>· {languageName(c.language)}</span>}
              {c.ticket_number && <Link href={`/tickets/${c.ticket_id}`} className="text-accent hover:underline">· Ticket #{c.ticket_number}</Link>}
              {c.is_demo && <Badge tone="warning">Demo data</Badge>}
              {c.is_test && <Badge tone="accent" title="Started from the widget preview or in test mode; left out of analytics">Test</Badge>}
            </div>
          </div>
          {canReply && (
            <div className="flex gap-2">
              <Button size="sm" variant="ghost" className="xl:hidden" onClick={() => setCopilotOpen(true)}><Sparkles /> Copilot</Button>
              {c.status !== "escalated" && !closed && (
                <Button size="sm" variant="secondary" onClick={() => setEscalating(true)}><AlertTriangle /> Escalate</Button>
              )}
              {closed ? (
                <Button size="sm" variant="secondary" onClick={() => update.mutate({ status: "open" })}><RotateCcw /> Reopen</Button>
              ) : (
                <Button size="sm" onClick={() => update.mutate({ status: "resolved" })}><CheckCircle2 /> Resolve</Button>
              )}
            </div>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <div role="radiogroup" aria-label="Handling mode" className="inline-flex rounded-md border border-border bg-surface-muted p-0.5">
            {MODES.map((m) => (
              <button key={m.value} role="radio" aria-checked={c.handling_mode === m.value} title={m.hint}
                disabled={!can("conversations:mode") || update.isPending}
                onClick={() => c.handling_mode !== m.value && update.mutate({ handling_mode: m.value })}
                className={cn("rounded px-2.5 py-1 text-xs font-medium transition-colors disabled:cursor-not-allowed",
                  c.handling_mode === m.value ? "bg-surface text-foreground shadow-sm" : "text-muted-foreground hover:text-foreground")}>
                {m.value === "ai" && <Bot className="mr-1 inline size-3" />}{m.label}
              </button>
            ))}
          </div>
          <Select aria-label="Assignee" className="h-8 w-44 text-xs" value={c.assigned_agent?.id ?? ""} disabled={!can("conversations:assign")}
            onChange={(e) => update.mutate({ assigned_agent_id: e.target.value || null })}>
            <option value="">Unassigned</option>
            {agents.map((a) => <option key={a.user_id} value={a.user_id!}>{a.full_name}</option>)}
          </Select>
          <Select aria-label="Priority" className="h-8 w-32 text-xs" value={c.priority} disabled={!canReply}
            onChange={(e) => update.mutate({ priority: e.target.value })}>
            {PRIORITIES.map((p) => <option key={p} value={p}>{humanize(p)}</option>)}
          </Select>
          <Select aria-label="Status" className="h-8 w-48 text-xs" value={c.status} disabled={!canReply}
            onChange={(e) => update.mutate({ status: e.target.value })}>
            {["open", "waiting_for_agent", "waiting_for_customer", "escalated", "resolved", "archived"].map((s) => <option key={s} value={s}>{humanize(s)}</option>)}
          </Select>
        </div>
        {c.handling_mode === "ai" && (
          <p className="rounded-md bg-accent-soft px-3 py-1.5 text-xs text-accent">
            AI mode: the assistant replies to eligible messages, asks one clarifying question when information is missing, and hands off to a person when it can&apos;t resolve the request. Replying yourself switches to Human mode.
          </p>
        )}
        {c.escalation_reason && c.status === "escalated" && (
          <p className="rounded-md bg-danger-soft px-3 py-1.5 text-xs text-danger">Escalated: {c.escalation_reason}</p>
        )}
      </div>

      <div className="min-h-0 flex-1 space-y-4 overflow-y-auto bg-background px-5 py-4" aria-live="polite">
        {c.handoff_summary && c.status === "escalated" && (
          <div className="rounded-lg border border-red-200 bg-surface p-3 text-sm">
            <p className="mb-1 flex items-center gap-1.5 text-xs font-semibold text-danger"><AlertTriangle className="size-3.5" />AI hand-off summary</p>
            <p className="font-medium">{c.handoff_summary.issue}</p>
            <p className="mt-1 text-xs text-muted-foreground">Why: {c.handoff_summary.reason}</p>
            {!!c.handoff_summary.entities.length && (
              <p className="mt-1 text-xs">Details: {c.handoff_summary.entities.map((e) => `${e.normalized}${e.verified ? " ✓" : " (unverified)"}`).join(", ")}</p>
            )}
            {!!c.handoff_summary.suggested_next_steps.length && (
              <ul className="mt-2 list-disc space-y-0.5 pl-5 text-xs text-muted-foreground">{c.handoff_summary.suggested_next_steps.map((s) => <li key={s}>{s}</li>)}</ul>
            )}
            {c.handoff_summary.held_draft && <p className="mt-2 text-xs">Held AI draft: <span className="italic">“{c.handoff_summary.held_draft}”</span></p>}
          </div>
        )}
        {items.length === 0 && <EmptyState icon={MessageSquare} title="No messages yet" />}
        {items.map((it) => it.m ? (
          <MessageBubble key={it.m.id} m={it.m} customerName={c.customer.name} onTrace={setTraceId} conversationId={c.id}
            mine={it.m.sender_type === "agent" && it.m.sender_user_id === user.id}
            onEdit={canReply && it.m.sender_user_id === user.id && now - new Date(it.m.created_at).getTime() < EDIT_WINDOW_MS ? () => setEditing(it.m!) : undefined} />
        ) : <NoteBubble key={it.n!.id} n={it.n!} />)}
        {typing && <p className="text-xs italic text-muted-foreground">{typing} is typing…</p>}
        {analysing && <p className="flex items-center gap-1.5 text-xs text-accent"><Sparkles className="size-3.5 animate-pulse" />AI is reading the latest message…</p>}
        {c.pending_question && c.status === "waiting_for_customer" && (
          <p className="text-center text-[11px] text-muted-foreground">Waiting for the customer to answer: {humanize(c.pending_question.entity ?? c.pending_question.kind)}</p>
        )}
        <div ref={bottomRef} />
      </div>

      {canReply && suggestion && (
        <div className="border-t border-indigo-200 bg-accent-soft/60 px-3 py-2.5">
          <div className="flex items-center justify-between gap-2">
            <p className="flex items-center gap-1.5 text-xs font-semibold text-accent"><Sparkles className="size-3.5" />Copilot suggestion</p>
            <div className="flex gap-1">
              <button type="button" className="text-xs text-accent hover:underline" onClick={() => setTraceId(suggestion.id)}>Why?</button>
              <button type="button" className="ml-2 text-xs text-muted-foreground hover:text-foreground" onClick={() => setDismissed(suggestion.id)}>Dismiss</button>
            </div>
          </div>
          <p className="mt-1 text-sm" dir="auto">{suggestion.suggested_reply}</p>
          <Button size="sm" variant="secondary" className="mt-2" onClick={() => { setTab("reply"); setText(suggestion.suggested_reply ?? ""); setDismissed(suggestion.id); }}>
            Use and edit
          </Button>
        </div>
      )}
      <div className="border-t border-border px-4 py-2 empty:hidden"><ApprovalsPanel conversationId={c.id} /></div>
      {canReply ? (
        <form className="border-t border-border bg-surface p-3" onSubmit={(e) => { e.preventDefault(); if (text.trim()) send.mutate(); }}>
          <div className="mb-2 flex gap-1 text-xs">
            {([["reply", "Reply"], ["note", "Internal note"], ["customer", "Test as customer"]] as const).map(([k, label]) => (
              <button key={k} type="button" onClick={() => setTab(k)}
                className={cn("rounded-md px-2.5 py-1 font-medium", tab === k ? (k === "note" ? "bg-warning-soft text-amber-800" : k === "customer" ? "bg-surface-muted text-foreground" : "bg-accent-soft text-accent") : "text-muted-foreground hover:text-foreground")}>
                {k === "customer" && <FlaskConical className="mr-1 inline size-3" />}{label}
              </button>
            ))}
          </div>
          <Textarea aria-label={tab === "note" ? "Internal note" : tab === "customer" ? "Customer test message" : "Reply"} dir="auto"
            placeholder={tab === "note" ? "Only your team sees this" : tab === "customer" ? "Simulate a customer message (marked as a test)" : `Reply to ${c.customer.name}…`}
            className={cn("min-h-20", tab === "note" && "border-amber-200 bg-warning-soft/40")} value={text}
            onChange={(e) => { setText(e.target.value); setCheck(null); if (tab === "reply") sendTyping(true); }}
            onBlur={() => tab === "reply" && sendTyping(false)}
            onKeyDown={(e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey) && text.trim()) { e.preventDefault(); send.mutate(); } }} />
          {check && tab === "reply" && <DraftCheckResult check={check} />}
          <div className="mt-2 flex items-center justify-between">
            <span className="flex items-center gap-3 text-[11px] text-muted-foreground">
              Ctrl + Enter to send
              {tab === "reply" && (
                <button type="button" className="inline-flex items-center gap-1 text-accent hover:underline disabled:opacity-50"
                  disabled={!text.trim() || checkDraft.isPending} onClick={() => checkDraft.mutate()}>
                  <ShieldCheck className="size-3" />{checkDraft.isPending ? "Checking…" : "Check draft"}
                </button>
              )}
              {c.handling_mode !== "ai" && (
                <button type="button" className="inline-flex items-center gap-1 text-accent hover:underline disabled:opacity-50" disabled={runAi.isPending}
                  onClick={() => runAi.mutate()}><Sparkles className="size-3" />Suggest reply</button>
              )}
            </span>
            <Button type="submit" size="sm" disabled={!text.trim() || send.isPending}>
              <Send /> {tab === "note" ? "Add note" : tab === "customer" ? "Send as customer" : "Send"}
            </Button>
          </div>
        </form>
      ) : (
        <p className="border-t border-border p-3 text-center text-xs text-muted-foreground">You have read-only access.</p>
      )}

      <ExecutionDrawer executionId={traceId} onClose={() => setTraceId(null)} />
      <Dialog open={copilotOpen} onOpenChange={setCopilotOpen}>
        <DialogContent title="Copilot" description="Suggestions only. Edit before using; nothing is sent for you." className="max-w-xl p-0">
          <CopilotPanel conversationId={id} />
        </DialogContent>
      </Dialog>
      <EscalateDialog open={escalating} onOpenChange={setEscalating} conversationId={id} onDone={invalidate} />
      {editing && <EditMessageDialog message={editing} conversationId={id} onClose={() => setEditing(null)} onDone={invalidate} />}
    </div>
  );
}

function EscalateDialog({ open, onOpenChange, conversationId, onDone }: { open: boolean; onOpenChange: (o: boolean) => void; conversationId: string; onDone: () => void }) {
  const toast = useToast();
  const { agents } = useAssignableAgents();
  const [reason, setReason] = useState("");
  const [assignee, setAssignee] = useState("");
  const esc = useMutation({
    mutationFn: () => api(`/conversations/${conversationId}/escalate`, { method: "POST", body: { reason, assign_to: assignee || null } }),
    onSuccess: () => { toast.success("Escalated — a linked ticket now tracks this"); onDone(); onOpenChange(false); setReason(""); },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent title="Escalate conversation" description="Raises priority, switches to human handling and opens (or escalates) the linked ticket.">
        <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); esc.mutate(); }}>
          <Field label="Reason" htmlFor="esc-reason"><Textarea id="esc-reason" value={reason} onChange={(e) => setReason(e.target.value)} placeholder="What does the next person need to know?" /></Field>
          <Field label="Assign to" htmlFor="esc-assignee">
            <Select id="esc-assignee" value={assignee} onChange={(e) => setAssignee(e.target.value)}>
              <option value="">Keep current assignee</option>
              {agents.map((a) => <option key={a.user_id} value={a.user_id!}>{a.full_name} ({humanize(a.role)})</option>)}
            </Select>
          </Field>
          <DialogFooter>
            <Button type="button" variant="secondary" onClick={() => onOpenChange(false)}>Cancel</Button>
            <Button type="submit" variant="danger" disabled={reason.trim().length < 3 || esc.isPending}>Escalate</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function EditMessageDialog({ message, conversationId, onClose, onDone }: { message: Message; conversationId: string; onClose: () => void; onDone: () => void }) {
  const toast = useToast();
  const [value, setValue] = useState(message.edited_text ?? message.original_text);
  const save = useMutation({
    mutationFn: () => api(`/conversations/${conversationId}/messages/${message.id}`, { method: "PATCH", body: { text: value } }),
    onSuccess: () => { onDone(); onClose(); },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent title="Edit message" description="The original text is kept in the record.">
        <form onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
          <Textarea aria-label="Message" value={value} onChange={(e) => setValue(e.target.value)} />
          <DialogFooter>
            <Button type="button" variant="secondary" onClick={onClose}>Cancel</Button>
            <Button type="submit" disabled={!value.trim() || save.isPending}>Save</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function DraftCheckResult({ check }: { check: DraftCheck }) {
  const issues = check.checks.filter((c) => !c.passed);
  return (
    <div role="status" className={cn("mt-2 rounded-md border px-3 py-2 text-xs", check.critical_failures.length ? "border-red-200 bg-danger-soft" : issues.length ? "border-amber-200 bg-warning-soft" : "border-emerald-200 bg-success-soft")}>
      <div className="flex items-center gap-2"><QualityBadge outcome={check.outcome} score={check.score} />
        <span>{issues.length ? `${issues.length} thing(s) to look at before sending` : "No issues found by the policy checks"}</span></div>
      {issues.length > 0 && (
        <ul className="mt-1.5 space-y-0.5">
          {issues.map((c) => <li key={c.name}>{c.critical ? "⛔" : "⚠️"} <span className="font-medium">{humanize(c.name)}</span>: {c.evidence}</li>)}
        </ul>
      )}
      {check.suggestions.length > 0 && <p className="mt-1 text-muted-foreground">Tip: {check.suggestions[0]}</p>}
      <p className="mt-1 text-[10px] text-muted-foreground">Advice from automated checks; you decide what to send.</p>
    </div>
  );
}
