"use client";

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Search, UsersRound } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useState } from "react";
import { Avatar } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Dialog, DialogContent, DialogFooter } from "@/components/ui/dialog";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Field, Input, Select } from "@/components/ui/input";
import { Pagination } from "@/components/ui/pagination";
import { TableSkeleton } from "@/components/ui/skeleton";
import { useToast } from "@/components/ui/toast";
import { api, ApiError, errorMessage } from "@/lib/api";
import { useSession } from "@/lib/auth";
import { humanize, languageName, money, relativeTime } from "@/lib/format";
import type { Customer, Page } from "@/lib/types";
import { cn } from "@/lib/utils";

const PAGE_SIZE = 25;

function NewCustomerDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const qc = useQueryClient();
  const toast = useToast();
  const router = useRouter();
  const [form, setForm] = useState({ name: "", email: "", phone: "" });
  const [errors, setErrors] = useState<Record<string, string>>({});
  const create = useMutation({
    mutationFn: () => api<Customer>("/customers", { method: "POST", body: { name: form.name, email: form.email || null, phone: form.phone || null } }),
    onSuccess: (c) => {
      qc.invalidateQueries({ queryKey: ["customers"] });
      toast.success(`Added ${c.name}`);
      onOpenChange(false);
      setForm({ name: "", email: "", phone: "" });
      router.push(`/customers/${c.id}`);
    },
    onError: (e) => {
      if (e instanceof ApiError && e.fields?.length) setErrors(Object.fromEntries(e.fields.map((f) => [f.field, f.message])));
      else toast.error(errorMessage(e));
    },
  });
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent title="Add customer">
        <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); setErrors({}); create.mutate(); }}>
          <Field label="Name" htmlFor="nc-name" error={errors.name}><Input id="nc-name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></Field>
          <Field label="Email" htmlFor="nc-email" error={errors.email}><Input id="nc-email" type="email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} /></Field>
          <Field label="Phone" htmlFor="nc-phone" error={errors.phone}><Input id="nc-phone" value={form.phone} onChange={(e) => setForm({ ...form, phone: e.target.value })} /></Field>
          <DialogFooter>
            <Button type="button" variant="secondary" onClick={() => onOpenChange(false)}>Cancel</Button>
            <Button type="submit" disabled={!form.name.trim() || create.isPending}>{create.isPending ? "Adding…" : "Add customer"}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

export function CustomersView() {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const { can } = useSession();
  const [search, setSearch] = useState(params.get("q") ?? "");
  const [creating, setCreating] = useState(false);
  const f = {
    q: params.get("q") ?? "", status: params.get("status") ?? "", tag: params.get("tag") ?? "",
    sort: params.get("sort") ?? "-last_interaction_at", page: Number(params.get("page") ?? 1),
  };
  const setParam = (u: Record<string, string | number>) => {
    const next = new URLSearchParams(params.toString());
    Object.entries(u).forEach(([k, v]) => (v === "" ? next.delete(k) : next.set(k, String(v))));
    if (!("page" in u)) next.delete("page");
    router.replace(`${pathname}?${next}`, { scroll: false });
  };
  const customers = useQuery({
    queryKey: ["customers", f],
    queryFn: () => api<Page<Customer>>("/customers", { query: { ...f, page_size: PAGE_SIZE } }),
    placeholderData: keepPreviousData,
  });
  const items = customers.data?.items ?? [];
  const filtered = !!(f.q || f.status || f.tag);

  return (
    <>
      <div className="mb-6 flex items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Customers</h1>
          <p className="mt-1 text-sm text-muted-foreground">{customers.data ? `${customers.data.total} customers` : "Loading…"}</p>
        </div>
        {can("customers:write") && <Button onClick={() => setCreating(true)}><Plus /> Add customer</Button>}
      </div>
      <Card>
        <div className="flex flex-wrap gap-2 border-b border-border p-3">
          <form className="relative min-w-56 flex-1" onSubmit={(e) => { e.preventDefault(); setParam({ q: search }); }}>
            <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
            <Input aria-label="Search customers" placeholder="Search name, email, phone or ID" className="pl-9" value={search}
              onChange={(e) => setSearch(e.target.value)} onBlur={() => search !== f.q && setParam({ q: search })} />
          </form>
          <Select aria-label="Status" className="w-36" value={f.status} onChange={(e) => setParam({ status: e.target.value })}>
            <option value="">All statuses</option>
            {["active", "vip", "inactive", "blocked"].map((s) => <option key={s} value={s}>{humanize(s)}</option>)}
          </Select>
          <Input aria-label="Tag" placeholder="Tag" className="w-32" defaultValue={f.tag}
            onKeyDown={(e) => e.key === "Enter" && setParam({ tag: (e.target as HTMLInputElement).value.trim() })} />
          <Select aria-label="Sort" className="w-48" value={f.sort} onChange={(e) => setParam({ sort: e.target.value })}>
            <option value="-last_interaction_at">Recent activity</option>
            <option value="name">Name A–Z</option>
            <option value="-created_at">Newest</option>
            <option value="created_at">Oldest</option>
          </Select>
        </div>
        {customers.isPending ? <TableSkeleton /> : customers.isError ? <ErrorState error={customers.error} onRetry={() => customers.refetch()} /> :
          items.length === 0 ? (
            <EmptyState icon={UsersRound} title={filtered ? "No customers match" : "No customers yet"}
              description={filtered ? "Try a different search." : "Customers appear when they contact you, or add one manually."} />
          ) : (
            <div className="overflow-x-auto">
              <table className={cn("w-full text-sm", customers.isFetching && "opacity-70")}>
                <thead className="border-b border-border bg-surface-muted/60 text-left text-xs font-medium text-muted-foreground">
                  <tr><th className="px-4 py-2.5">Customer</th><th className="px-4 py-2.5">Status</th><th className="px-4 py-2.5">Language</th>
                    <th className="px-4 py-2.5 text-right">Open tickets</th><th className="px-4 py-2.5 text-right">Orders</th>
                    <th className="px-4 py-2.5 text-right">Lifetime value</th><th className="px-4 py-2.5">Last interaction</th></tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {items.map((c) => (
                    <tr key={c.id} className="hover:bg-surface-muted/50">
                      <td className="px-4 py-2.5">
                        <Link href={`/customers/${c.id}`} className="flex items-center gap-3 hover:text-accent">
                          <Avatar name={c.name} />
                          <div className="min-w-0"><p className="truncate font-medium">{c.name}</p><p className="truncate text-xs text-muted-foreground">{c.email ?? c.phone ?? "—"}</p></div>
                        </Link>
                      </td>
                      <td className="px-4 py-2.5"><div className="flex flex-wrap gap-1"><Badge tone={c.status === "vip" ? "accent" : c.status === "blocked" ? "danger" : "neutral"}>{humanize(c.status)}</Badge>{c.tags.filter((t) => t !== "vip").map((t) => <Badge key={t}>{t}</Badge>)}</div></td>
                      <td className="px-4 py-2.5 text-muted-foreground">{languageName(c.preferred_language)}</td>
                      <td className="px-4 py-2.5 text-right tabular-nums">{c.open_tickets}</td>
                      <td className="px-4 py-2.5 text-right tabular-nums">{c.total_orders}</td>
                      <td className="px-4 py-2.5 text-right tabular-nums">{money(c.lifetime_value)}</td>
                      <td className="px-4 py-2.5 text-muted-foreground">{relativeTime(c.last_interaction_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        {customers.data && customers.data.total > 0 && <Pagination page={f.page} pageSize={PAGE_SIZE} total={customers.data.total} onPage={(p) => setParam({ page: p })} />}
      </Card>
      <NewCustomerDialog open={creating} onOpenChange={setCreating} />
    </>
  );
}
