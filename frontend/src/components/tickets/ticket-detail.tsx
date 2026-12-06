"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, Copy, GitMerge, MessageSquare, RotateCcw, UserRound } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { PRIORITIES, PriorityBadge, TICKET_STATUSES, TicketStatusBadge } from "@/components/support/badges";
import { Avatar } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { ConfirmDialog } from "@/components/ui/confirm";
import { ErrorState } from "@/components/ui/error-state";
import { Field, Input, Select, Textarea } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { useToast } from "@/components/ui/toast";
import { api, errorMessage } from "@/lib/api";
import { useSession } from "@/lib/auth";
import { dateTime, humanize, relativeTime } from "@/lib/format";
import { useAssignableAgents, useMembers } from "@/lib/queries";
import { useRealtime } from "@/lib/realtime";
import type { Note, Ticket, TicketEvent } from "@/lib/types";

type Duplicate = { ticket: Ticket; similarity: number };

function describeEvent(e: TicketEvent, names: Map<string, string>): string {
  const who = (id: string | null) => (id ? names.get(id) ?? "a teammate" : "nobody");
  switch (e.event_type) {
    case "created": return "Ticket created";
    case "status_changed": return `Status: ${humanize(e.from_value)} → ${humanize(e.to_value)}`;
    case "reopened": return "Ticket reopened";
    case "assigned": return `Assigned to ${who(e.to_value)}`;
    case "unassigned": return `Unassigned from ${who(e.from_value)}`;
    case "priority_changed": return `Priority: ${humanize(e.from_value)} → ${humanize(e.to_value)}`;
    case "merged_into": return `Merged into ${e.to_value}`;
    case "merged_from": return `Merged ${e.to_value} into this ticket`;
    case "note_added": return "Internal note added";
    default: return humanize(e.event_type);
  }
}

export function TicketDetail() {
  const { id } = useParams<{ id: string }>();
  const qc = useQueryClient();
  const toast = useToast();
  const { can } = useSession();
  const { agents } = useAssignableAgents();
  const members = useMembers();
  const [note, setNote] = useState("");
  const [mergeTarget, setMergeTarget] = useState<Ticket | null>(null);
  const [tagInput, setTagInput] = useState("");

  const ticket = useQuery({ queryKey: ["tickets", "detail", id], queryFn: () => api<Ticket>(`/tickets/${id}`) });
  const events = useQuery({ queryKey: ["tickets", "events", id], queryFn: () => api<TicketEvent[]>(`/tickets/${id}/events`) });
  const notes = useQuery({ queryKey: ["tickets", "notes", id], queryFn: () => api<Note[]>(`/tickets/${id}/notes`) });
  const dups = useQuery({
    queryKey: ["tickets", "dups", id],
    queryFn: () => api<Duplicate[]>(`/tickets/${id}/duplicates`),
    enabled: !!ticket.data && !ticket.data.merged_into_id,
  });

  useRealtime((e) => {
    if (e.event.startsWith("ticket.") && (e.data.id === id || (e.data.ids as string[] | undefined)?.includes(id))) {
      qc.invalidateQueries({ queryKey: ["tickets"] });
    }
  });

  const invalidate = () => qc.invalidateQueries({ queryKey: ["tickets"] });
  const update = useMutation({
    mutationFn: (body: Record<string, unknown>) => api<Ticket>(`/tickets/${id}`, { method: "PATCH", body }),
    onSuccess: () => { invalidate(); toast.success("Ticket updated"); },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const reopen = useMutation({
    mutationFn: () => api<Ticket>(`/tickets/${id}/reopen`, { method: "POST" }),
    onSuccess: () => { invalidate(); toast.success("Ticket reopened"); },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const addNote = useMutation({
    mutationFn: () => api<Note>(`/tickets/${id}/notes`, { method: "POST", body: { body: note } }),
    onSuccess: () => { setNote(""); invalidate(); },
    onError: (e) => toast.error(errorMessage(e)),
  });

  if (ticket.isPending) return <div className="space-y-4"><Skeleton className="h-8 w-80" /><Skeleton className="h-64" /></div>;
  if (ticket.isError) return <Card><ErrorState error={ticket.error} onRetry={() => ticket.refetch()} /></Card>;
  const t = ticket.data;
  const editable = can("tickets:write") && !t.merged_into_id;
  const names = new Map((members.data ?? []).filter((m) => m.user_id).map((m) => [m.user_id!, m.full_name ?? m.email]));
  const closed = t.status === "resolved" || t.status === "closed";

  type Item = { at: string; kind: "event" | "note"; event?: TicketEvent; note?: Note };
  const timeline: Item[] = [
    ...(events.data ?? []).filter((e) => e.event_type !== "note_added").map((e) => ({ at: e.created_at, kind: "event" as const, event: e })),
    ...(notes.data ?? []).map((n) => ({ at: n.created_at, kind: "note" as const, note: n })),
  ].sort((a, b) => a.at.localeCompare(b.at));

  return (
    <>
      <Link href="/tickets" className="mb-4 inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
        <ArrowLeft className="size-4" /> Tickets
      </Link>
      <div className="mb-6 flex flex-col gap-3 lg:flex-row lg:items-start lg:justify-between">
        <div>
          <p className="font-mono text-sm text-muted-foreground">#{t.number}</p>
          <h1 className="text-xl font-semibold tracking-tight">{t.subject}</h1>
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <TicketStatusBadge value={t.status} />
            <PriorityBadge value={t.priority} />
            {t.is_demo && <Badge tone="warning">Demo data</Badge>}
            {t.merged_into_id && <Badge tone="neutral">Merged — read only</Badge>}
            <span className="text-xs text-muted-foreground">Created {relativeTime(t.created_at)}</span>
          </div>
        </div>
        <div className="flex gap-2">
          {t.conversation_id && (
            <Button variant="secondary" asChild>
              <Link href={`/inbox?c=${t.conversation_id}`}><MessageSquare /> Conversation</Link>
            </Button>
          )}
          {closed && editable && (
            <Button variant="secondary" onClick={() => reopen.mutate()} disabled={reopen.isPending}><RotateCcw /> Reopen</Button>
          )}
          {!closed && editable && (
            <Button onClick={() => update.mutate({ status: "resolved" })} disabled={update.isPending}>Resolve</Button>
          )}
        </div>
      </div>

      <div className="grid gap-6 lg:grid-cols-[1fr_320px]">
        <div className="space-y-6">
          <Card>
            <CardHeader><CardTitle>Description</CardTitle></CardHeader>
            <CardContent>
              <p className="whitespace-pre-wrap text-sm leading-relaxed">{t.description || <span className="text-muted-foreground">No description.</span>}</p>
            </CardContent>
          </Card>

          <Card>
            <CardHeader><CardTitle>Activity</CardTitle></CardHeader>
            <CardContent>
              {events.isPending ? <Skeleton className="h-24" /> : (
                <ol className="relative space-y-4 border-l border-border pl-5">
                  {timeline.map((item) => item.kind === "event" ? (
                    <li key={item.event!.id} className="text-sm">
                      <span className="absolute -left-[5px] mt-1.5 size-2.5 rounded-full border-2 border-surface bg-border-strong" />
                      <span className="text-foreground">{describeEvent(item.event!, names)}</span>
                      <span className="ml-2 text-xs text-muted-foreground">
                        {item.event!.actor_type === "user" ? names.get(item.event!.actor_user_id ?? "") ?? "" : humanize(item.event!.actor_type)} · {dateTime(item.at)}
                      </span>
                    </li>
                  ) : (
                    <li key={item.note!.id}>
                      <span className="absolute -left-[5px] mt-1.5 size-2.5 rounded-full border-2 border-surface bg-warning" />
                      <div className="rounded-md border border-amber-200 bg-warning-soft px-3 py-2 text-sm">
                        <p className="mb-1 text-xs font-medium text-amber-800">Internal note · {item.note!.author_name ?? "Teammate"} · {dateTime(item.at)}</p>
                        <p className="whitespace-pre-wrap">{item.note!.body}</p>
                      </div>
                    </li>
                  ))}
                </ol>
              )}
              {editable && (
                <form className="mt-5" onSubmit={(e) => { e.preventDefault(); if (note.trim()) addNote.mutate(); }}>
                  <Textarea aria-label="Internal note" placeholder="Add an internal note (not visible to the customer)" value={note}
                    onChange={(e) => setNote(e.target.value)} />
                  <div className="mt-2 flex justify-end">
                    <Button size="sm" type="submit" disabled={!note.trim() || addNote.isPending}>Add note</Button>
                  </div>
                </form>
              )}
            </CardContent>
          </Card>
        </div>

        <div className="space-y-6">
          <Card>
            <CardHeader><CardTitle>Details</CardTitle></CardHeader>
            <CardContent className="space-y-4">
              <Field label="Status" htmlFor="t-status">
                <Select id="t-status" value={t.status} disabled={!editable || update.isPending}
                  onChange={(e) => update.mutate({ status: e.target.value })}>
                  {TICKET_STATUSES.map((s) => <option key={s} value={s} disabled={s === "new" && t.status !== "new"}>{humanize(s)}</option>)}
                </Select>
              </Field>
              <Field label="Priority" htmlFor="t-priority">
                <Select id="t-priority" value={t.priority} disabled={!editable || update.isPending}
                  onChange={(e) => update.mutate({ priority: e.target.value })}>
                  {PRIORITIES.map((p) => <option key={p} value={p}>{humanize(p)}</option>)}
                </Select>
              </Field>
              <Field label="Assignee" htmlFor="t-assignee">
                <Select id="t-assignee" value={t.assigned_agent_id ?? ""} disabled={!editable || !can("tickets:assign") || update.isPending}
                  onChange={(e) => update.mutate({ assigned_agent_id: e.target.value || null })}>
                  <option value="">Unassigned</option>
                  {agents.map((a) => <option key={a.user_id} value={a.user_id!}>{a.full_name}</option>)}
                </Select>
              </Field>
              <Field label="Category" htmlFor="t-category">
                <Input id="t-category" defaultValue={t.category ?? ""} disabled={!editable} key={t.category}
                  onBlur={(e) => e.target.value !== (t.category ?? "") && update.mutate({ category: e.target.value || null })} />
              </Field>
              <div>
                <p className="mb-1.5 text-sm font-medium">Tags</p>
                <div className="flex flex-wrap gap-1">
                  {t.tags.map((tag) => (
                    <Badge key={tag}>
                      {tag}
                      {editable && <button aria-label={`Remove tag ${tag}`} className="ml-0.5 hover:text-danger" onClick={() => update.mutate({ tags: t.tags.filter((x) => x !== tag) })}>×</button>}
                    </Badge>
                  ))}
                  {!t.tags.length && <span className="text-sm text-muted-foreground">None</span>}
                </div>
                {editable && (
                  <form className="mt-2" onSubmit={(e) => { e.preventDefault(); const v = tagInput.trim().toLowerCase(); if (v && !t.tags.includes(v)) update.mutate({ tags: [...t.tags, v] }); setTagInput(""); }}>
                    <Input aria-label="Add tag" placeholder="Add tag and press Enter" value={tagInput} onChange={(e) => setTagInput(e.target.value)} />
                  </form>
                )}
              </div>
              <dl className="grid grid-cols-2 gap-y-2 border-t border-border pt-4 text-sm">
                <dt className="text-muted-foreground">Resolution due</dt><dd>{dateTime(t.resolution_due_at)}</dd>
                <dt className="text-muted-foreground">SLA</dt><dd>{humanize(t.sla_status)}</dd>
                <dt className="text-muted-foreground">First response</dt><dd>{dateTime(t.first_response_at)}</dd>
                <dt className="text-muted-foreground">AI handling</dt><dd>{humanize(t.ai_handling_status)}</dd>
                <dt className="text-muted-foreground">Reopened</dt><dd>{t.reopened_count}×</dd>
              </dl>
            </CardContent>
          </Card>

          {t.customer && (
            <Card>
              <CardHeader><CardTitle>Customer</CardTitle></CardHeader>
              <CardContent>
                <Link href={`/customers/${t.customer.id}`} className="flex items-center gap-3 hover:text-accent">
                  <Avatar name={t.customer.name} />
                  <div className="min-w-0">
                    <p className="truncate text-sm font-medium">{t.customer.name}</p>
                    <p className="truncate text-xs text-muted-foreground">{t.customer.email}</p>
                  </div>
                  <UserRound className="ml-auto size-4 text-muted-foreground" />
                </Link>
              </CardContent>
            </Card>
          )}

          {!!dups.data?.length && (
            <Card>
              <CardHeader>
                <CardTitle className="flex items-center gap-2"><Copy className="size-4" /> Possible duplicates</CardTitle>
              </CardHeader>
              <CardContent className="space-y-3">
                {dups.data.map((d) => (
                  <div key={d.ticket.id} className="rounded-md border border-border p-3 text-sm">
                    <Link href={`/tickets/${d.ticket.id}`} className="font-medium hover:text-accent">#{d.ticket.number} {d.ticket.subject}</Link>
                    <p className="mt-1 text-xs text-muted-foreground">{Math.round(d.similarity * 100)}% text similarity · {humanize(d.ticket.status)}</p>
                    {can("tickets:merge") && editable && (
                      <Button size="sm" variant="secondary" className="mt-2" onClick={() => setMergeTarget(d.ticket)}>
                        <GitMerge /> Merge into this ticket
                      </Button>
                    )}
                  </div>
                ))}
              </CardContent>
            </Card>
          )}
        </div>
      </div>

      <ConfirmDialog
        open={!!mergeTarget}
        onOpenChange={(o) => !o && setMergeTarget(null)}
        title={`Merge #${mergeTarget?.number} into #${t.number}?`}
        description={`#${mergeTarget?.number} will be closed and marked as merged. Its tags move to this ticket. This can't be undone.`}
        confirmLabel="Merge"
        onConfirm={async () => {
          try {
            await api(`/tickets/${id}/merge`, { method: "POST", body: { source_ticket_ids: [mergeTarget!.id] } });
            toast.success("Tickets merged");
            invalidate();
          } catch (e) {
            toast.error(errorMessage(e));
          }
        }}
      />
    </>
  );
}
