"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ShieldCheck } from "lucide-react";
import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useToast } from "@/components/ui/toast";
import { api, errorMessage } from "@/lib/api";
import { useSession } from "@/lib/auth";
import { useRealtime } from "@/lib/realtime";
import type { Approval } from "@/lib/types";

/** Pending approval requests for this conversation. The workspace-wide queue lives at /approvals. */
export function ApprovalsPanel({ conversationId }: { conversationId: string }) {
  const { can } = useSession();
  const qc = useQueryClient();
  const toast = useToast();
  const [note, setNote] = useState("");
  const q = useQuery({
    queryKey: ["approvals", conversationId],
    queryFn: () => api<Approval[]>("/approvals", { query: { conversation_id: conversationId } }),
    enabled: can("approvals:read"),
  });
  useRealtime((e) => { if (e.event.startsWith("approval.")) qc.invalidateQueries({ queryKey: ["approvals"] }); });
  const decide = useMutation({
    mutationFn: ({ id, action }: { id: string; action: "approve" | "reject" }) =>
      api(`/approvals/${id}/${action}`, { method: "POST", body: { note: note || null } }),
    onSuccess: (_d, v) => { setNote(""); qc.invalidateQueries({ queryKey: ["approvals"] }); qc.invalidateQueries({ queryKey: ["conversations"] }); toast.success(v.action === "approve" ? "Approved and done; the customer gets an update" : "Rejected; reply to explain the outcome"); qc.invalidateQueries({ queryKey: ["copilot"] }); },
    onError: (e) => toast.error(errorMessage(e)),
  });
  if (!q.data?.length) return null;
  return (
    <div className="space-y-2">
      {q.data.map((a) => (
        <div key={a.id} className="rounded-lg border border-amber-200 bg-warning-soft p-3 text-sm">
          <p className="flex items-center gap-1.5 text-xs font-semibold text-amber-800"><ShieldCheck className="size-3.5" />Approval needed · {a.risk_level} risk</p>
          <p className="mt-1 font-medium">{a.action_summary}</p>
          {typeof (a.evidence.eligibility as { explanation?: string } | undefined)?.explanation === "string" && (
            <p className="mt-0.5 text-xs text-muted-foreground">Policy: {(a.evidence.eligibility as { explanation: string }).explanation}</p>
          )}
          {can(a.required_permission) ? (
            <div className="mt-2 flex flex-wrap items-center gap-2">
              <Input aria-label="Decision note" placeholder="Note (required to reject)" className="h-8 max-w-xs bg-surface" value={note} onChange={(e) => setNote(e.target.value)} />
              <Button size="sm" disabled={decide.isPending} onClick={() => decide.mutate({ id: a.id, action: "approve" })}>Approve</Button>
              <Button size="sm" variant="secondary" disabled={decide.isPending || !note.trim()} onClick={() => decide.mutate({ id: a.id, action: "reject" })}>Reject</Button>
            </div>
          ) : <Badge className="mt-2">Needs someone with {a.required_permission}</Badge>}
        </div>
      ))}
    </div>
  );
}
