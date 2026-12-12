"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Copy, RefreshCw, XCircle } from "lucide-react";
import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { ErrorState } from "@/components/ui/error-state";
import { Field, Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { useToast } from "@/components/ui/toast";
import { api, errorMessage } from "@/lib/api";
import { useSession } from "@/lib/auth";
import { dateTime, humanize, relativeTime } from "@/lib/format";
import type { IntegrationDetail, IntegrationStatus } from "@/lib/types";

export function StatusBadge({ status }: { status: IntegrationStatus }) {
  const tone = status === "connected" ? "success" : status === "error" ? "danger" : status === "syncing" ? "accent" : "neutral";
  const label = status === "unavailable" ? "Not available yet" : humanize(status);
  return <Badge tone={tone}>{label}</Badge>;
}

export function statsLine(stats: Record<string, number>): string {
  const parts = Object.entries(stats).filter(([, v]) => v).map(([k, v]) => `${v} ${humanize(k).toLowerCase()}`);
  return parts.length ? parts.join(", ") : "Nothing new";
}

export function ProviderDialog({ provider, open, onOpenChange }: { provider: string | null; open: boolean; onOpenChange: (o: boolean) => void }) {
  const q = useQuery({
    queryKey: ["integration", provider],
    queryFn: () => api<IntegrationDetail>(`/integrations/${provider}`),
    enabled: open && !!provider,
  });
  const d = q.data;
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent title={d?.name ?? "Integration"} description={d?.description} className="max-w-2xl">
        {q.isError ? <ErrorState error={q.error} onRetry={() => q.refetch()} /> : !d ? (
          <div className="space-y-3"><Skeleton className="h-6 w-40" /><Skeleton className="h-24" /><Skeleton className="h-24" /></div>
        ) : <ProviderBody key={d.provider} d={d} />}
      </DialogContent>
    </Dialog>
  );
}

/** Mounted fresh each time the dialog opens, so typed secrets and one-time values never linger. */
function ProviderBody({ d }: { d: IntegrationDetail }) {
  const provider = d.provider;
  const qc = useQueryClient();
  const toast = useToast();
  const { can } = useSession();
  const manage = can("integrations:manage");
  const [values, setValues] = useState<Record<string, string>>(
    () => Object.fromEntries(d.fields.filter((f) => !f.secret).map((f) => [f.key, d.config[f.key] ?? ""])),
  );
  const [confirm, setConfirm] = useState(false);
  const [inboundUrl, setInboundUrl] = useState<string | null>(null);
  const [result, setResult] = useState<{ ok: boolean; detail: string } | null>(null);

  const refresh = (next: IntegrationDetail) => {
    qc.setQueryData(["integration", provider], next);
    qc.invalidateQueries({ queryKey: ["integrations"] });
  };
  const save = useMutation({
    mutationFn: () => {
      const config: Record<string, string> = {};
      const secrets: Record<string, string> = {};
      for (const f of d.fields) {
        const v = (values[f.key] ?? "").trim();
        if (f.secret) { if (v) secrets[f.key] = v; } else config[f.key] = v;
      }
      return api<IntegrationDetail>(`/integrations/${provider}`, { method: "PUT", body: { config, secrets } });
    },
    onSuccess: (r) => {
      refresh(r);
      setValues((v) => Object.fromEntries(Object.entries(v).filter(([k]) => !r.fields.find((f) => f.key === k)?.secret)));
      setResult(r.test ?? null);
      if (r.test?.ok) toast.success(`${r.name} connected`); else toast.error(r.test?.detail ?? "Saved, but the connection test failed");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const test = useMutation({
    mutationFn: () => api<IntegrationDetail>(`/integrations/${provider}/test`, { method: "POST" }),
    onSuccess: (r) => { refresh(r); setResult(r.test ?? null); },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const sync = useMutation({
    mutationFn: () => api<IntegrationDetail>(`/integrations/${provider}/sync`, { method: "POST" }),
    onSuccess: (r) => {
      refresh(r);
      qc.invalidateQueries({ queryKey: ["customers"] });
      if (r.sync?.ok) toast.success(`Sync finished: ${statsLine(r.sync.stats)}`); else toast.error(r.last_error ?? "Sync failed");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const disconnect = async () => {
    try {
      refresh(await api<IntegrationDetail>(`/integrations/${provider}`, { method: "DELETE" }));
      toast.success("Disconnected. Stored credentials were deleted.");
    } catch (e) { toast.error(errorMessage(e)); }
  };
  const inbound = useMutation({
    mutationFn: () => api<{ url: string }>("/integrations/email/inbound-token", { method: "POST" }),
    onSuccess: (r) => { setInboundUrl(r.url); qc.invalidateQueries({ queryKey: ["integration", provider] }); },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const connected = d?.status === "connected";
  const configured = d && (d.status !== "disconnected" || Object.values(d.secrets).some((s) => s.set));
  return (
    <>
          <div className="space-y-6">
            <div className="flex flex-wrap items-center gap-3 text-sm">
              <StatusBadge status={d.status} />
              <span className="text-muted-foreground">
                {d.last_sync_at ? `Last sync ${relativeTime(d.last_sync_at)}` : d.can_sync ? "Never synced" : "No sync for this integration"}
              </span>
            </div>
            {d.status === "error" && d.last_error && (
              <div className="rounded-lg border border-red-200 bg-danger-soft px-3 py-2 text-sm text-danger">{d.last_error}</div>
            )}

            <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
              {d.fields.map((f) => {
                const s = d.secrets[f.key];
                return (
                  <Field key={f.key} label={`${f.label}${f.required ? "" : " (optional)"}`} htmlFor={`f-${f.key}`}
                    hint={f.secret && s?.set ? `Saved (${s.hint}). Leave blank to keep it.` : f.help ?? undefined}>
                    <Input id={`f-${f.key}`} type={f.secret ? "password" : "text"} autoComplete={f.secret ? "new-password" : "off"}
                      placeholder={f.secret && s?.set ? "••••••••" : f.placeholder ?? undefined}
                      value={values[f.key] ?? ""} disabled={!manage}
                      onChange={(e) => setValues((v) => ({ ...v, [f.key]: e.target.value }))} />
                  </Field>
                );
              })}
              {manage && (
                <div className="flex flex-wrap gap-2">
                  <Button type="submit" disabled={save.isPending}>{save.isPending ? "Saving and testing…" : configured ? "Save and test" : "Connect"}</Button>
                  {configured && <Button type="button" variant="secondary" disabled={test.isPending} onClick={() => test.mutate()}>{test.isPending ? "Testing…" : "Test connection"}</Button>}
                  {d.can_sync && connected && (
                    <Button type="button" variant="secondary" disabled={sync.isPending} onClick={() => sync.mutate()}>
                      <RefreshCw className={sync.isPending ? "size-4 animate-spin" : "size-4"} />{sync.isPending ? "Syncing…" : "Sync now"}
                    </Button>
                  )}
                  {configured && <Button type="button" variant="ghost" className="text-danger" onClick={() => setConfirm(true)}>Disconnect</Button>}
                </div>
              )}
              {!manage && <p className="text-xs text-muted-foreground">Only admins can change integrations.</p>}
              {result && (
                <p className={`flex items-center gap-1.5 text-sm ${result.ok ? "text-success" : "text-danger"}`} role="status">
                  {result.ok ? <CheckCircle2 className="size-4" /> : <XCircle className="size-4" />}{result.detail}
                </p>
              )}
            </form>

            {d.provider === "email" && manage && (
              <section className="rounded-lg border border-border p-4">
                <h4 className="text-sm font-medium">Incoming email</h4>
                <p className="mt-1 text-xs text-muted-foreground">
                  Point your mail provider&apos;s inbound webhook (Postmark, SendGrid, Mailgun or a forwarding rule) at this private address.
                  Each email becomes a conversation; replies thread by Message-ID. Pass <code>sender_authenticated</code> from your provider&apos;s SPF/DKIM check so spoofed senders are kept apart from real customers.
                </p>
                {inboundUrl ? (
                  <div className="mt-3 space-y-1">
                    <div className="flex gap-2">
                      <Input readOnly value={inboundUrl} className="font-mono text-xs" aria-label="Inbound webhook address" />
                      <Button variant="secondary" size="icon" aria-label="Copy address" onClick={() => { navigator.clipboard.writeText(inboundUrl); toast.success("Copied"); }}><Copy className="size-4" /></Button>
                    </div>
                    <p className="text-xs text-warning">Copy it now: it won&apos;t be shown again.</p>
                  </div>
                ) : (
                  <div className="mt-3 flex items-center gap-3">
                    <Button variant="secondary" size="sm" disabled={inbound.isPending} onClick={() => inbound.mutate()}>
                      {d.inbound?.configured ? "Replace address" : "Create inbound address"}
                    </Button>
                    {d.inbound?.configured && <span className="text-xs text-muted-foreground">An address is active. Replacing it stops the old one.</span>}
                  </div>
                )}
              </section>
            )}

            <section>
              <h4 className="mb-2 text-sm font-medium">History</h4>
              {d.history.length === 0 ? <p className="text-sm text-muted-foreground">No activity yet.</p> : (
                <ul className="max-h-56 divide-y divide-border overflow-y-auto rounded-lg border border-border text-sm">
                  {d.history.map((h, i) => (
                    <li key={i} className="flex items-start gap-3 px-3 py-2">
                      {h.ok ? <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-success" /> : <XCircle className="mt-0.5 size-4 shrink-0 text-danger" />}
                      <div className="min-w-0 flex-1">
                        <p><span className="font-medium">{humanize(h.kind)}</span> <span className="text-muted-foreground">· {h.detail}</span></p>
                        {Object.keys(h.stats).length > 0 && <p className="text-xs text-muted-foreground">{statsLine(h.stats)}</p>}
                      </div>
                      <time className="shrink-0 text-xs text-muted-foreground" title={dateTime(h.at)}>{relativeTime(h.at)}</time>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </div>
        <ConfirmDialog open={confirm} onOpenChange={setConfirm} destructive confirmLabel="Disconnect"
          title={`Disconnect ${d?.name ?? ""}?`}
          description="Stored credentials are deleted. Records already synced stay in ResolveAI." onConfirm={disconnect} />
    </>
  );
}
