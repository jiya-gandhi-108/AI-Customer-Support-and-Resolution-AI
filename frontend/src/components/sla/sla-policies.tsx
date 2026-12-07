"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import { fmtMinutes } from "@/components/sla/sla-badge";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { ConfirmDialog } from "@/components/ui/confirm";
import { Dialog, DialogContent, DialogFooter } from "@/components/ui/dialog";
import { ErrorState } from "@/components/ui/error-state";
import { Checkbox, Field, Input, Select } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { useToast } from "@/components/ui/toast";
import { api, errorMessage } from "@/lib/api";
import { useSession } from "@/lib/auth";
import { humanize } from "@/lib/format";
import type { SLAPolicy } from "@/lib/types";

const PRIORITIES = ["critical", "high", "normal", "low"] as const;
const DAYS = [["mon", "Mon"], ["tue", "Tue"], ["wed", "Wed"], ["thu", "Thu"], ["fri", "Fri"], ["sat", "Sat"], ["sun", "Sun"]] as const;
const ACTIONS = [["notify_manager", "Notify managers"], ["notify_agent", "Notify the assignee"], ["reassign_least_loaded", "Reassign to least-loaded agent"], ["raise_priority", "Raise priority one level"], ["mark_escalated", "Mark ticket escalated"]] as const;
const TIMEZONES = ["UTC", "Asia/Kolkata", "Europe/London", "Europe/Berlin", "America/New_York", "America/Los_Angeles", "America/Sao_Paulo", "Asia/Dubai", "Asia/Singapore", "Australia/Sydney"];

type Draft = Omit<SLAPolicy, "id" | "open_tickets">;
const BLANK: Draft = {
  name: "", is_default: false, is_active: true,
  targets: { critical: { first_response_minutes: 15, resolution_minutes: 240 }, high: { first_response_minutes: 60, resolution_minutes: 480 },
    normal: { first_response_minutes: 240, resolution_minutes: 1440 }, low: { first_response_minutes: 480, resolution_minutes: 2880 } },
  timezone: "UTC", use_business_hours: true, business_hours: Object.fromEntries(["mon", "tue", "wed", "thu", "fri"].map((d) => [d, [["09:00", "18:00"]]])),
  holidays: [], at_risk_threshold: 0.75, escalation_policy: [], applies_to_categories: [],
};

export function PoliciesPanel() {
  const { can } = useSession();
  const q = useQuery({ queryKey: ["sla", "policies"], queryFn: () => api<SLAPolicy[]>("/sla/policies") });
  const [editing, setEditing] = useState<{ id: string | null; draft: Draft } | null>(null);
  const editable = can("sla:manage");
  if (q.isPending) return <Skeleton className="h-64" />;
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  return (
    <div className="space-y-4">
      {editable && <div className="flex justify-end"><Button onClick={() => setEditing({ id: null, draft: { ...BLANK, name: "New policy" } })}><Plus />New policy</Button></div>}
      <div className="grid gap-4 lg:grid-cols-2">
        {q.data.map((p) => (
          <Card key={p.id}>
            <CardHeader className="flex flex-row items-start justify-between gap-2">
              <div>
                <CardTitle className="flex items-center gap-2">{p.name}{p.is_default && <Badge tone="accent">Default</Badge>}{!p.is_active && <Badge>Inactive</Badge>}</CardTitle>
                <p className="mt-1 text-xs text-muted-foreground">{p.use_business_hours ? `Business hours · ${p.timezone}` : "24/7"} · {p.open_tickets} open ticket(s){p.applies_to_categories.length ? ` · categories: ${p.applies_to_categories.join(", ")}` : ""}</p>
              </div>
              {editable && <Button size="sm" variant="secondary" onClick={() => { const { id, open_tickets: _n, ...draft } = p; void _n; setEditing({ id, draft }); }}>Edit</Button>}
            </CardHeader>
            <CardContent>
              <table className="w-full text-sm">
                <thead className="text-left text-xs text-muted-foreground"><tr><th className="py-1">Priority</th><th className="py-1 text-right">First response</th><th className="py-1 text-right">Resolution</th></tr></thead>
                <tbody className="tabular-nums">{PRIORITIES.map((pr) => <tr key={pr}><td className="py-1">{humanize(pr)}</td><td className="py-1 text-right">{fmtMinutes(p.targets[pr].first_response_minutes)}</td><td className="py-1 text-right">{fmtMinutes(p.targets[pr].resolution_minutes)}</td></tr>)}</tbody>
              </table>
              <p className="mt-2 text-xs text-muted-foreground">At risk at {Math.round(p.at_risk_threshold * 100)}% · {p.escalation_policy.length} escalation rule(s) · {p.holidays.length} holiday(s)</p>
            </CardContent>
          </Card>
        ))}
      </div>
      {editing && <PolicyDialog id={editing.id} initial={editing.draft} onClose={() => setEditing(null)} />}
    </div>
  );
}

function PolicyDialog({ id, initial, onClose }: { id: string | null; initial: Draft; onClose: () => void }) {
  const qc = useQueryClient();
  const toast = useToast();
  const [d, setD] = useState<Draft>(initial);
  const [holiday, setHoliday] = useState("");
  const [confirmDelete, setConfirmDelete] = useState(false);
  const save = useMutation({
    mutationFn: () => api<SLAPolicy>(id ? `/sla/policies/${id}` : "/sla/policies", { method: id ? "PUT" : "POST", body: d }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["sla"] }); qc.invalidateQueries({ queryKey: ["tickets"] }); toast.success("Policy saved; open tickets recalculated"); onClose(); },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const setTarget = (p: (typeof PRIORITIES)[number], k: "first_response_minutes" | "resolution_minutes", hours: string) =>
    setD({ ...d, targets: { ...d.targets, [p]: { ...d.targets[p], [k]: Math.max(1, Math.round(Number(hours) * 60)) } } });
  const setDay = (day: string, i: 0 | 1, v: string) => {
    const r = d.business_hours[day]?.[0] ?? ["09:00", "18:00"];
    const next = [...r]; next[i] = v;
    setD({ ...d, business_hours: { ...d.business_hours, [day]: [next] } });
  };
  const toggleDay = (day: string, on: boolean) => {
    const bh = { ...d.business_hours };
    if (on) bh[day] = [["09:00", "18:00"]]; else delete bh[day];
    setD({ ...d, business_hours: bh });
  };
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent title={id ? `Edit ${initial.name}` : "New SLA policy"} description="Changes apply to open tickets immediately; time already paused is kept." className="max-w-3xl">
        <form className="space-y-5 text-sm" onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
          <div className="grid gap-3 sm:grid-cols-[1fr_200px]">
            <Field label="Name" htmlFor="p-name"><Input id="p-name" value={d.name} onChange={(e) => setD({ ...d, name: e.target.value })} /></Field>
            <Field label="Time zone" htmlFor="p-tz">
              <Select id="p-tz" value={d.timezone} onChange={(e) => setD({ ...d, timezone: e.target.value })}>
                {[...new Set([d.timezone, ...TIMEZONES])].map((tz) => <option key={tz} value={tz}>{tz}</option>)}
              </Select>
            </Field>
          </div>
          <div className="flex flex-wrap gap-4">
            <label className="flex items-center gap-2"><Checkbox checked={d.is_default} onChange={(e) => setD({ ...d, is_default: e.target.checked })} />Default policy</label>
            <label className="flex items-center gap-2"><Checkbox checked={d.is_active} onChange={(e) => setD({ ...d, is_active: e.target.checked })} />Active</label>
          </div>

          <div>
            <p className="mb-1 font-medium">Targets (hours)</p>
            <table className="w-full">
              <thead className="text-left text-xs text-muted-foreground"><tr><th className="py-1">Priority</th><th className="py-1">First response</th><th className="py-1">Resolution</th></tr></thead>
              <tbody>
                {PRIORITIES.map((p) => (
                  <tr key={p}>
                    <td className="py-1">{humanize(p)}</td>
                    <td className="py-1 pr-2"><Input aria-label={`${p} first response hours`} type="number" min={0.05} step={0.05} className="h-8" value={+(d.targets[p].first_response_minutes / 60).toFixed(2)} onChange={(e) => setTarget(p, "first_response_minutes", e.target.value)} /></td>
                    <td className="py-1"><Input aria-label={`${p} resolution hours`} type="number" min={0.05} step={0.25} className="h-8" value={+(d.targets[p].resolution_minutes / 60).toFixed(2)} onChange={(e) => setTarget(p, "resolution_minutes", e.target.value)} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div>
            <label className="mb-2 flex items-center gap-2 font-medium"><Checkbox checked={d.use_business_hours} onChange={(e) => setD({ ...d, use_business_hours: e.target.checked })} />Count business hours only</label>
            {d.use_business_hours && (
              <div className="grid gap-2 sm:grid-cols-2">
                {DAYS.map(([k, label]) => {
                  const r = d.business_hours[k]?.[0];
                  return (
                    <div key={k} className="flex items-center gap-2">
                      <label className="flex w-16 items-center gap-1.5"><Checkbox checked={!!r} onChange={(e) => toggleDay(k, e.target.checked)} />{label}</label>
                      {r ? (<><Input aria-label={`${label} start`} type="time" className="h-8 w-32" value={r[0]} onChange={(e) => setDay(k, 0, e.target.value)} />–<Input aria-label={`${label} end`} type="time" className="h-8 w-32" value={r[1]} onChange={(e) => setDay(k, 1, e.target.value)} /></>) : <span className="text-xs text-muted-foreground">Closed</span>}
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          <div>
            <p className="mb-1 font-medium">Holidays</p>
            <div className="flex flex-wrap gap-1">
              {d.holidays.map((h) => <Badge key={h}>{h}<button type="button" aria-label={`Remove ${h}`} className="ml-1 hover:text-danger" onClick={() => setD({ ...d, holidays: d.holidays.filter((x) => x !== h) })}>×</button></Badge>)}
              {!d.holidays.length && <span className="text-xs text-muted-foreground">None</span>}
            </div>
            <div className="mt-2 flex gap-2">
              <Input aria-label="Holiday date" type="date" className="h-8 w-44" value={holiday} onChange={(e) => setHoliday(e.target.value)} />
              <Button type="button" size="sm" variant="secondary" disabled={!holiday} onClick={() => { if (!d.holidays.includes(holiday)) setD({ ...d, holidays: [...d.holidays, holiday].sort() }); setHoliday(""); }}>Add</Button>
            </div>
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Mark at risk when risk reaches (%)" htmlFor="p-risk"><Input id="p-risk" type="number" min={30} max={99} value={Math.round(d.at_risk_threshold * 100)} onChange={(e) => setD({ ...d, at_risk_threshold: Number(e.target.value) / 100 })} /></Field>
            <Field label="Applies to categories" htmlFor="p-cats" hint="Comma separated; empty = default for everything else">
              <Input id="p-cats" value={d.applies_to_categories.join(", ")} onChange={(e) => setD({ ...d, applies_to_categories: e.target.value.split(",").map((x) => x.trim()).filter(Boolean) })} />
            </Field>
          </div>

          <div>
            <p className="mb-1 font-medium">Escalation rules</p>
            <p className="mb-2 text-xs text-muted-foreground">Assignees are always told about at-risk tickets, and managers about critical ones. Add extra steps here.</p>
            <ul className="space-y-2">
              {d.escalation_policy.map((r, i) => (
                <li key={i} className="flex flex-wrap items-center gap-2">
                  When
                  <Select aria-label="When" className="h-8 w-32" value={r.when} onChange={(e) => setD({ ...d, escalation_policy: d.escalation_policy.map((x, j) => j === i ? { ...x, when: e.target.value as "at_risk" | "breached" } : x) })}>
                    <option value="at_risk">at risk</option><option value="breached">breached</option>
                  </Select>
                  and priority ≥
                  <Select aria-label="Minimum priority" className="h-8 w-28" value={r.priority_min} onChange={(e) => setD({ ...d, escalation_policy: d.escalation_policy.map((x, j) => j === i ? { ...x, priority_min: e.target.value } : x) })}>
                    {["low", "normal", "high", "critical"].map((p) => <option key={p} value={p}>{p}</option>)}
                  </Select>
                  →
                  <Select aria-label="Action" className="h-8 w-60" value={r.action} onChange={(e) => setD({ ...d, escalation_policy: d.escalation_policy.map((x, j) => j === i ? { ...x, action: e.target.value } : x) })}>
                    {ACTIONS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}
                  </Select>
                  <Button type="button" size="icon-sm" variant="ghost" aria-label="Remove rule" onClick={() => setD({ ...d, escalation_policy: d.escalation_policy.filter((_, j) => j !== i) })}><Trash2 /></Button>
                </li>
              ))}
            </ul>
            <Button type="button" size="sm" variant="secondary" className="mt-2" onClick={() => setD({ ...d, escalation_policy: [...d.escalation_policy, { when: "breached", priority_min: "high", action: "notify_manager" }] })}><Plus />Add rule</Button>
          </div>

          <DialogFooter className="justify-between">
            <div>{id && !initial.is_default && <Button type="button" variant="ghost" className="text-danger" onClick={() => setConfirmDelete(true)}>Delete policy</Button>}</div>
            <div className="flex gap-2">
              <Button type="button" variant="secondary" onClick={onClose}>Cancel</Button>
              <Button type="submit" disabled={save.isPending || d.name.trim().length < 2}>Save policy</Button>
            </div>
          </DialogFooter>
        </form>
        <ConfirmDialog open={confirmDelete} onOpenChange={setConfirmDelete} destructive confirmLabel="Delete" title="Delete this policy?"
          description="Its tickets move to the matching or default policy and their deadlines are recalculated."
          onConfirm={async () => {
            try { await api(`/sla/policies/${id}`, { method: "DELETE" }); qc.invalidateQueries({ queryKey: ["sla"] }); toast.success("Policy deleted"); onClose(); }
            catch (e) { toast.error(errorMessage(e)); }
          }} />
      </DialogContent>
    </Dialog>
  );
}
