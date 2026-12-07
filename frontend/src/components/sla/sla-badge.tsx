import { CheckCircle2, CircleDot, OctagonX, PauseCircle, TriangleAlert } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import type { SLAStatus } from "@/lib/types";

const META: Record<string, { tone: "success" | "warning" | "danger" | "neutral" | "accent"; label: string; Icon: React.ElementType }> = {
  on_track: { tone: "success", label: "On track", Icon: CircleDot },
  at_risk: { tone: "warning", label: "At risk", Icon: TriangleAlert },
  breached: { tone: "danger", label: "Breached", Icon: OctagonX },
  paused: { tone: "neutral", label: "Paused", Icon: PauseCircle },
  met: { tone: "success", label: "Met", Icon: CheckCircle2 },
};

export function SLABadge({ status }: { status: SLAStatus | string | null }) {
  const m = status ? META[status] : null;
  if (!m) return <span className="text-muted-foreground">—</span>;
  return <Badge tone={m.tone} className="gap-1"><m.Icon className="size-3" aria-hidden />{m.label}</Badge>;
}

export function fmtMinutes(min: number | null | undefined): string {
  if (min == null) return "—";
  const neg = min < 0;
  let m = Math.round(Math.abs(min));
  const d = Math.floor(m / 1440); m -= d * 1440;
  const h = Math.floor(m / 60); m -= h * 60;
  const s = d ? `${d}d ${h}h` : h ? `${h}h ${m}m` : `${m}m`;
  return neg ? `${s} over` : s;
}
