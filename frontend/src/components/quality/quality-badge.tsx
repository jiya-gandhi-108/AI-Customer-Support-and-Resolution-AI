import { CheckCircle2, OctagonX, TriangleAlert } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import type { QualityOutcome } from "@/lib/types";

const META = {
  pass: { tone: "success", label: "Pass", Icon: CheckCircle2 },
  review: { tone: "warning", label: "Review", Icon: TriangleAlert },
  block: { tone: "danger", label: "Block", Icon: OctagonX },
} as const;

/** Status is never color alone: icon + label + score. */
export function QualityBadge({ outcome, score }: { outcome: QualityOutcome; score?: number | null }) {
  const m = META[outcome];
  return (
    <Badge tone={m.tone} className="gap-1">
      <m.Icon className="size-3" aria-hidden />
      {m.label}{score != null && <span className="tabular-nums"> · {Math.round(score * 100)}</span>}
    </Badge>
  );
}
