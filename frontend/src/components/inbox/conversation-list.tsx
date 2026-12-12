"use client";

import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { Bot, Filter, Inbox, Search, X } from "lucide-react";
import { useEffect, useState } from "react";
import { CONVERSATION_STATUSES, PRIORITIES, PriorityBadge } from "@/components/support/badges";
import { Avatar } from "@/components/ui/avatar";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Input, Select } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { api } from "@/lib/api";
import { humanize, relativeTime } from "@/lib/format";
import { useAssignableAgents } from "@/lib/queries";
import type { Conversation, Page } from "@/lib/types";
import { cn } from "@/lib/utils";

export const FOLDERS = [
  ["all", "All"], ["unassigned", "Unassigned"], ["mine", "Assigned to me"], ["ai", "AI handled"],
  ["waiting_customer", "Waiting for customer"], ["waiting_agent", "Waiting for agent"], ["escalated", "Escalated"],
  ["resolved", "Resolved"], ["archived", "Archived"],
] as const;
export type Folder = (typeof FOLDERS)[number][0];

export type ListFilters = {
  q: string; status: string; priority: string; sentiment: string; mode: string; assigned: string; category: string;
  date_from: string; date_to: string;
};
export const EMPTY_FILTERS: ListFilters = {
  q: "", status: "", priority: "", sentiment: "", mode: "", assigned: "", category: "", date_from: "", date_to: "",
};

export function ConversationList({ folder, onFolder, selectedId, onSelect, filters, onFilters }: {
  folder: Folder; onFolder: (f: Folder) => void; selectedId: string | null; onSelect: (id: string) => void;
  filters: ListFilters; onFilters: (f: ListFilters) => void;
}) {
  const [showFilters, setShowFilters] = useState(false);
  const [search, setSearch] = useState(filters.q);
  useEffect(() => {
    if (search === filters.q) return;
    const t = setTimeout(() => onFilters({ ...filters, q: search }), 400); // search as you type
    return () => clearTimeout(t);
  }, [search, filters, onFilters]);
  const { agents } = useAssignableAgents();
  const counts = useQuery({ queryKey: ["conversations", "counts"], queryFn: () => api<Record<string, number>>("/conversations/counts") });
  const query = {
    folder, q: filters.q, status: filters.status ? [filters.status] : undefined,
    priority: filters.priority ? [filters.priority] : undefined, sentiment: filters.sentiment ? [filters.sentiment] : undefined,
    mode: filters.mode ? [filters.mode] : undefined, assigned: filters.assigned,
    category: filters.category ? [filters.category] : undefined, date_from: filters.date_from, date_to: filters.date_to,
  };
  const list = useInfiniteQuery({
    queryKey: ["conversations", "list", query],
    queryFn: ({ pageParam }) => api<Page<Conversation>>("/conversations", { query: { ...query, page: pageParam, page_size: 30 } }),
    initialPageParam: 1,
    getNextPageParam: (last) => (last.page * last.page_size < last.total ? last.page + 1 : undefined),
  });
  const items = list.data?.pages.flatMap((p) => p.items) ?? [];
  const activeFilters = Object.entries(filters).filter(([k, v]) => k !== "q" && v).length;
  const set = (k: keyof ListFilters) => (e: React.ChangeEvent<HTMLSelectElement | HTMLInputElement>) => onFilters({ ...filters, [k]: e.target.value });

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="space-y-2 border-b border-border p-3">
        <Select aria-label="Folder" value={folder} onChange={(e) => onFolder(e.target.value as Folder)}>
          {FOLDERS.map(([key, label]) => (
            <option key={key} value={key}>{label}{counts.data ? ` (${counts.data[key] ?? 0})` : ""}</option>
          ))}
        </Select>
        <div className="flex gap-2">
          <form className="relative flex-1" onSubmit={(e) => { e.preventDefault(); onFilters({ ...filters, q: search }); }}>
            <Search className="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
            <Input aria-label="Search conversations" placeholder="Search" className="h-8 pl-8" value={search}
              onChange={(e) => setSearch(e.target.value)} onBlur={() => search !== filters.q && onFilters({ ...filters, q: search })} />
          </form>
          <Button variant={activeFilters ? "primary" : "secondary"} size="sm" aria-label="Filters" aria-expanded={showFilters}
            onClick={() => setShowFilters((s) => !s)}>
            <Filter />{activeFilters ? activeFilters : null}
          </Button>
        </div>
        {showFilters && (
          <div className="grid grid-cols-2 gap-2 pt-1">
            <Select aria-label="Status" className="h-8 text-xs" value={filters.status} onChange={set("status")}>
              <option value="">Any status</option>
              {CONVERSATION_STATUSES.map((s) => <option key={s} value={s}>{humanize(s)}</option>)}
            </Select>
            <Select aria-label="Priority" className="h-8 text-xs" value={filters.priority} onChange={set("priority")}>
              <option value="">Any priority</option>
              {PRIORITIES.map((p) => <option key={p} value={p}>{humanize(p)}</option>)}
            </Select>
            <Select aria-label="Sentiment" className="h-8 text-xs" value={filters.sentiment} onChange={set("sentiment")}>
              <option value="">Any sentiment</option>
              {["positive", "neutral", "negative", "highly_frustrated"].map((s) => <option key={s} value={s}>{humanize(s)}</option>)}
            </Select>
            <Select aria-label="Handling" className="h-8 text-xs" value={filters.mode} onChange={set("mode")}>
              <option value="">AI or human</option>
              <option value="ai">AI</option><option value="copilot">Copilot</option><option value="human">Human</option>
            </Select>
            <Select aria-label="Assigned agent" className="col-span-2 h-8 text-xs" value={filters.assigned} onChange={set("assigned")}>
              <option value="">Any agent</option>
              <option value="unassigned">Unassigned</option>
              {agents.map((a) => <option key={a.user_id} value={a.user_id!}>{a.full_name}</option>)}
            </Select>
            <Input aria-label="Category" placeholder="Category" className="col-span-2 h-8 text-xs" value={filters.category} onChange={set("category")} />
            <Input type="date" aria-label="From" className="h-8 text-xs" value={filters.date_from} onChange={set("date_from")} />
            <Input type="date" aria-label="To" className="h-8 text-xs" value={filters.date_to} onChange={set("date_to")} />
            {activeFilters > 0 && (
              <Button variant="ghost" size="sm" className="col-span-2" onClick={() => onFilters({ ...EMPTY_FILTERS, q: filters.q })}>
                <X /> Clear filters
              </Button>
            )}
          </div>
        )}
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto">
        {list.isPending ? (
          <div className="space-y-3 p-3">{Array.from({ length: 6 }).map((_, i) => <Skeleton key={i} className="h-16" />)}</div>
        ) : list.isError ? (
          <ErrorState error={list.error} onRetry={() => list.refetch()} />
        ) : items.length === 0 ? (
          <EmptyState icon={Inbox} title="Nothing here" description="No conversations in this view." />
        ) : (
          <ul>
            {items.map((c) => (
              <li key={c.id}>
                <button type="button" onClick={() => onSelect(c.id)} aria-current={c.id === selectedId}
                  className={cn("flex w-full gap-3 border-b border-border px-3 py-3 text-left hover:bg-surface-muted",
                    c.id === selectedId && "bg-accent-soft hover:bg-accent-soft")}>
                  <Avatar name={c.customer.name} />
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center justify-between gap-2">
                      <span className={cn("truncate text-sm", c.unread_count ? "font-semibold" : "font-medium")}>{c.customer.name}</span>
                      <span className="shrink-0 text-[11px] text-muted-foreground">{relativeTime(c.last_message_at)}</span>
                    </div>
                    <p className={cn("mt-0.5 truncate text-xs", c.unread_count ? "text-foreground" : "text-muted-foreground")} dir="auto">
                      {c.last_message_sender === "agent" ? "You: " : c.last_message_sender === "ai" ? "AI: " : ""}{c.last_message_preview ?? c.subject}
                    </p>
                    <div className="mt-1.5 flex items-center gap-1.5">
                      {c.priority !== "normal" && <PriorityBadge value={c.priority} />}
                      <span className="whitespace-nowrap text-[11px] text-muted-foreground">{humanize(c.status)}</span>
                      {c.handling_mode === "ai" && <Bot className="size-3.5 text-accent" aria-label="AI handled" />}
                      {c.channel !== "dashboard" && <span className="whitespace-nowrap text-[11px] text-muted-foreground">· {humanize(c.channel)}</span>}
                      {c.is_test && <span className="rounded bg-accent-soft px-1 text-[10px] font-medium text-accent">Test</span>}
                      <span className="ml-auto truncate text-[11px] text-muted-foreground">{c.assigned_agent?.full_name ?? "Unassigned"}</span>
                      {c.unread_count > 0 && <span className="size-2 shrink-0 rounded-full bg-accent" aria-label="Unread" />}
                    </div>
                  </div>
                </button>
              </li>
            ))}
            {list.hasNextPage && (
              <li className="p-3">
                <Button variant="secondary" size="sm" className="w-full" onClick={() => list.fetchNextPage()} disabled={list.isFetchingNextPage}>
                  {list.isFetchingNextPage ? "Loading…" : "Load more"}
                </Button>
              </li>
            )}
          </ul>
        )}
      </div>
    </div>
  );
}
