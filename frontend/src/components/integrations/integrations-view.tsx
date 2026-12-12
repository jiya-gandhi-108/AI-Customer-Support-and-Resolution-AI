"use client";

import { useQuery } from "@tanstack/react-query";
import { Plug } from "lucide-react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useState } from "react";
import { PageHeader } from "@/components/layout/page-header";
import { ProviderDialog, StatusBadge } from "@/components/integrations/provider-dialog";
import { WidgetPanel } from "@/components/integrations/widget-settings";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Skeleton } from "@/components/ui/skeleton";
import { api } from "@/lib/api";
import type { IntegrationCatalogue, IntegrationItem } from "@/lib/types";
import { cn } from "@/lib/utils";

const TABS = [["all", "All integrations"], ["widget", "Website widget"]] as const;

function Item({ item, onOpen }: { item: IntegrationItem; onOpen: () => void }) {
  const action = !item.available ? null : item.status === "disconnected" ? "Connect" : "Manage";
  return (
    <Card className={cn(!item.available && "opacity-70")}>
      <CardContent className="flex h-full flex-col gap-3 py-4">
        <div className="flex items-start justify-between gap-2">
          <p className="font-medium">{item.name}</p>
          <StatusBadge status={item.status} />
        </div>
        <p className="flex-1 text-sm text-muted-foreground">{item.description}</p>
        {item.detail && item.available && (
          <p className={cn("text-xs", item.status === "error" ? "text-danger" : "text-muted-foreground")}>{item.detail}</p>
        )}
        {action && <div><Button size="sm" variant={action === "Connect" ? "primary" : "secondary"} onClick={onOpen}>{action}</Button></div>}
      </CardContent>
    </Card>
  );
}

export function IntegrationsView() {
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const tab = params.get("tab") === "widget" ? "widget" : "all";
  const [open, setOpen] = useState<string | null>(null);
  const q = useQuery({ queryKey: ["integrations"], queryFn: () => api<IntegrationCatalogue>("/integrations") });
  const go = (t: string) => router.replace(t === "all" ? pathname : `${pathname}?tab=${t}`, { scroll: false });

  return (
    <>
      <PageHeader title="Integrations" description="Connect your store, CRM and email, and put the chat widget on your website." />
      <div className="mb-6 flex gap-1 border-b border-border" role="tablist">
        {TABS.map(([k, label]) => (
          <button key={k} role="tab" aria-selected={tab === k} onClick={() => go(k)}
            className={cn("-mb-px border-b-2 px-3 py-2 text-sm font-medium", tab === k ? "border-accent text-foreground" : "border-transparent text-muted-foreground hover:text-foreground")}>
            {label}
          </button>
        ))}
      </div>
      {tab === "widget" ? <WidgetPanel /> : q.isError ? <ErrorState error={q.error} onRetry={() => q.refetch()} /> : !q.data ? (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">{Array.from({ length: 6 }).map((_, i) => <Skeleton key={i} className="h-40" />)}</div>
      ) : q.data.items.length === 0 ? <EmptyState icon={Plug} title="No integrations" description="Nothing to connect yet." /> : (
        <div className="space-y-8">
          {Object.entries(q.data.categories).map(([cat, label]) => {
            const items = q.data.items.filter((i) => i.category === cat);
            if (!items.length) return null;
            return (
              <section key={cat}>
                <h2 className="mb-3 text-sm font-semibold text-muted-foreground">{label}</h2>
                <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
                  {items.map((i) => <Item key={i.provider} item={i} onOpen={() => (i.provider === "widget" ? go("widget") : setOpen(i.provider))} />)}
                </div>
              </section>
            );
          })}
        </div>
      )}
      <ProviderDialog provider={open} open={!!open} onOpenChange={(o) => !o && setOpen(null)} />
    </>
  );
}
