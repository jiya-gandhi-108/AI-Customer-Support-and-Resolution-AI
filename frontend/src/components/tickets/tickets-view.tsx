"use client";

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowDown, ArrowUp, Download, Plus, Search, Ticket as TicketIcon, X } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useMemo, useState } from "react";
import { NewTicketDialog } from "@/components/tickets/new-ticket-dialog";
import { PRIORITIES, PriorityBadge, TICKET_STATUSES, TicketStatusBadge } from "@/components/support/badges";
import { Avatar } from "@/components/ui/avatar";
import { SLABadge } from "@/components/sla/sla-badge";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Checkbox, Input, Select } from "@/components/ui/input";
import { Pagination } from "@/components/ui/pagination";
import { TableSkeleton } from "@/components/ui/skeleton";
import { useToast } from "@/components/ui/toast";
import { api, downloadFile, errorMessage, type Query } from "@/lib/api";
import { useSession } from "@/lib/auth";
import { humanize, relativeTime } from "@/lib/format";
import { useAssignableAgents } from "@/lib/queries";
import { useRealtime } from "@/lib/realtime";
import type { Page, Ticket } from "@/lib/types";
import { cn } from "@/lib/utils";

const PAGE_SIZE = 25;
type SortField = "number" | "priority" | "created_at";

function SortIcon({ field, sort }: { field: SortField; sort: string }) {
  if (sort.replace("-", "") !== field) return null;
  return sort.startsWith("-") ? <ArrowDown className="size-3" /> : <ArrowUp className="size-3" />;
}

export function TicketsView() {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const qc = useQueryClient();
  const toast = useToast();
  const { can } = useSession();
  const { agents } = useAssignableAgents();
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [creating, setCreating] = useState(false);
  const [search, setSearch] = useState(params.get("q") ?? "");

  const filters = {
    q: params.get("q") ?? "",
    status: params.get("status") ?? "",
    priority: params.get("priority") ?? "",
    category: params.get("category") ?? "",
    assigned: params.get("assigned") ?? "",
    date_from: params.get("date_from") ?? "",
    date_to: params.get("date_to") ?? "",
    sort: params.get("sort") ?? "-created_at",
    page: Number(params.get("page") ?? 1),
  };
  const setParam = (updates: Record<string, string | number | null>) => {
    const next = new URLSearchParams(params.toString());
    for (const [k, v] of Object.entries(updates)) {
      if (v === null || v === "") next.delete(k);
      else next.set(k, String(v));
    }
    if (!("page" in updates)) next.delete("page");
    setSelected(new Set());
    router.replace(`${pathname}?${next.toString()}`, { scroll: false });
  };

  const query: Query = {
    q: filters.q, status: filters.status ? [filters.status] : undefined,
    priority: filters.priority ? [filters.priority] : undefined, category: filters.category ? [filters.category] : undefined,
    assigned: filters.assigned, date_from: filters.date_from, date_to: filters.date_to, sort: filters.sort,
    page: filters.page, page_size: PAGE_SIZE,
  };
  const tickets = useQuery({
    queryKey: ["tickets", query],
    queryFn: () => api<Page<Ticket>>("/tickets", { query }),
    placeholderData: keepPreviousData,
  });
  const categories = useQuery({ queryKey: ["ticket-categories"], queryFn: () => api<string[]>("/tickets/categories") });

  useRealtime((e) => {
    if (e.event.startsWith("ticket.")) qc.invalidateQueries({ queryKey: ["tickets"] });
  });

  const bulk = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      api<{ updated: number }>("/tickets/bulk", { method: "POST", body: { ticket_ids: [...selected], ...body } }),
    onSuccess: (r) => {
      toast.success(`Updated ${r.updated} ticket${r.updated === 1 ? "" : "s"}`);
      setSelected(new Set());
      qc.invalidateQueries({ queryKey: ["tickets"] });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const items = useMemo(() => tickets.data?.items ?? [], [tickets.data]);
  const allSelected = items.length > 0 && items.every((t) => selected.has(t.id));
  const hasFilters = !!(filters.q || filters.status || filters.priority || filters.category || filters.assigned || filters.date_from || filters.date_to);

  const sortBy = (field: SortField) => {
    const current = filters.sort.replace("-", "");
    const desc = filters.sort.startsWith("-");
    setParam({ sort: current === field && !desc ? `-${field}` : field });
  };

  return (
    <>
      <div className="mb-6 flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Tickets</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            {tickets.data ? `${tickets.data.total} ticket${tickets.data.total === 1 ? "" : "s"}` : "Loading…"}
            {hasFilters ? " matching filters" : ""}
          </p>
        </div>
        <div className="flex gap-2">
          {can("analytics:export") && (
            <Button variant="secondary" onClick={() => downloadFile("/tickets/export.csv", { ...query, page: undefined, page_size: undefined }, "tickets.csv").catch((e) => toast.error(errorMessage(e)))}>
              <Download /> Export CSV
            </Button>
          )}
          {can("tickets:write") && (
            <Button onClick={() => setCreating(true)}>
              <Plus /> New ticket
            </Button>
          )}
        </div>
      </div>

      <Card>
        <div className="flex flex-wrap items-center gap-2 border-b border-border p-3">
          <form className="relative min-w-56 flex-1" onSubmit={(e) => { e.preventDefault(); setParam({ q: search }); }}>
            <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
            <Input aria-label="Search tickets" placeholder="Search subject, customer or #number" className="pl-9" value={search}
              onChange={(e) => setSearch(e.target.value)} onBlur={() => search !== filters.q && setParam({ q: search })} />
          </form>
          <Select aria-label="Status" className="w-44" value={filters.status} onChange={(e) => setParam({ status: e.target.value })}>
            <option value="">All statuses</option>
            {TICKET_STATUSES.map((s) => <option key={s} value={s}>{humanize(s)}</option>)}
          </Select>
          <Select aria-label="Priority" className="w-36" value={filters.priority} onChange={(e) => setParam({ priority: e.target.value })}>
            <option value="">All priorities</option>
            {PRIORITIES.map((p) => <option key={p} value={p}>{humanize(p)}</option>)}
          </Select>
          <Select aria-label="Category" className="w-40" value={filters.category} onChange={(e) => setParam({ category: e.target.value })}>
            <option value="">All categories</option>
            {categories.data?.map((c) => <option key={c} value={c}>{humanize(c)}</option>)}
          </Select>
          <Select aria-label="Assignee" className="w-40" value={filters.assigned} onChange={(e) => setParam({ assigned: e.target.value })}>
            <option value="">Anyone</option>
            <option value="me">Assigned to me</option>
            <option value="unassigned">Unassigned</option>
            {agents.map((a) => <option key={a.user_id} value={a.user_id!}>{a.full_name}</option>)}
          </Select>
          <Input type="date" aria-label="Created from" className="w-38" value={filters.date_from} onChange={(e) => setParam({ date_from: e.target.value })} />
          <Input type="date" aria-label="Created to" className="w-38" value={filters.date_to} onChange={(e) => setParam({ date_to: e.target.value })} />
          {hasFilters && (
            <Button variant="ghost" size="sm" onClick={() => { setSearch(""); router.replace(pathname); }}>
              <X /> Clear
            </Button>
          )}
        </div>

        {selected.size > 0 && (
          <div className="flex flex-wrap items-center gap-2 border-b border-border bg-accent-soft px-3 py-2 text-sm">
            <span className="font-medium text-accent">{selected.size} selected</span>
            {can("tickets:bulk") ? (
              <>
                <Select aria-label="Bulk assign" className="h-8 w-44" value="" disabled={bulk.isPending}
                  onChange={(e) => e.target.value && bulk.mutate({ assigned_agent_id: e.target.value === "none" ? null : e.target.value })}>
                  <option value="">Assign to…</option>
                  <option value="none">Unassign</option>
                  {agents.map((a) => <option key={a.user_id} value={a.user_id!}>{a.full_name}</option>)}
                </Select>
                <Select aria-label="Bulk status" className="h-8 w-44" value="" disabled={bulk.isPending}
                  onChange={(e) => e.target.value && bulk.mutate({ status: e.target.value })}>
                  <option value="">Set status…</option>
                  {TICKET_STATUSES.filter((s) => s !== "new").map((s) => <option key={s} value={s}>{humanize(s)}</option>)}
                </Select>
                <Select aria-label="Bulk priority" className="h-8 w-40" value="" disabled={bulk.isPending}
                  onChange={(e) => e.target.value && bulk.mutate({ priority: e.target.value })}>
                  <option value="">Set priority…</option>
                  {PRIORITIES.map((p) => <option key={p} value={p}>{humanize(p)}</option>)}
                </Select>
              </>
            ) : (
              <span className="text-muted-foreground">Bulk actions need a manager role.</span>
            )}
            <Button variant="ghost" size="sm" className="ml-auto" onClick={() => setSelected(new Set())}>Clear selection</Button>
          </div>
        )}

        {tickets.isPending ? (
          <TableSkeleton />
        ) : tickets.isError ? (
          <ErrorState error={tickets.error} onRetry={() => tickets.refetch()} />
        ) : items.length === 0 ? (
          <EmptyState icon={TicketIcon} title={hasFilters ? "No tickets match these filters" : "No tickets yet"}
            description={hasFilters ? "Try removing a filter." : "Tickets are created from conversations or manually."}
            action={can("tickets:write") && !hasFilters ? <Button onClick={() => setCreating(true)}><Plus /> New ticket</Button> : undefined} />
        ) : (
          <div className="overflow-x-auto">
            <table className={cn("w-full text-sm", tickets.isFetching && "opacity-70")}>
              <thead className="border-b border-border bg-surface-muted/60 text-left text-xs font-medium text-muted-foreground">
                <tr>
                  <th className="w-10 px-3 py-2.5">
                    <Checkbox aria-label="Select all" checked={allSelected}
                      onChange={() => setSelected(allSelected ? new Set() : new Set(items.map((t) => t.id)))} />
                  </th>
                  <th className="px-3 py-2.5"><button className="inline-flex items-center gap-1" onClick={() => sortBy("number")}>Ticket <SortIcon field="number" sort={filters.sort} /></button></th>
                  <th className="px-3 py-2.5">Customer</th>
                  <th className="px-3 py-2.5">Status</th>
                  <th className="px-3 py-2.5"><button className="inline-flex items-center gap-1" onClick={() => sortBy("priority")}>Priority <SortIcon field="priority" sort={filters.sort} /></button></th>
                  <th className="px-3 py-2.5">Assignee</th>
                  <th className="px-3 py-2.5"><button className="inline-flex items-center gap-1" onClick={() => sortBy("created_at")}>Created <SortIcon field="created_at" sort={filters.sort} /></button></th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {items.map((t) => (
                  <tr key={t.id} className={cn("hover:bg-surface-muted/50", selected.has(t.id) && "bg-accent-soft/40")}>
                    <td className="px-3 py-2.5">
                      <Checkbox aria-label={`Select ticket ${t.number}`} checked={selected.has(t.id)}
                        onChange={() => setSelected((s) => { const n = new Set(s); if (n.has(t.id)) n.delete(t.id); else n.add(t.id); return n; })} />
                    </td>
                    <td className="max-w-md px-3 py-2.5">
                      <Link href={`/tickets/${t.id}`} className="group block">
                        <span className="mr-2 font-mono text-xs text-muted-foreground">#{t.number}</span>
                        <span className="font-medium text-foreground group-hover:text-accent">{t.subject}</span>
                        <div className="mt-0.5 flex flex-wrap gap-1">
                          {t.category && <Badge>{humanize(t.category)}</Badge>}
                          {(t.sla_status === "breached" || t.sla_status === "at_risk") && <SLABadge status={t.sla_status} />}
                          {t.ai_handling_status !== "not_handled" && <Badge tone="accent">AI: {humanize(t.ai_handling_status)}</Badge>}
                        </div>
                      </Link>
                    </td>
                    <td className="px-3 py-2.5">
                      {t.customer ? <Link href={`/customers/${t.customer.id}`} className="hover:text-accent">{t.customer.name}</Link> : "—"}
                    </td>
                    <td className="px-3 py-2.5"><TicketStatusBadge value={t.status} /></td>
                    <td className="px-3 py-2.5"><PriorityBadge value={t.priority} /></td>
                    <td className="px-3 py-2.5">
                      {t.assigned_agent ? (
                        <span className="inline-flex items-center gap-2"><Avatar name={t.assigned_agent.full_name} className="size-6 text-[10px]" />{t.assigned_agent.full_name}</span>
                      ) : <span className="text-muted-foreground">Unassigned</span>}
                    </td>
                    <td className="whitespace-nowrap px-3 py-2.5 text-muted-foreground" title={t.created_at}>{relativeTime(t.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {tickets.data && tickets.data.total > 0 && (
          <Pagination page={filters.page} pageSize={PAGE_SIZE} total={tickets.data.total} onPage={(p) => setParam({ page: p })} />
        )}
      </Card>
      <NewTicketDialog open={creating} onOpenChange={setCreating} onCreated={(t) => router.push(`/tickets/${t.id}`)} />
    </>
  );
}
