"use client";

import { AlertTriangle, BadgeCheck, CircleHelp, CornerDownRight, ShieldAlert } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { humanize } from "@/lib/format";
import type { MessageAnnotations } from "@/lib/types";

export function MessageAnnotationsView({ ann, normalized, original, onTrace }: {
  ann: MessageAnnotations | null; normalized: string | null; original: string; onTrace: (id: string) => void;
}) {
  if (!ann || !ann.execution_id) return null;
  const intents = ann.intents ?? [];
  const entities = (ann.entities ?? []).filter((e) => ["order_id", "subscription_id", "transaction_id", "amount", "email", "date"].includes(e.type));
  return (
    <div className="mt-1.5 space-y-1 text-[11px]">
      {normalized && normalized.trim().toLowerCase() !== original.trim().toLowerCase() && (
        <p className="flex items-start gap-1 text-muted-foreground" dir="auto">
          <CornerDownRight className="mt-0.5 size-3 shrink-0" /> Interpreted as: <span className="italic text-foreground">“{normalized}”</span>
        </p>
      )}
      <div className="flex flex-wrap items-center gap-1">
        {intents.slice(0, 3).map((i) => (
          <Badge key={i.label} tone="accent" className="text-[10px]" title={`score ${i.score.toFixed(2)}`}>{humanize(i.label)}</Badge>
        ))}
        {!intents.length && <Badge className="text-[10px]"><CircleHelp className="size-3" />Intent unclear</Badge>}
        {ann.is_follow_up && <Badge className="text-[10px]">Follow-up</Badge>}
        {entities.map((e) => (
          <Badge key={`${e.type}-${e.normalized}`} tone={e.verified ? "success" : "neutral"} className="text-[10px]" title={e.reason ?? undefined}>
            {e.verified ? <BadgeCheck className="size-3" /> : <AlertTriangle className="size-3" />}{e.normalized}{e.source === "pending_question" ? " (from reply)" : ""}
          </Badge>
        ))}
        {ann.sentiment && ann.sentiment !== "neutral" && (
          <Badge tone={ann.sentiment === "highly_frustrated" ? "danger" : ann.sentiment === "negative" ? "warning" : "success"} className="text-[10px]">{humanize(ann.sentiment)}</Badge>
        )}
        {!!ann.injection_signals?.length && <Badge tone="danger" className="text-[10px]"><ShieldAlert className="size-3" />Instruction override attempt</Badge>}
        <button type="button" className="ml-1 text-accent hover:underline" onClick={() => onTrace(ann.execution_id!)}>AI trace</button>
      </div>
    </div>
  );
}
