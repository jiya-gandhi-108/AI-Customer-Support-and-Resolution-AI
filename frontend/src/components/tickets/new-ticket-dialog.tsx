"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { PRIORITIES } from "@/components/support/badges";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter } from "@/components/ui/dialog";
import { Field, Input, Select, Textarea } from "@/components/ui/input";
import { useToast } from "@/components/ui/toast";
import { api, errorMessage } from "@/lib/api";
import { humanize } from "@/lib/format";
import { useAssignableAgents } from "@/lib/queries";
import type { Customer, Page, Priority, Ticket } from "@/lib/types";

export function NewTicketDialog({ open, onOpenChange, customerId, onCreated }: {
  open: boolean; onOpenChange: (o: boolean) => void; customerId?: string; onCreated?: (t: Ticket) => void;
}) {
  const qc = useQueryClient();
  const toast = useToast();
  const { agents } = useAssignableAgents();
  const [customerQuery, setCustomerQuery] = useState("");
  const [form, setForm] = useState({
    customer_id: customerId ?? "", subject: "", description: "", category: "", priority: "normal" as Priority,
    assigned_agent_id: "",
  });
  const customers = useQuery({
    queryKey: ["customers", "picker", customerQuery],
    queryFn: () => api<Page<Customer>>("/customers", { query: { q: customerQuery, page_size: 8, sort: "name" } }),
    enabled: open && !customerId,
  });
  const create = useMutation({
    mutationFn: () =>
      api<Ticket>("/tickets", {
        method: "POST",
        body: {
          ...form, category: form.category || null, description: form.description || null,
          assigned_agent_id: form.assigned_agent_id || null,
        },
      }),
    onSuccess: (t) => {
      qc.invalidateQueries({ queryKey: ["tickets"] });
      qc.invalidateQueries({ queryKey: ["customer"] });
      toast.success(`Ticket #${t.number} created`);
      onOpenChange(false);
      setForm((f) => ({ ...f, subject: "", description: "", category: "" }));
      onCreated?.(t);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent title="New ticket">
        <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); create.mutate(); }}>
          {!customerId && (
            <Field label="Customer" htmlFor="nt-customer">
              <Input placeholder="Search customers…" value={customerQuery} onChange={(e) => setCustomerQuery(e.target.value)}
                aria-label="Search customers" className="mb-2" />
              <Select id="nt-customer" value={form.customer_id} onChange={(e) => setForm({ ...form, customer_id: e.target.value })}>
                <option value="">Select a customer</option>
                {customers.data?.items.map((c) => <option key={c.id} value={c.id}>{c.name}{c.email ? ` — ${c.email}` : ""}</option>)}
              </Select>
            </Field>
          )}
          <Field label="Subject" htmlFor="nt-subject">
            <Input id="nt-subject" value={form.subject} onChange={(e) => setForm({ ...form, subject: e.target.value })} />
          </Field>
          <Field label="Description" htmlFor="nt-desc">
            <Textarea id="nt-desc" value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />
          </Field>
          <div className="grid grid-cols-2 gap-3">
            <Field label="Priority" htmlFor="nt-priority">
              <Select id="nt-priority" value={form.priority} onChange={(e) => setForm({ ...form, priority: e.target.value as Priority })}>
                {PRIORITIES.map((p) => <option key={p} value={p}>{humanize(p)}</option>)}
              </Select>
            </Field>
            <Field label="Category" htmlFor="nt-category">
              <Input id="nt-category" placeholder="e.g. delivery" value={form.category}
                onChange={(e) => setForm({ ...form, category: e.target.value })} />
            </Field>
          </div>
          <Field label="Assignee" htmlFor="nt-assignee">
            <Select id="nt-assignee" value={form.assigned_agent_id} onChange={(e) => setForm({ ...form, assigned_agent_id: e.target.value })}>
              <option value="">Unassigned</option>
              {agents.map((a) => <option key={a.user_id} value={a.user_id!}>{a.full_name}</option>)}
            </Select>
          </Field>
          <DialogFooter>
            <Button type="button" variant="secondary" onClick={() => onOpenChange(false)}>Cancel</Button>
            <Button type="submit" disabled={create.isPending || !form.customer_id || !form.subject.trim()}>
              {create.isPending ? "Creating…" : "Create ticket"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
