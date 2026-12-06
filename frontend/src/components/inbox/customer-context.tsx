"use client";

import { useQuery } from "@tanstack/react-query";
import { ExternalLink, Mail, Phone } from "lucide-react";
import Link from "next/link";
import { ActivityTimeline, CustomerTickets, OrdersList, SubscriptionsList } from "@/components/customers/customer-panels";
import { CustomerNotes } from "@/components/customers/customer-detail";
import { SentimentBadge } from "@/components/support/badges";
import { Avatar } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { api } from "@/lib/api";
import { humanize, languageName, money } from "@/lib/format";
import type { ConversationDetail, Customer, Page, Conversation } from "@/lib/types";

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="border-b border-border px-4 py-4">
      <h3 className="mb-2 text-xs font-semibold uppercase tracking-wider text-muted-foreground">{title}</h3>
      {children}
    </section>
  );
}

export function CustomerContext({ conversationId }: { conversationId: string }) {
  const conv = useQuery({ queryKey: ["conversations", "detail", conversationId], queryFn: () => api<ConversationDetail>(`/conversations/${conversationId}`) });
  const customerId = conv.data?.customer.id;
  const customer = useQuery({ queryKey: ["customer", customerId], queryFn: () => api<Customer>(`/customers/${customerId}`), enabled: !!customerId });
  const previous = useQuery({
    queryKey: ["conversations", "by-customer", customerId],
    queryFn: () => api<Page<Conversation>>("/conversations", { query: { folder: "all", customer_id: customerId, page_size: 10 } }),
    enabled: !!customerId,
  });

  if (!customer.data) return <div className="space-y-3 p-4"><Skeleton className="h-12" /><Skeleton className="h-24" /><Skeleton className="h-24" /></div>;
  const c = customer.data;
  const others = (previous.data?.items ?? []).filter((x) => x.id !== conversationId);

  return (
    <div className="h-full overflow-y-auto">
      <div className="border-b border-border px-4 py-4">
        <div className="flex items-center gap-3">
          <Avatar name={c.name} className="size-10" />
          <div className="min-w-0">
            <Link href={`/customers/${c.id}`} className="flex items-center gap-1 font-semibold hover:text-accent">
              <span className="truncate">{c.name}</span><ExternalLink className="size-3.5 shrink-0" />
            </Link>
            <div className="mt-0.5 flex flex-wrap gap-1">
              <Badge tone={c.status === "vip" ? "accent" : "neutral"}>{humanize(c.status)}</Badge>
              <SentimentBadge value={conv.data?.sentiment ?? null} />
            </div>
          </div>
        </div>
        <div className="mt-3 space-y-1 text-sm">
          {c.email && <p className="flex items-center gap-2 truncate text-muted-foreground"><Mail className="size-3.5" />{c.email}</p>}
          {c.phone && <p className="flex items-center gap-2 text-muted-foreground"><Phone className="size-3.5" />{c.phone}</p>}
        </div>
        <dl className="mt-3 grid grid-cols-3 gap-2 text-center">
          <div className="rounded-md bg-surface-muted py-2"><dt className="text-[11px] text-muted-foreground">Open</dt><dd className="text-sm font-semibold">{c.open_tickets}</dd></div>
          <div className="rounded-md bg-surface-muted py-2"><dt className="text-[11px] text-muted-foreground">Orders</dt><dd className="text-sm font-semibold">{c.total_orders}</dd></div>
          <div className="rounded-md bg-surface-muted py-2"><dt className="text-[11px] text-muted-foreground">LTV</dt><dd className="text-sm font-semibold">{money(c.lifetime_value)}</dd></div>
        </dl>
        <p className="mt-3 text-xs text-muted-foreground">Prefers {languageName(c.preferred_language)}</p>
      </div>
      <Section title="Customer summary">
        <p className="text-sm text-muted-foreground">{conv.data?.summary ?? c.ai_summary ?? "A summary appears after the AI reads this conversation."}</p>
      </Section>
      <Section title="Orders"><OrdersList customerId={c.id} compact /></Section>
      <Section title="Subscriptions"><SubscriptionsList customerId={c.id} /></Section>
      <Section title="Tickets"><CustomerTickets customerId={c.id} /></Section>
      <Section title="Previous conversations">
        {others.length ? (
          <ul className="space-y-1.5 text-sm">
            {others.map((o) => (
              <li key={o.id}><Link href={`/inbox?c=${o.id}`} className="block truncate rounded px-1 py-0.5 hover:bg-surface-muted">{o.subject ?? o.last_message_preview} <span className="text-xs text-muted-foreground">· {humanize(o.status)}</span></Link></li>
            ))}
          </ul>
        ) : <p className="text-sm text-muted-foreground">None.</p>}
      </Section>
      <Section title="Notes"><CustomerNotes customerId={c.id} /></Section>
      <Section title="Recent activity"><ActivityTimeline customerId={c.id} limit={8} /></Section>
    </div>
  );
}
