"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter } from "@/components/ui/dialog";
import { Checkbox, Field, Input, Select, Textarea } from "@/components/ui/input";
import { useToast } from "@/components/ui/toast";
import { api, errorMessage } from "@/lib/api";
import { humanize } from "@/lib/format";
import { useAssignableAgents } from "@/lib/queries";
import type { AutomationCatalogue, AutomationRule, RuleAction, RuleCondition } from "@/lib/types";

export type RuleDraft = Pick<AutomationRule, "name" | "description" | "trigger" | "conditions" | "actions" | "is_enabled" | "run_order" | "stop_processing">;
export const OP_LABEL: Record<string, string> = {
  eq: "is", neq: "is not", in: "is any of", not_in: "is none of", contains: "contains", not_contains: "doesn't contain",
  contains_any: "contains any of", gt: ">", gte: "≥", lt: "<", lte: "≤", is_true: "is yes", is_false: "is no",
  is_empty: "is empty", is_not_empty: "is not empty",
};

function ConditionRow({ c, cat, onChange, onRemove }: { c: RuleCondition; cat: AutomationCatalogue; onChange: (c: RuleCondition) => void; onRemove: () => void }) {
  const f = cat.fields.find((x) => x.key === c.field) ?? cat.fields[0];
  const needsValue = !cat.no_value_ops.includes(c.op);
  const multi = ["in", "not_in", "contains_any"].includes(c.op);
  const value = Array.isArray(c.value) ? (c.value as string[]) : c.value == null ? "" : String(c.value);
  return (
    <div className="flex flex-wrap items-center gap-2">
      <Select aria-label="Field" className="h-8 w-52" value={c.field} onChange={(e) => { const nf = cat.fields.find((x) => x.key === e.target.value)!; onChange({ field: nf.key, op: nf.ops[0], value: undefined }); }}>
        {cat.fields.map((x) => <option key={x.key} value={x.key}>{x.label}</option>)}
      </Select>
      <Select aria-label="Operator" className="h-8 w-40" value={c.op} onChange={(e) => onChange({ ...c, op: e.target.value, value: ["in", "not_in", "contains_any"].includes(e.target.value) ? [] : undefined })}>
        {f.ops.map((o) => <option key={o} value={o}>{OP_LABEL[o] ?? o}</option>)}
      </Select>
      {needsValue && (f.values && !multi ? (
        <Select aria-label="Value" className="h-8 w-44" value={String(value)} onChange={(e) => onChange({ ...c, value: e.target.value })}>
          <option value="">Choose…</option>
          {f.values.map((v) => <option key={v} value={v}>{humanize(v)}</option>)}
        </Select>
      ) : f.values && multi ? (
        <div className="flex flex-wrap gap-2">
          {f.values.map((v) => (
            <label key={v} className="flex items-center gap-1 text-xs"><Checkbox checked={(value as string[]).includes(v)}
              onChange={(e) => onChange({ ...c, value: e.target.checked ? [...(value as string[]), v] : (value as string[]).filter((x) => x !== v) })} />{humanize(v)}</label>
          ))}
        </div>
      ) : (
        <Input aria-label="Value" className="h-8 w-56" type={f.type === "number" ? "number" : "text"} step="any"
          placeholder={multi ? "comma, separated, values" : ""}
          value={multi ? (value as string[]).join(", ") : String(value)}
          onChange={(e) => onChange({ ...c, value: multi ? e.target.value.split(",").map((x) => x.trim()).filter(Boolean) : e.target.value })} />
      ))}
      <Button type="button" size="icon-sm" variant="ghost" aria-label="Remove condition" onClick={onRemove}><Trash2 /></Button>
    </div>
  );
}

function ActionRow({ a, cat, onChange, onRemove }: { a: RuleAction; cat: AutomationCatalogue; onChange: (a: RuleAction) => void; onRemove: () => void }) {
  const { agents } = useAssignableAgents();
  const set = (k: string, v: unknown) => onChange({ ...a, [k]: v });
  return (
    <div className="rounded-md border border-border p-2.5">
      <div className="flex items-center gap-2">
        <Select aria-label="Action" className="h-8 flex-1" value={a.type} onChange={(e) => onChange(defaultAction(e.target.value))}>
          {cat.actions.map((x) => <option key={x.type} value={x.type}>{x.label}</option>)}
        </Select>
        <Button type="button" size="icon-sm" variant="ghost" aria-label="Remove action" onClick={onRemove}><Trash2 /></Button>
      </div>
      <div className="mt-2 space-y-2">
        {a.type === "assign_agent" && (
          <Select aria-label="Teammate" className="h-8" value={String(a.user_id ?? "")} onChange={(e) => set("user_id", e.target.value)}>
            <option value="">Choose a teammate…</option>
            {agents.map((g) => <option key={g.user_id} value={g.user_id!}>{g.full_name}</option>)}
          </Select>
        )}
        {a.type === "set_priority" && (
          <Select aria-label="Priority" className="h-8" value={String(a.priority)} onChange={(e) => set("priority", e.target.value)}>
            {["low", "normal", "high", "critical"].map((p) => <option key={p} value={p}>{humanize(p)}</option>)}
          </Select>
        )}
        {a.type === "set_category" && <Input aria-label="Category" className="h-8" value={String(a.category ?? "")} onChange={(e) => set("category", e.target.value)} />}
        {a.type === "add_tag" && <Input aria-label="Tag" className="h-8" value={String(a.tag ?? "")} onChange={(e) => set("tag", e.target.value)} />}
        {a.type === "escalate" && <Input aria-label="Reason" className="h-8" placeholder="Why this is escalated" value={String(a.reason ?? "")} onChange={(e) => set("reason", e.target.value)} />}
        {a.type === "notify" && (
          <div className="flex flex-wrap gap-2">
            <Select aria-label="Notify whom" className="h-8 w-40" value={String(a.target)} onChange={(e) => set("target", e.target.value)}>
              <option value="assignee">The assignee</option><option value="managers">Managers</option><option value="user">A teammate</option>
            </Select>
            {a.target === "user" && (
              <Select aria-label="Teammate to notify" className="h-8 w-48" value={String(a.user_id ?? "")} onChange={(e) => set("user_id", e.target.value)}>
                <option value="">Choose…</option>
                {agents.map((g) => <option key={g.user_id} value={g.user_id!}>{g.full_name}</option>)}
              </Select>
            )}
            <Input aria-label="Notification message" className="h-8 min-w-60 flex-1" value={String(a.message ?? "")} onChange={(e) => set("message", e.target.value)} />
          </div>
        )}
        {(a.type === "add_internal_note" || a.type === "send_follow_up") && (
          <Textarea aria-label={a.type === "add_internal_note" ? "Note" : "Follow-up message"} className="min-h-16 text-sm"
            value={String(a.type === "add_internal_note" ? a.body ?? "" : a.message ?? "")}
            onChange={(e) => set(a.type === "add_internal_note" ? "body" : "message", e.target.value)} />
        )}
        {a.type === "send_follow_up" && <p className="text-xs text-muted-foreground">Sent to the customer as written, after the same policy checks as AI replies (no secrets, no internal details).</p>}
        {["notify", "add_internal_note", "send_follow_up"].includes(a.type) && (
          <p className="text-[11px] text-muted-foreground">Placeholders: {cat.placeholders.map((p) => `{{${p}}}`).join(" ")}</p>
        )}
      </div>
    </div>
  );
}

function defaultAction(type: string): RuleAction {
  switch (type) {
    case "assign_agent": return { type, user_id: "" };
    case "set_priority": return { type, priority: "high" };
    case "set_category": return { type, category: "" };
    case "add_tag": return { type, tag: "" };
    case "escalate": return { type, reason: "" };
    case "notify": return { type, target: "assignee", message: "Ticket #{{ticket.number}} needs attention" };
    case "add_internal_note": return { type, body: "" };
    case "send_follow_up": return { type, message: "Hi {{customer.first_name}}, " };
    default: return { type };
  }
}

export function RuleDialog({ id, initial, cat, onClose }: { id: string | null; initial: RuleDraft; cat: AutomationCatalogue; onClose: () => void }) {
  const qc = useQueryClient();
  const toast = useToast();
  const [d, setD] = useState<RuleDraft>(initial);
  const [ticketNo, setTicketNo] = useState("");
  const [test, setTest] = useState<{ matched: boolean; conditions: string[]; would_run: string[] } | null>(null);
  const save = useMutation({
    mutationFn: () => api(id ? `/automation/rules/${id}` : "/automation/rules", { method: id ? "PUT" : "POST", body: d }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["automation"] }); toast.success("Rule saved"); onClose(); },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const dry = useMutation({
    mutationFn: async () => {
      const found = await api<{ items: { id: string; number: number }[] }>("/tickets", { query: { q: ticketNo.replace("#", ""), page_size: 5 } });
      const t = found.items.find((x) => String(x.number) === ticketNo.replace("#", "")) ?? found.items[0];
      if (!t) throw new Error(`No ticket #${ticketNo}`);
      return api<{ matched: boolean; conditions: string[]; would_run: string[] }>("/automation/test", { method: "POST", body: { rule: d, ticket_id: t.id } });
    },
    onSuccess: setTest,
    onError: (e) => toast.error(errorMessage(e)),
  });
  const conds = d.conditions.conditions;
  const setConds = (c: RuleCondition[]) => { setD({ ...d, conditions: { ...d.conditions, conditions: c } }); setTest(null); };
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent title={id ? `Edit “${initial.name}”` : "New automation rule"} description="When something happens, check conditions, then take actions. Rules are structured settings, never code." className="max-w-3xl">
        <form className="space-y-5 text-sm" onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
          <div className="grid gap-3 sm:grid-cols-[1fr_120px]">
            <Field label="Name" htmlFor="r-name"><Input id="r-name" value={d.name} onChange={(e) => setD({ ...d, name: e.target.value })} /></Field>
            <Field label="Order" htmlFor="r-order" hint="Lower runs first"><Input id="r-order" type="number" min={0} value={d.run_order} onChange={(e) => setD({ ...d, run_order: Number(e.target.value) })} /></Field>
          </div>
          <Field label="When" htmlFor="r-trigger">
            <Select id="r-trigger" value={d.trigger} onChange={(e) => setD({ ...d, trigger: e.target.value })}>
              {cat.triggers.map((t) => <option key={t.key} value={t.key}>{t.label}</option>)}
            </Select>
          </Field>
          <div>
            <div className="mb-2 flex items-center gap-2 font-medium">
              If
              <Select aria-label="Match" className="h-8 w-24" value={d.conditions.match} onChange={(e) => setD({ ...d, conditions: { ...d.conditions, match: e.target.value as "all" | "any" } })}>
                <option value="all">all</option><option value="any">any</option>
              </Select>
              of these are true {conds.length === 0 && <span className="font-normal text-muted-foreground">(no conditions: always)</span>}
            </div>
            <div className="space-y-2">
              {conds.map((c, i) => <ConditionRow key={i} c={c} cat={cat} onChange={(nc) => setConds(conds.map((x, j) => j === i ? nc : x))} onRemove={() => setConds(conds.filter((_, j) => j !== i))} />)}
            </div>
            <Button type="button" size="sm" variant="secondary" className="mt-2" onClick={() => setConds([...conds, { field: cat.fields[0].key, op: cat.fields[0].ops[0] }])}><Plus />Add condition</Button>
          </div>
          <div>
            <p className="mb-2 font-medium">Then</p>
            <div className="space-y-2">
              {d.actions.map((a, i) => <ActionRow key={i} a={a} cat={cat} onChange={(na) => setD({ ...d, actions: d.actions.map((x, j) => j === i ? na : x) })} onRemove={() => setD({ ...d, actions: d.actions.filter((_, j) => j !== i) })} />)}
            </div>
            <Button type="button" size="sm" variant="secondary" className="mt-2" onClick={() => setD({ ...d, actions: [...d.actions, defaultAction("add_tag")] })}><Plus />Add action</Button>
          </div>
          <div className="flex flex-wrap gap-4">
            <label className="flex items-center gap-2"><Checkbox checked={d.is_enabled} onChange={(e) => setD({ ...d, is_enabled: e.target.checked })} />Enabled</label>
            <label className="flex items-center gap-2"><Checkbox checked={d.stop_processing} onChange={(e) => setD({ ...d, stop_processing: e.target.checked })} />Stop other rules after this one runs</label>
          </div>
          <div className="rounded-md border border-border p-3">
            <p className="font-medium">Test against a ticket</p>
            <p className="text-xs text-muted-foreground">Shows which conditions match and what would run. Nothing changes.</p>
            <div className="mt-2 flex gap-2">
              <Input aria-label="Ticket number" placeholder="Ticket number, e.g. 1042" className="h-8 w-56" value={ticketNo} onChange={(e) => setTicketNo(e.target.value)} />
              <Button type="button" size="sm" variant="secondary" disabled={!ticketNo.trim() || dry.isPending} onClick={() => dry.mutate()}>Test</Button>
            </div>
            {test && (
              <div className="mt-2 text-xs">
                <p className={test.matched ? "font-medium text-success" : "font-medium text-muted-foreground"}>{test.matched ? "Matches" : "Doesn't match"}</p>
                <ul className="mt-1 space-y-0.5">{test.conditions.map((c) => <li key={c}>{c}</li>)}</ul>
                {test.matched && <p className="mt-1">Would: {test.would_run.join(" → ")}</p>}
              </div>
            )}
          </div>
          <DialogFooter>
            <Button type="button" variant="secondary" onClick={onClose}>Cancel</Button>
            <Button type="submit" disabled={save.isPending || d.name.trim().length < 2 || d.actions.length === 0}>Save rule</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
