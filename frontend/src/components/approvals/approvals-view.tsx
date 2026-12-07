"use client";

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ShieldCheck } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { PageHeader } from "@/components/layout/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { useToast } from "@/components/ui/toast";
import { api, errorMessage } from "@/lib/api";
import { useSession } from "@/lib/auth";
import { dateTime, humanize, relativeTime } from "@/lib/format";
import { useRealtime } from "@/lib/realtime";
import type { Approval } from "@/lib/types";
import { cn } from "@/lib/utils";

const TABS = ["pending", "approved", "rejected"] as const;

function evidenceLine(a: Approval): string | null {
  const el = a.evidence.eligibility as { explanation?: string } | undefined;
  return typeof el?.explanation === "string" ? el.explanation : null;
}

function ApprovalCard({ a }: { a: Approval }) {
  const { can, user } = useSession();
  const qc = useQueryClient();
  const toast = useToast();
  const [note, setNote] = useState("");
  const decide = useMutation({
    mutationFn: (action: "approve" | "reject") => api<Approval>(`/approvals/${a.id}/${action}`, { method: "POST", body: { note: note || null } }),
    onSuccess: (r, action) => {
      qc.invalidateQueries({ queryKey: ["approvals"] });
      const follow = r.evidence.follow_up as { customer_notified?: boolean } | undefined;
      toast.success(action === "approve" ? (follow?.customer_notified ? "Approved, done, and the customer was told" : "Approved and done") : "Rejected; the conversation is back with an agent");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const allowed = can(a.required_permission);
  const why = evidenceLine(a);
  return (
    <li className="p-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="font-medium">{a.action_summary}</p>
          <p className="mt-0.5 text-xs text-muted-foreground">
            <span className="font-mono">{a.tool_name}</span> · requested {relativeTime(a.created_at)}
            {a.conversation_id && <> · <Link className="text-accent hover:underline" href={`/inbox?c=${a.conversation_id}`}>Open conversation</Link></>}
          </p>
          {why && <p className="mt-1 text-sm">Policy check: {why}</p>}
        </div>
        <Badge tone={a.risk_level === "high" ? "danger" : a.risk_level === "medium" ? "warning" : "neutral"}>{humanize(a.risk_level)} risk</Badge>
      </div>
      {a.status === "pending" ? (
        allowed ? (
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <Input aria-label="Decision note" placeholder="Note (required to reject)" className="h-8 max-w-sm" value={note} onChange={(e) => setNote(e.target.value)} />
            <Button size="sm" disabled={decide.isPending} onClick={() => decide.mutate("approve")}>Approve</Button>
            <Button size="sm" variant="secondary" disabled={decide.isPending || !note.trim()} onClick={() => decide.mutate("reject")}>Reject</Button>
          </div>
        ) : <p className="mt-2 text-xs text-muted-foreground">Needs someone with {a.required_permission}.</p>
      ) : (
        <p className="mt-2 text-xs text-muted-foreground">
          {humanize(a.status)} {a.decided_at && dateTime(a.decided_at)}{a.decided_by_id === user.id ? " by you" : ""}{a.decision_note ? ` · “${a.decision_note}”` : ""}
        </p>
      )}
    </li>
  );
}

export function ApprovalsView() {
  const qc = useQueryClient();
  const [tab, setTab] = useState<(typeof TABS)[number]>("pending");
  const q = useQuery({ queryKey: ["approvals", "queue", tab], queryFn: () => api<Approval[]>("/approvals", { query: { status: tab } }), placeholderData: keepPreviousData });
  useRealtime((e) => { if (e.event.startsWith("approval.")) qc.invalidateQueries({ queryKey: ["approvals"] }); });
  return (
    <>
      <PageHeader title="Approvals" description="Sensitive actions the AI or an agent requested. They run only after someone with the right permission approves. You can't approve your own request." />
      <div role="tablist" className="mb-4 inline-flex rounded-md border border-border bg-surface-muted p-0.5">
        {TABS.map((t) => (
          <button key={t} role="tab" aria-selected={tab === t} onClick={() => setTab(t)}
            className={cn("rounded px-3 py-1 text-sm font-medium", tab === t ? "bg-surface shadow-sm" : "text-muted-foreground hover:text-foreground")}>{humanize(t)}</button>
        ))}
      </div>
      <Card>
        {q.isPending ? <div className="space-y-3 p-4"><Skeleton className="h-20" /><Skeleton className="h-20" /></div> :
          q.isError ? <ErrorState error={q.error} onRetry={() => q.refetch()} /> :
            q.data.length === 0 ? <EmptyState icon={ShieldCheck} title={tab === "pending" ? "Nothing waiting for approval" : `No ${tab} requests`} /> : (
              <ul className="divide-y divide-border">{q.data.map((a) => <ApprovalCard key={a.id} a={a} />)}</ul>
            )}
      </Card>
    </>
  );
}
