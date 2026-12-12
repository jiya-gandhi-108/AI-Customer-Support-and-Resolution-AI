"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { PageHeader } from "@/components/layout/page-header";
import { SystemStatus } from "@/components/system-status";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox, Field, Input, Select } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { useToast } from "@/components/ui/toast";
import { api, errorMessage } from "@/lib/api";
import { useAuth, useSession } from "@/lib/auth";
import type { HandlingMode, Language, Workspace } from "@/lib/types";

const TIMEZONES = ["UTC", "Asia/Kolkata", "Europe/London", "Europe/Berlin", "Europe/Madrid", "Europe/Paris", "America/New_York",
  "America/Chicago", "America/Los_Angeles", "America/Sao_Paulo", "Asia/Dubai", "Asia/Singapore", "Australia/Sydney"];

function ProfileCard() {
  const { user } = useSession();
  const { updateProfile } = useAuth();
  const toast = useToast();
  const [name, setName] = useState(user.full_name);
  const save = useMutation({
    mutationFn: () => updateProfile({ full_name: name }),
    onSuccess: () => toast.success("Name updated"),
    onError: (e) => toast.error(errorMessage(e)),
  });
  const trimmed = name.trim().replace(/\s+/g, " ");
  return (
    <Card>
      <CardHeader><CardTitle>Your profile</CardTitle><CardDescription>Shown to your team, and by first name to customers when you reply.</CardDescription></CardHeader>
      <CardContent>
        <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
          <Field label="Full name" htmlFor="me-name"><Input id="me-name" value={name} maxLength={120} onChange={(e) => setName(e.target.value)} /></Field>
          <Field label="Email" htmlFor="me-email"><Input id="me-email" value={user.email} readOnly disabled /></Field>
          <div className="flex justify-end">
            <Button type="submit" disabled={!trimmed || trimmed === user.full_name || save.isPending}>{save.isPending ? "Saving…" : "Save name"}</Button>
          </div>
        </form>
      </CardContent>
    </Card>
  );
}

function WorkspaceForm({ ws }: { ws: Workspace }) {
  const { refreshWorkspace, reloadWorkspaces } = useAuth();
  const { can } = useSession();
  const toast = useToast();
  const [form, setForm] = useState({ name: ws.name, timezone: ws.timezone, default_handling_mode: ws.default_handling_mode });
  const editable = can("workspace:manage");
  const save = useMutation({
    mutationFn: () => api("/workspace", { method: "PATCH", body: form }),
    onSuccess: async () => { await refreshWorkspace(); await reloadWorkspaces(); toast.success("Workspace saved"); },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const dirty = form.name !== ws.name || form.timezone !== ws.timezone || form.default_handling_mode !== ws.default_handling_mode;
  return (
    <Card>
      <CardHeader><CardTitle>Workspace</CardTitle><CardDescription>Profile and defaults for new conversations.</CardDescription></CardHeader>
      <CardContent>
        <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
          <Field label="Name" htmlFor="ws-name"><Input id="ws-name" value={form.name} disabled={!editable} onChange={(e) => setForm({ ...form, name: e.target.value })} /></Field>
          <Field label="Time zone" htmlFor="ws-tz">
            <Select id="ws-tz" value={form.timezone} disabled={!editable} onChange={(e) => setForm({ ...form, timezone: e.target.value })}>
              {[...new Set([ws.timezone, ...TIMEZONES])].map((tz) => <option key={tz} value={tz}>{tz}</option>)}
            </Select>
          </Field>
          <Field label="Default handling mode" htmlFor="ws-mode" hint="Applied to new conversations. Can be changed per conversation.">
            <Select id="ws-mode" value={form.default_handling_mode} disabled={!editable} onChange={(e) => setForm({ ...form, default_handling_mode: e.target.value as HandlingMode })}>
              <option value="ai">AI</option><option value="copilot">Copilot</option><option value="human">Human</option>
            </Select>
          </Field>
          <Field label="Public widget key" htmlFor="ws-key" hint="Safe to embed on your website. It is not a secret.">
            <Input id="ws-key" readOnly value={ws.public_key} className="font-mono text-xs" />
          </Field>
          {editable && <div className="flex justify-end"><Button type="submit" disabled={!dirty || save.isPending}>{save.isPending ? "Saving…" : "Save changes"}</Button></div>}
        </form>
      </CardContent>
    </Card>
  );
}

function LanguagesCard() {
  const qc = useQueryClient();
  const toast = useToast();
  const { refreshWorkspace } = useAuth();
  const { can } = useSession();
  const langs = useQuery({ queryKey: ["languages"], queryFn: () => api<Language[]>("/workspace/languages") });
  const [draft, setDraft] = useState<{ enabled: Set<string>; default: string } | null>(null);
  const editable = can("languages:manage");
  const current = draft ?? (langs.data ? { enabled: new Set(langs.data.filter((l) => l.is_enabled).map((l) => l.code)), default: langs.data.find((l) => l.is_default)?.code ?? "en" } : null);
  const save = useMutation({
    mutationFn: () => api<Language[]>("/workspace/languages", { method: "PUT", body: { enabled: [...current!.enabled], default: current!.default } }),
    onSuccess: async () => { setDraft(null); await qc.invalidateQueries({ queryKey: ["languages"] }); await refreshWorkspace(); toast.success("Languages saved"); },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <Card>
      <CardHeader><CardTitle>Languages</CardTitle><CardDescription>The AI detects the customer&apos;s language and replies in it when the language is enabled here.</CardDescription></CardHeader>
      <CardContent>
        {!current ? <Skeleton className="h-40" /> : (
          <>
            <ul className="divide-y divide-border">
              {langs.data!.map((l) => (
                <li key={l.code} className="flex items-center gap-3 py-2.5">
                  <Checkbox id={`lang-${l.code}`} checked={current.enabled.has(l.code)} disabled={!editable}
                    onChange={() => { const e = new Set(current.enabled); if (e.has(l.code)) e.delete(l.code); else e.add(l.code); setDraft({ ...current, enabled: e }); }} />
                  <label htmlFor={`lang-${l.code}`} className="flex-1 text-sm">{l.name} <span className="text-muted-foreground" dir={l.is_rtl ? "rtl" : undefined}>· {l.native_name}</span></label>
                  {l.is_rtl && <Badge>RTL</Badge>}
                  {!l.offline_detection && <Badge title="The rule-based detector doesn't know this language; it's detected only when an AI model is configured.">Needs AI model</Badge>}
                  <label className="flex items-center gap-1.5 text-xs text-muted-foreground">
                    <input type="radio" name="default-lang" className="accent-accent" checked={current.default === l.code} disabled={!editable || !current.enabled.has(l.code)}
                      onChange={() => setDraft({ ...current, default: l.code })} /> Default
                  </label>
                </li>
              ))}
            </ul>
            {editable && (
              <div className="mt-3 flex justify-end gap-2">
                {draft && <Button variant="secondary" onClick={() => setDraft(null)}>Discard</Button>}
                <Button disabled={!draft || save.isPending || current.enabled.size === 0} onClick={() => save.mutate()}>Save languages</Button>
              </div>
            )}
            {editable && <AddLanguage />}
          </>
        )}
      </CardContent>
    </Card>
  );
}

function AddLanguage() {
  const qc = useQueryClient();
  const toast = useToast();
  const [form, setForm] = useState({ code: "", name: "", native_name: "", is_rtl: false });
  const add = useMutation({
    mutationFn: () => api<Language>("/workspace/languages", { method: "POST", body: form }),
    onSuccess: (l) => { qc.invalidateQueries({ queryKey: ["languages"] }); setForm({ code: "", name: "", native_name: "", is_rtl: false }); toast.success(`${l.name} added. Enable it above to use it.`); },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <details className="mt-4 rounded-md border border-border p-3 text-sm">
      <summary className="cursor-pointer font-medium">Add another language</summary>
      <form className="mt-3 grid gap-3 sm:grid-cols-3" onSubmit={(e) => { e.preventDefault(); add.mutate(); }}>
        <Field label="Code" htmlFor="nl-code" hint="BCP-47, e.g. it, ja, pt-BR"><Input id="nl-code" value={form.code} onChange={(e) => setForm({ ...form, code: e.target.value.trim() })} /></Field>
        <Field label="Name" htmlFor="nl-name"><Input id="nl-name" placeholder="Italian" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></Field>
        <Field label="Native name" htmlFor="nl-native"><Input id="nl-native" placeholder="Italiano" value={form.native_name} onChange={(e) => setForm({ ...form, native_name: e.target.value })} /></Field>
        <label className="flex items-center gap-2 sm:col-span-2"><Checkbox checked={form.is_rtl} onChange={(e) => setForm({ ...form, is_rtl: e.target.checked })} />Written right to left</label>
        <div className="flex justify-end"><Button type="submit" size="sm" disabled={!form.code || form.name.length < 2 || !form.native_name || add.isPending}>Add language</Button></div>
      </form>
      <p className="mt-2 text-xs text-muted-foreground">New languages start disabled. Without an AI model, only the initial seven are detected automatically.</p>
    </details>
  );
}

export function SettingsView() {
  const { workspace } = useSession();
  return (
    <>
      <PageHeader title="Settings" description="Your profile, workspace, languages, AI defaults and system status." />
      <div className="grid gap-6 lg:grid-cols-2">
        <div className="space-y-6"><ProfileCard />{workspace && <WorkspaceForm key={workspace.id} ws={workspace} />}<SystemStatus /></div>
        <LanguagesCard />
      </div>
    </>
  );
}
