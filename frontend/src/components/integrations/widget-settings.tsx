"use client";

import { useMutation, useQuery, useQueryClient, type UseQueryResult } from "@tanstack/react-query";
import { Copy, ExternalLink, KeyRound, RotateCcw, Users } from "lucide-react";
import Link from "next/link";
import { useMemo, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { ConfirmDialog } from "@/components/ui/confirm";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Checkbox, Field, Input, Select, Textarea } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { useToast } from "@/components/ui/toast";
import { api, ApiError, errorMessage } from "@/lib/api";
import { useSession } from "@/lib/auth";
import { relativeTime } from "@/lib/format";
import type { Language, WidgetAdmin, WidgetSettings } from "@/lib/types";

const DAYS = [["mon", "Mon"], ["tue", "Tue"], ["wed", "Wed"], ["thu", "Thu"], ["fri", "Fri"], ["sat", "Sat"], ["sun", "Sun"]] as const;
const HEX = /^#[0-9a-fA-F]{6}$/;

/** Turn the textarea into origins; returns the bad lines so the form can say which one is wrong. */
export function parseOrigins(text: string): { origins: string[]; invalid: string[] } {
  const origins: string[] = [];
  const invalid: string[] = [];
  for (const raw of text.split(/[\n,]/)) {
    const line = raw.trim().replace(/\/+$/, "");
    if (!line) continue;
    if (/^https?:\/\/(\*\.)?[a-z0-9.-]+(:\d+)?$/i.test(line)) origins.push(line.toLowerCase());
    else invalid.push(line);
  }
  return { origins: [...new Set(origins)], invalid };
}

export function validateWidget(s: WidgetSettings, originsText: string): Record<string, string> {
  const e: Record<string, string> = {};
  if (!s.title.trim()) e.title = "Give the chat a title";
  if (!s.welcome_message.trim()) e.welcome_message = "Write a welcome message";
  if (!HEX.test(s.brand_color)) e.brand_color = "Use a hex colour like #4F46E5";
  if (s.logo_url && !s.logo_url.startsWith("https://")) e.logo_url = "The logo must be an https:// address";
  if (s.escalation_contact && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(s.escalation_contact)) e.escalation_contact = "Enter a valid email";
  const { invalid } = parseOrigins(originsText);
  if (invalid.length) e.allowed_origins = `Not a website address: ${invalid[0]}`;
  if (s.rate_limit_per_minute < 3 || s.rate_limit_per_minute > 120) e.rate_limit_per_minute = "Between 3 and 120";
  for (const [day, ranges] of Object.entries(s.business_hours)) {
    for (const [a, b] of ranges) if (!a || !b || a >= b) e.business_hours = `${day}: the opening time must be before the closing time`;
  }
  return e;
}

export function WidgetPanel() {
  const q = useQuery({ queryKey: ["integration", "widget"], queryFn: () => api<WidgetAdmin>("/integrations/widget") });
  const langs = useQuery({ queryKey: ["languages"], queryFn: () => api<Language[]>("/workspace/languages") });
  const kstats = useQuery({ queryKey: ["knowledge", "stats"], queryFn: () => api<{ categories?: Record<string, number> }>("/knowledge/stats") });
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  if (!q.data) return <div className="grid gap-6 lg:grid-cols-[1fr_380px]"><Skeleton className="h-[600px]" /><Skeleton className="h-[600px]" /></div>;
  return <WidgetEditor w={q.data} langs={langs} categories={Object.keys(kstats.data?.categories ?? {}).filter((c) => c !== "uncategorized")} />;
}

function WidgetEditor({ w, langs, categories }: { w: WidgetAdmin; langs: UseQueryResult<Language[]>; categories: string[] }) {
  const qc = useQueryClient();
  const toast = useToast();
  const { can } = useSession();
  const manage = can("integrations:manage");
  const [form, setForm] = useState<WidgetSettings>(w.config);
  const [originsText, setOriginsText] = useState(w.config.allowed_origins.join("\n"));
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [secret, setSecret] = useState<string | null>(null);
  const [confirmSecret, setConfirmSecret] = useState(false);
  const [previewKey, setPreviewKey] = useState(0);
  const [reset, setReset] = useState(false);

  const dirty = useMemo(
    () => JSON.stringify({ ...form, allowed_origins: parseOrigins(originsText).origins }) !== JSON.stringify(w.config),
    [form, originsText, w.config],
  );

  const save = useMutation({
    mutationFn: (body: WidgetSettings) => api<WidgetAdmin>("/integrations/widget/config", { method: "PUT", body }),
    onSuccess: (r) => {
      qc.setQueryData(["integration", "widget"], r);
      qc.invalidateQueries({ queryKey: ["integrations"] });
      setForm(r.config); setOriginsText(r.config.allowed_origins.join("\n")); setErrors({});
      setPreviewKey((k) => k + 1);
      toast.success("Widget settings saved");
    },
    onError: (e) => {
      if (e instanceof ApiError && e.fields?.length) setErrors(Object.fromEntries(e.fields.map((f) => [f.field.split(".").pop() ?? f.field, f.message])));
      toast.error(errorMessage(e));
    },
  });
  const block = useMutation({
    mutationFn: (r: { id: string; blocked: boolean }) => api(`/integrations/widget/sessions/${r.id}`, { method: "PATCH", body: { blocked: r.blocked } }),
    onSuccess: (_, r) => { qc.invalidateQueries({ queryKey: ["integration", "widget"] }); toast.success(r.blocked ? "Visitor blocked" : "Visitor unblocked"); },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const rotate = async () => {
    try {
      const r = await api<{ identity_secret: string }>("/integrations/widget/identity-secret", { method: "POST" });
      setSecret(r.identity_secret);
      qc.invalidateQueries({ queryKey: ["integration", "widget"] });
    } catch (e) { toast.error(errorMessage(e)); }
  };

  const set = <K extends keyof WidgetSettings>(k: K, v: WidgetSettings[K]) => setForm((f) => ({ ...f, [k]: v }));
  const enabledLangs = (langs.data ?? []).filter((l) => l.is_enabled);
  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    const errs = validateWidget(form, originsText);
    setErrors(errs);
    if (Object.keys(errs).length) return toast.error("Check the highlighted fields");
    save.mutate({ ...form, allowed_origins: parseOrigins(originsText).origins, logo_url: form.logo_url || null, escalation_contact: form.escalation_contact || null });
  };
  const copy = (text: string, what: string) => { navigator.clipboard.writeText(text).then(() => toast.success(`${what} copied`), () => toast.error("Couldn't copy")); };
  const live = form.is_enabled && w.config.allowed_origins.length > 0;

  return (
    <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_400px]">
      <form onSubmit={submit} className="space-y-6" noValidate>
        <Card>
          <CardHeader>
            <CardTitle>Status</CardTitle>
            <CardDescription>
              {live ? (w.config.test_mode ? "Installed in test mode: chats are labelled as tests and left out of analytics." : "Live on your website.")
                : w.config.allowed_origins.length ? "Turned off: the widget won't load on your site." : "Add your website below, then paste the snippet into your pages."}
            </CardDescription>
          </CardHeader>
          <CardContent className="flex flex-wrap gap-6">
            <label className="flex items-center gap-2 text-sm"><Checkbox checked={form.is_enabled} disabled={!manage} onChange={(e) => set("is_enabled", e.target.checked)} />Widget on</label>
            <label className="flex items-center gap-2 text-sm"><Checkbox checked={form.test_mode} disabled={!manage} onChange={(e) => set("test_mode", e.target.checked)} />Test mode (label every chat as a test)</label>
          </CardContent>
        </Card>

        <Card>
          <CardHeader><CardTitle>Appearance</CardTitle></CardHeader>
          <CardContent className="grid gap-4 sm:grid-cols-2">
            <Field label="Title" htmlFor="w-title" error={errors.title}><Input id="w-title" value={form.title} maxLength={120} disabled={!manage} onChange={(e) => set("title", e.target.value)} /></Field>
            <Field label="Brand colour" htmlFor="w-color" error={errors.brand_color}>
              <div className="flex gap-2">
                <input type="color" aria-label="Pick brand colour" className="h-9 w-12 cursor-pointer rounded border border-border bg-surface" value={HEX.test(form.brand_color) ? form.brand_color : "#4f46e5"} disabled={!manage} onChange={(e) => set("brand_color", e.target.value)} />
                <Input id="w-color" value={form.brand_color} maxLength={7} disabled={!manage} onChange={(e) => set("brand_color", e.target.value)} />
              </div>
            </Field>
            <div className="sm:col-span-2">
              <Field label="Welcome message" htmlFor="w-welcome" error={errors.welcome_message}>
                <Textarea id="w-welcome" rows={2} maxLength={500} value={form.welcome_message} disabled={!manage} onChange={(e) => set("welcome_message", e.target.value)} />
              </Field>
            </div>
            <Field label="Logo URL (optional)" htmlFor="w-logo" error={errors.logo_url} hint="A square image on https://">
              <Input id="w-logo" placeholder="https://…/logo.png" value={form.logo_url ?? ""} disabled={!manage} onChange={(e) => set("logo_url", e.target.value)} />
            </Field>
            <Field label="Position" htmlFor="w-pos">
              <Select id="w-pos" value={form.position} disabled={!manage} onChange={(e) => set("position", e.target.value as WidgetSettings["position"])}>
                <option value="bottom-right">Bottom right</option><option value="bottom-left">Bottom left</option>
              </Select>
            </Field>
          </CardContent>
        </Card>

        <Card>
          <CardHeader><CardTitle>Behaviour</CardTitle><CardDescription>How website chats are handled.</CardDescription></CardHeader>
          <CardContent className="space-y-5">
            <Field label="Who answers" htmlFor="w-mode" hint="Copilot drafts replies for an agent to approve; Human sends every chat to the inbox.">
              <Select id="w-mode" value={form.handling_mode} disabled={!manage} onChange={(e) => set("handling_mode", e.target.value as WidgetSettings["handling_mode"])}>
                <option value="ai">AI answers, escalates when needed</option><option value="copilot">AI drafts, an agent sends</option><option value="human">People only</option>
              </Select>
            </Field>
            <div>
              <p className="mb-1.5 text-sm font-medium">Languages offered</p>
              {langs.isError ? <p className="text-sm text-danger">Couldn&apos;t load languages.</p> : enabledLangs.length === 0 ? <p className="text-sm text-muted-foreground">No languages enabled. <Link className="text-accent underline" href="/settings">Add some in Settings</Link>.</p> : (
                <div className="flex flex-wrap gap-x-5 gap-y-2">
                  {enabledLangs.map((l) => (
                    <label key={l.code} className="flex items-center gap-2 text-sm">
                      <Checkbox disabled={!manage} checked={!form.supported_languages.length || form.supported_languages.includes(l.code)}
                        onChange={(e) => {
                          const cur = form.supported_languages.length ? form.supported_languages : enabledLangs.map((x) => x.code);
                          const next = e.target.checked ? [...cur, l.code] : cur.filter((c) => c !== l.code);
                          set("supported_languages", next.length === enabledLangs.length ? [] : next);
                        }} />{l.name}
                    </label>
                  ))}
                </div>
              )}
              <p className="mt-1 text-xs text-muted-foreground">The AI still replies in the language the visitor writes in.</p>
            </div>
            <div>
              <p className="mb-1.5 text-sm font-medium">Knowledge the widget may use</p>
              {categories.length === 0 ? <p className="text-sm text-muted-foreground">All published knowledge (no categories yet).</p> : (
                <div className="flex flex-wrap gap-x-5 gap-y-2">
                  <label className="flex items-center gap-2 text-sm"><Checkbox disabled={!manage} checked={!form.knowledge_categories.length} onChange={(e) => e.target.checked && set("knowledge_categories", [])} />All</label>
                  {categories.map((c) => (
                    <label key={c} className="flex items-center gap-2 text-sm">
                      <Checkbox disabled={!manage} checked={form.knowledge_categories.includes(c)}
                        onChange={(e) => set("knowledge_categories", e.target.checked ? [...form.knowledge_categories, c] : form.knowledge_categories.filter((x) => x !== c))} />{c}
                    </label>
                  ))}
                </div>
              )}
            </div>
            <div className="flex flex-wrap gap-x-6 gap-y-2">
              <label className="flex items-center gap-2 text-sm"><Checkbox disabled={!manage} checked={form.enabled_features.attachments !== false} onChange={(e) => set("enabled_features", { ...form.enabled_features, attachments: e.target.checked })} />Visitors can attach files</label>
              <label className="flex items-center gap-2 text-sm"><Checkbox disabled={!manage} checked={form.enabled_features.human_escalation !== false} onChange={(e) => set("enabled_features", { ...form.enabled_features, human_escalation: e.target.checked })} />&ldquo;Talk to a person&rdquo; button</label>
              <label className="flex items-center gap-2 text-sm"><Checkbox disabled={!manage} checked={form.enabled_features.hosted_page !== false} onChange={(e) => set("enabled_features", { ...form.enabled_features, hosted_page: e.target.checked })} />Public support page (shareable link)</label>
            </div>
            <Field label="Escalation contact (optional)" htmlFor="w-esc" error={errors.escalation_contact} hint="Shown to visitors who ask for a person outside business hours.">
              <Input id="w-esc" type="email" placeholder="help@yourstore.com" value={form.escalation_contact ?? ""} disabled={!manage} onChange={(e) => set("escalation_contact", e.target.value)} />
            </Field>
            <div>
              <p className="mb-1.5 text-sm font-medium">Business hours</p>
              <p className="mb-2 text-xs text-muted-foreground">Used to tell visitors whether a person is available. Leave every day unchecked to stay open 24/7. Times use the workspace time zone.</p>
              <div className="space-y-1.5">
                {DAYS.map(([day, label]) => {
                  const r = form.business_hours[day]?.[0];
                  return (
                    <div key={day} className="flex items-center gap-3 text-sm">
                      <label className="flex w-20 items-center gap-2"><Checkbox disabled={!manage} checked={!!r} onChange={(e) => {
                        const next = { ...form.business_hours };
                        if (e.target.checked) next[day] = [["09:00", "17:00"]]; else delete next[day];
                        set("business_hours", next);
                      }} />{label}</label>
                      {r ? (
                        <>
                          <Input type="time" aria-label={`${label} opens`} className="w-32" value={r[0]} disabled={!manage} onChange={(e) => set("business_hours", { ...form.business_hours, [day]: [[e.target.value, r[1]]] })} />
                          <span className="text-muted-foreground">to</span>
                          <Input type="time" aria-label={`${label} closes`} className="w-32" value={r[1]} disabled={!manage} onChange={(e) => set("business_hours", { ...form.business_hours, [day]: [[r[0], e.target.value]] })} />
                        </>
                      ) : <span className="text-muted-foreground">{Object.keys(form.business_hours).length ? "Closed" : "Open 24 hours"}</span>}
                    </div>
                  );
                })}
              </div>
              {errors.business_hours && <p className="mt-1 text-xs text-danger">{errors.business_hours}</p>}
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardHeader><CardTitle>Security</CardTitle><CardDescription>The server only accepts chats from these websites, so a copied key won&apos;t work elsewhere.</CardDescription></CardHeader>
          <CardContent className="space-y-4">
            <Field label="Allowed websites" htmlFor="w-origins" error={errors.allowed_origins} hint="One per line, e.g. https://www.yourstore.com or https://*.yourstore.com. The dashboard preview is always allowed as a test.">
              <Textarea id="w-origins" rows={3} className="font-mono text-xs" value={originsText} disabled={!manage} placeholder="https://www.yourstore.com" onChange={(e) => setOriginsText(e.target.value)} />
            </Field>
            <Field label="Messages per visitor per minute" htmlFor="w-rate" error={errors.rate_limit_per_minute}>
              <Input id="w-rate" type="number" min={3} max={120} className="w-32" value={form.rate_limit_per_minute} disabled={!manage} onChange={(e) => set("rate_limit_per_minute", Number(e.target.value))} />
            </Field>
          </CardContent>
        </Card>

        {manage && (
          <div className="sticky bottom-0 -mx-1 flex items-center gap-3 border-t border-border bg-background/95 px-1 py-3 backdrop-blur">
            <Button type="submit" disabled={save.isPending || !dirty}>{save.isPending ? "Saving…" : "Save settings"}</Button>
            {dirty && <Button type="button" variant="ghost" onClick={() => { setForm(w.config); setOriginsText(w.config.allowed_origins.join("\n")); setErrors({}); }}>Discard changes</Button>}
            {!dirty && <span className="text-xs text-muted-foreground">All changes saved</span>}
          </div>
        )}
      </form>

      <div className="space-y-6">
        <Card>
          <CardHeader className="flex-row items-center justify-between gap-2">
            <div><CardTitle>Preview</CardTitle><CardDescription>Real chats, labelled as tests.</CardDescription></div>
            <Button variant="ghost" size="sm" onClick={() => { setReset(true); setPreviewKey((k) => k + 1); }}><RotateCcw className="size-4" />Start over</Button>
          </CardHeader>
          <CardContent>
            {dirty && <p className="mb-2 text-xs text-warning">Save to see your changes in the preview.</p>}
            <iframe key={previewKey} title="Widget preview" className="h-[560px] w-full rounded-lg border border-border bg-slate-100"
              src={`/widget-preview.html?key=${encodeURIComponent(w.public_key)}${reset ? "&reset=1" : ""}`}
              onLoad={() => setReset(false)} />
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Public support page</CardTitle>
            <CardDescription>No website needed: share this link in emails, on social media, in a QR code or on invoices. Customers chat with the same AI and team.</CardDescription>
          </CardHeader>
          <CardContent className="space-y-3 text-sm">
            {!w.config.is_enabled || w.config.enabled_features.hosted_page === false ? (
              <p className="text-warning">{!w.config.is_enabled ? "Chat is turned off, so this page won't load." : "This page is turned off under Features."}</p>
            ) : w.config.test_mode ? (
              <p className="text-muted-foreground">Test mode is on: chats from this page are marked as test and left out of analytics.</p>
            ) : null}
            <div className="flex gap-2">
              <Input readOnly value={w.hosted_url} aria-label="Support page link" className="font-mono text-xs" onFocus={(e) => e.currentTarget.select()} />
              <Button variant="secondary" size="icon" aria-label="Copy link" onClick={() => copy(w.hosted_url, "Link")}><Copy className="size-4" /></Button>
            </div>
            <a className="inline-flex items-center gap-1 text-xs text-accent hover:underline" href={w.hosted_url} target="_blank" rel="noreferrer">Open the support page<ExternalLink className="size-3" /></a>
          </CardContent>
        </Card>

        <Card>
          <CardHeader><CardTitle>Install</CardTitle></CardHeader>
          <CardContent className="space-y-3 text-sm">
            <ol className="list-decimal space-y-1 pl-5 text-muted-foreground">
              <li>Add your website under <em>Allowed websites</em> and save.</li>
              <li>Paste this before <code>&lt;/body&gt;</code> on every page.</li>
              <li>Turn off test mode when you&apos;re ready to go live.</li>
            </ol>
            <div className="relative">
              <pre className="overflow-x-auto rounded-lg bg-slate-900 p-3 pr-12 text-xs text-slate-100"><code>{w.snippet}</code></pre>
              <Button variant="secondary" size="icon-sm" className="absolute right-2 top-2" aria-label="Copy snippet" onClick={() => copy(w.snippet, "Snippet")}><Copy className="size-4" /></Button>
            </div>
            <p className="text-xs text-muted-foreground">Public key <code className="rounded bg-surface-muted px-1">{w.public_key}</code> — safe to publish; it only identifies your workspace.</p>
            <a className="inline-flex items-center gap-1 text-xs text-accent hover:underline" href={`/widget-preview.html?key=${encodeURIComponent(w.public_key)}`} target="_blank" rel="noreferrer">Open the test page in a new tab<ExternalLink className="size-3" /></a>
          </CardContent>
        </Card>

        <Card>
          <CardHeader><CardTitle className="flex items-center gap-2"><KeyRound className="size-4" />Signed-in visitors</CardTitle>
            <CardDescription>Link chats to customer accounts only when your server vouches for them.</CardDescription></CardHeader>
          <CardContent className="space-y-3 text-sm">
            <p className="text-muted-foreground">
              Call <code>ResolveAI.identify(&#123; user_id, signature &#125;)</code> where <code>signature</code> is HMAC-SHA256 of the user id with your identity secret, computed on your server.
              Names and emails typed by visitors are kept as unverified claims and never merged into existing customers.
            </p>
            {secret ? (
              <div className="space-y-1">
                <div className="flex gap-2"><Input readOnly value={secret} className="font-mono text-xs" aria-label="Identity secret" />
                  <Button variant="secondary" size="icon" aria-label="Copy secret" onClick={() => copy(secret, "Secret")}><Copy className="size-4" /></Button></div>
                <p className="text-xs text-warning">Store it on your server now: it won&apos;t be shown again.</p>
              </div>
            ) : manage ? (
              <div className="flex items-center gap-3">
                <Button variant="secondary" size="sm" onClick={() => (w.identity_verification.enabled ? setConfirmSecret(true) : rotate())}>
                  {w.identity_verification.enabled ? "Rotate secret" : "Generate secret"}
                </Button>
                <Badge tone={w.identity_verification.enabled ? "success" : "neutral"}>{w.identity_verification.enabled ? "On" : "Off"}</Badge>
              </div>
            ) : null}
          </CardContent>
        </Card>

        <Card>
          <CardHeader><CardTitle>Recent visitors</CardTitle></CardHeader>
          <CardContent>
            {w.recent_sessions.length === 0 ? <EmptyState icon={Users} title="No visitors yet" description="Sessions appear here once the widget loads on your site or in the preview." /> : (
              <ul className="divide-y divide-border text-sm">
                {w.recent_sessions.map((s) => (
                  <li key={s.id} className="flex items-center gap-2 py-2">
                    <div className="min-w-0 flex-1">
                      <p className="truncate">{s.origin || "Unknown site"} {s.test && <Badge className="ml-1">Test</Badge>} {s.blocked && <Badge tone="danger" className="ml-1">Blocked</Badge>}</p>
                      <p className="text-xs text-muted-foreground">{s.messages} message{s.messages === 1 ? "" : "s"} · {s.last_seen_at ? relativeTime(s.last_seen_at) : "—"}{s.language ? ` · ${s.language}` : ""}</p>
                    </div>
                    {s.conversation_id && <Button asChild variant="ghost" size="sm"><Link href={`/inbox?c=${s.conversation_id}`}>Open</Link></Button>}
                    {manage && <Button variant="ghost" size="sm" disabled={block.isPending} onClick={() => block.mutate({ id: s.id, blocked: !s.blocked })}>{s.blocked ? "Unblock" : "Block"}</Button>}
                  </li>
                ))}
              </ul>
            )}
          </CardContent>
        </Card>
      </div>
      <ConfirmDialog open={confirmSecret} onOpenChange={setConfirmSecret} confirmLabel="Rotate" destructive
        title="Rotate the identity secret?" description="Signatures made with the old secret stop working immediately. Update your server with the new one." onConfirm={rotate} />
    </div>
  );
}
