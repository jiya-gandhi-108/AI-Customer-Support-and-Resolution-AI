"use client";

import { useQuery } from "@tanstack/react-query";
import { CreditCard, Package } from "lucide-react";
import Link from "next/link";
import { PriorityBadge, TicketStatusBadge } from "@/components/support/badges";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { api } from "@/lib/api";
import { dateTime, humanize, money, relativeTime } from "@/lib/format";
import type { ActivityItem, Order, Page, Subscription, Ticket } from "@/lib/types";

const ORDER_TONE: Record<string, "success" | "warning" | "danger" | "neutral" | "accent"> = {
  delivered: "success", delayed: "warning", lost: "danger", refunded: "neutral", in_transit: "accent", shipped: "accent",
};

export function OrdersList({ customerId, compact }: { customerId: string; compact?: boolean }) {
  const q = useQuery({ queryKey: ["customer", customerId, "orders"], queryFn: () => api<Order[]>(`/customers/${customerId}/orders`) });
  if (q.isPending) return <Skeleton className="h-16" />;
  if (!q.data?.length) return <p className="text-sm text-muted-foreground">No orders.</p>;
  return (
    <ul className="space-y-2">
      {q.data.slice(0, compact ? 4 : undefined).map((o) => (
        <li key={o.id} className="rounded-md border border-border p-2.5 text-sm">
          <div className="flex items-center justify-between gap-2">
            <span className="flex items-center gap-1.5 font-mono text-xs font-medium"><Package className="size-3.5 text-muted-foreground" />{o.order_number}</span>
            <Badge tone={ORDER_TONE[o.status] ?? "neutral"}>{humanize(o.status)}</Badge>
          </div>
          <p className="mt-1 truncate text-xs text-muted-foreground">{o.line_items.map((li) => `${li.quantity}× ${li.name}`).join(", ")}</p>
          <div className="mt-1 flex justify-between text-xs text-muted-foreground">
            <span>{relativeTime(o.placed_at)}{o.carrier ? ` · ${o.carrier} ${o.tracking_number ?? ""}` : ""}</span>
            <span className="font-medium text-foreground">{money(o.total_amount, o.currency)}</span>
          </div>
        </li>
      ))}
    </ul>
  );
}

export function SubscriptionsList({ customerId }: { customerId: string }) {
  const q = useQuery({ queryKey: ["customer", customerId, "subs"], queryFn: () => api<Subscription[]>(`/customers/${customerId}/subscriptions`) });
  if (q.isPending) return <Skeleton className="h-10" />;
  if (!q.data?.length) return <p className="text-sm text-muted-foreground">No subscriptions.</p>;
  return (
    <ul className="space-y-2">
      {q.data.map((s) => (
        <li key={s.id} className="flex items-center justify-between rounded-md border border-border p-2.5 text-sm">
          <span className="flex items-center gap-2"><CreditCard className="size-3.5 text-muted-foreground" />{s.plan_name}
            <span className="text-xs text-muted-foreground">{money(s.amount, s.currency)}/{s.billing_interval}</span></span>
          <Badge tone={s.status === "active" ? "success" : "neutral"}>{humanize(s.status)}</Badge>
        </li>
      ))}
    </ul>
  );
}

export function CustomerTickets({ customerId, excludeId }: { customerId: string; excludeId?: string }) {
  const q = useQuery({
    queryKey: ["tickets", { customer_id: customerId, include_merged: false, page_size: 20 }],
    queryFn: () => api<Page<Ticket>>("/tickets", { query: { customer_id: customerId, page_size: 20 } }),
  });
  if (q.isPending) return <Skeleton className="h-16" />;
  const items = (q.data?.items ?? []).filter((t) => t.id !== excludeId);
  if (!items.length) return <p className="text-sm text-muted-foreground">No other tickets.</p>;
  return (
    <ul className="space-y-1.5">
      {items.map((t) => (
        <li key={t.id}>
          <Link href={`/tickets/${t.id}`} className="flex items-center justify-between gap-2 rounded-md px-1 py-1 text-sm hover:bg-surface-muted">
            <span className="min-w-0 truncate"><span className="mr-1.5 font-mono text-xs text-muted-foreground">#{t.number}</span>{t.subject}</span>
            <span className="flex shrink-0 gap-1"><PriorityBadge value={t.priority} /><TicketStatusBadge value={t.status} /></span>
          </Link>
        </li>
      ))}
    </ul>
  );
}

export function ActivityTimeline({ customerId, limit = 50 }: { customerId: string; limit?: number }) {
  const q = useQuery({ queryKey: ["customer", customerId, "activity", limit], queryFn: () => api<ActivityItem[]>(`/customers/${customerId}/activity`, { query: { limit } }) });
  if (q.isPending) return <Skeleton className="h-24" />;
  if (!q.data?.length) return <p className="text-sm text-muted-foreground">No activity yet.</p>;
  return (
    <ol className="relative space-y-3 border-l border-border pl-4">
      {q.data.map((a, i) => (
        <li key={`${a.ref_id}-${i}`} className="text-sm">
          <span className="absolute -left-[4.5px] mt-1.5 size-2 rounded-full bg-border-strong" />
          <p>{a.title}</p>
          <p className="text-xs text-muted-foreground">{humanize(a.kind)} · {dateTime(a.at)}</p>
        </li>
      ))}
    </ol>
  );
}
