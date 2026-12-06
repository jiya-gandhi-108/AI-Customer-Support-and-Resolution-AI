"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, Mail, Phone, Plus } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { ActivityTimeline, CustomerTickets, OrdersList, SubscriptionsList } from "@/components/customers/customer-panels";
import { NewTicketDialog } from "@/components/tickets/new-ticket-dialog";
import { Avatar } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent, DialogFooter } from "@/components/ui/dialog";
import { ErrorState } from "@/components/ui/error-state";
import { Field, Input, Select, Textarea } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { useToast } from "@/components/ui/toast";
import { api, errorMessage } from "@/lib/api";
import { useSession } from "@/lib/auth";
import { dateTime, humanize, languageName, money } from "@/lib/format";
import type { Customer, Note } from "@/lib/types";

function EditCustomer({ customer, open, onOpenChange }: { customer: Customer; open: boolean; onOpenChange: (o: boolean) => void }) {
  const qc = useQueryClient();
  const toast = useToast();
  const [form, setForm] = useState({
    name: customer.name, email: customer.email ?? "", phone: customer.phone ?? "", status: customer.status,
    tags: customer.tags.join(", "), preferred_language: customer.preferred_language ?? "",
  });
  const save = useMutation({
    mutationFn: () => api<Customer>(`/customers/${customer.id}`, {
      method: "PATCH",
      body: {
        name: form.name, email: form.email || null, phone: form.phone || null, status: form.status,
        tags: form.tags.split(",").map((t) => t.trim().toLowerCase()).filter(Boolean),
        preferred_language: form.preferred_language || null,
      },
    }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["customer", customer.id] }); qc.invalidateQueries({ queryKey: ["customers"] }); toast.success("Customer saved"); onOpenChange(false); },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent title="Edit customer">
        <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
          <Field label="Name" htmlFor="ec-name"><Input id="ec-name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></Field>
          <div className="grid grid-cols-2 gap-3">
            <Field label="Email" htmlFor="ec-email"><Input id="ec-email" type="email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} /></Field>
            <Field label="Phone" htmlFor="ec-phone"><Input id="ec-phone" value={form.phone} onChange={(e) => setForm({ ...form, phone: e.target.value })} /></Field>
            <Field label="Status" htmlFor="ec-status">
              <Select id="ec-status" value={form.status} onChange={(e) => setForm({ ...form, status: e.target.value as Customer["status"] })}>
                {["active", "vip", "inactive", "blocked"].map((s) => <option key={s} value={s}>{humanize(s)}</option>)}
              </Select>
            </Field>
            <Field label="Preferred language" htmlFor="ec-lang">
              <Select id="ec-lang" value={form.preferred_language} onChange={(e) => setForm({ ...form, preferred_language: e.target.value })}>
                <option value="">Auto-detect</option>
                {["en", "hi", "es", "fr", "de", "pt", "ar"].map((l) => <option key={l} value={l}>{languageName(l)}</option>)}
              </Select>
            </Field>
          </div>
          <Field label="Tags" htmlFor="ec-tags" hint="Comma separated"><Input id="ec-tags" value={form.tags} onChange={(e) => setForm({ ...form, tags: e.target.value })} /></Field>
          <DialogFooter>
            <Button type="button" variant="secondary" onClick={() => onOpenChange(false)}>Cancel</Button>
            <Button type="submit" disabled={save.isPending || !form.name.trim()}>{save.isPending ? "Saving…" : "Save"}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

export function CustomerNotes({ customerId }: { customerId: string }) {
  const qc = useQueryClient();
  const toast = useToast();
  const { can } = useSession();
  const [body, setBody] = useState("");
  const notes = useQuery({ queryKey: ["customer", customerId, "notes"], queryFn: () => api<Note[]>(`/customers/${customerId}/notes`) });
  const add = useMutation({
    mutationFn: () => api<Note>(`/customers/${customerId}/notes`, { method: "POST", body: { body } }),
    onSuccess: () => { setBody(""); qc.invalidateQueries({ queryKey: ["customer", customerId, "notes"] }); },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <div className="space-y-3">
      {notes.data?.map((n) => (
        <div key={n.id} className="rounded-md border border-amber-200 bg-warning-soft px-3 py-2 text-sm">
          <p className="whitespace-pre-wrap">{n.body}</p>
          <p className="mt-1 text-xs text-amber-800">{n.author_name ?? "Teammate"} · {dateTime(n.created_at)}</p>
        </div>
      ))}
      {notes.data?.length === 0 && <p className="text-sm text-muted-foreground">No notes.</p>}
      {can("customers:write") && (
        <form onSubmit={(e) => { e.preventDefault(); if (body.trim()) add.mutate(); }} className="space-y-2">
          <Textarea aria-label="Customer note" placeholder="Add a note about this customer" value={body} onChange={(e) => setBody(e.target.value)} className="min-h-16" />
          <div className="flex justify-end"><Button size="sm" type="submit" disabled={!body.trim() || add.isPending}>Add note</Button></div>
        </form>
      )}
    </div>
  );
}

export function CustomerDetail() {
  const { id } = useParams<{ id: string }>();
  const { can } = useSession();
  const [editing, setEditing] = useState(false);
  const [newTicket, setNewTicket] = useState(false);
  const customer = useQuery({ queryKey: ["customer", id], queryFn: () => api<Customer>(`/customers/${id}`) });

  if (customer.isPending) return <div className="space-y-4"><Skeleton className="h-10 w-72" /><Skeleton className="h-64" /></div>;
  if (customer.isError) return <Card><ErrorState error={customer.error} onRetry={() => customer.refetch()} /></Card>;
  const c = customer.data;

  return (
    <>
      <Link href="/customers" className="mb-4 inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
        <ArrowLeft className="size-4" /> Customers
      </Link>
      <div className="mb-6 flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex items-center gap-4">
          <Avatar name={c.name} className="size-12 text-base" />
          <div>
            <h1 className="text-xl font-semibold tracking-tight">{c.name}</h1>
            <div className="mt-1 flex flex-wrap items-center gap-3 text-sm text-muted-foreground">
              {c.email && <span className="inline-flex items-center gap-1"><Mail className="size-3.5" />{c.email}</span>}
              {c.phone && <span className="inline-flex items-center gap-1"><Phone className="size-3.5" />{c.phone}</span>}
              <Badge tone={c.status === "vip" ? "accent" : c.status === "blocked" ? "danger" : "neutral"}>{humanize(c.status)}</Badge>
              {c.is_demo && <Badge tone="warning">Demo data</Badge>}
            </div>
          </div>
        </div>
        <div className="flex gap-2">
          {can("customers:write") && <Button variant="secondary" onClick={() => setEditing(true)}>Edit</Button>}
          {can("tickets:write") && <Button onClick={() => setNewTicket(true)}><Plus /> New ticket</Button>}
        </div>
      </div>

      <div className="mb-6 grid grid-cols-2 gap-4 lg:grid-cols-4">
        {[["Open tickets", c.open_tickets], ["Total tickets", c.total_tickets], ["Orders", c.total_orders], ["Lifetime value", money(c.lifetime_value)]].map(([label, value]) => (
          <Card key={label as string}><CardContent className="py-4"><p className="text-xs text-muted-foreground">{label}</p><p className="mt-1 text-lg font-semibold tabular-nums">{value}</p></CardContent></Card>
        ))}
      </div>

      <div className="grid gap-6 lg:grid-cols-[1fr_360px]">
        <div className="space-y-6">
          <Card><CardHeader><CardTitle>Tickets</CardTitle></CardHeader><CardContent><CustomerTickets customerId={c.id} /></CardContent></Card>
          <Card><CardHeader><CardTitle>Orders</CardTitle></CardHeader><CardContent><OrdersList customerId={c.id} /></CardContent></Card>
          <Card><CardHeader><CardTitle>Activity</CardTitle></CardHeader><CardContent><ActivityTimeline customerId={c.id} /></CardContent></Card>
        </div>
        <div className="space-y-6">
          <Card>
            <CardHeader><CardTitle>Profile</CardTitle></CardHeader>
            <CardContent>
              <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 text-sm">
                <dt className="text-muted-foreground">Customer ID</dt><dd className="font-mono text-xs">{c.external_id ?? c.id.slice(0, 8)}</dd>
                <dt className="text-muted-foreground">Registered</dt><dd>{dateTime(c.registered_at ?? c.created_at)}</dd>
                <dt className="text-muted-foreground">Language</dt><dd>{languageName(c.preferred_language)}</dd>
                <dt className="text-muted-foreground">Last seen</dt><dd>{dateTime(c.last_interaction_at)}</dd>
                <dt className="text-muted-foreground">Tags</dt><dd className="flex flex-wrap gap-1">{c.tags.length ? c.tags.map((t) => <Badge key={t}>{t}</Badge>) : "—"}</dd>
              </dl>
            </CardContent>
          </Card>
          <Card><CardHeader><CardTitle>Subscriptions</CardTitle></CardHeader><CardContent><SubscriptionsList customerId={c.id} /></CardContent></Card>
          <Card><CardHeader><CardTitle>Internal notes</CardTitle></CardHeader><CardContent><CustomerNotes customerId={c.id} /></CardContent></Card>
        </div>
      </div>
      {editing && <EditCustomer customer={c} open={editing} onOpenChange={setEditing} />}
      <NewTicketDialog open={newTicket} onOpenChange={setNewTicket} customerId={c.id} />
    </>
  );
}
