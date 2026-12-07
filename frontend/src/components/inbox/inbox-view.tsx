"use client";

import { useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, MessageSquare, Sparkles } from "lucide-react";
import { useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { ConversationList, EMPTY_FILTERS, type Folder, type ListFilters } from "@/components/inbox/conversation-list";
import { CopilotPanel } from "@/components/ai/copilot-panel";
import { ConversationPane } from "@/components/inbox/conversation-pane";
import { CustomerContext } from "@/components/inbox/customer-context";
import { EmptyState } from "@/components/ui/empty-state";
import { useRealtime } from "@/lib/realtime";
import { cn } from "@/lib/utils";

export function InboxView() {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const qc = useQueryClient();
  const folder = (params.get("folder") ?? "all") as Folder;
  const selected = params.get("c");
  const [side, setSide] = useState<"customer" | "copilot">("customer");
  const filters: ListFilters = Object.fromEntries(
    Object.keys(EMPTY_FILTERS).map((k) => [k, params.get(k) ?? ""]),
  ) as ListFilters;

  const setParams = (u: Record<string, string | null>) => {
    const next = new URLSearchParams(params.toString());
    Object.entries(u).forEach(([k, v]) => (v ? next.set(k, v) : next.delete(k)));
    router.replace(`${pathname}?${next}`, { scroll: false });
  };

  useRealtime((e) => {
    if (e.event === "message.created" || e.event.startsWith("conversation.")) {
      qc.invalidateQueries({ queryKey: ["conversations", "list"] });
      qc.invalidateQueries({ queryKey: ["conversations", "counts"] });
    }
  });

  return (
    <div className="-mx-4 -my-6 grid h-[calc(100vh-3.5rem)] min-h-0 grid-cols-1 md:-mx-8 md:grid-cols-[300px_1fr] xl:grid-cols-[320px_1fr_320px]">
      <aside className={cn("min-h-0 border-r border-border bg-surface", selected && "hidden md:block")} aria-label="Conversations">
        <ConversationList
          folder={folder}
          onFolder={(f) => setParams({ folder: f === "all" ? null : f })}
          selectedId={selected}
          onSelect={(id) => setParams({ c: id })}
          filters={filters}
          onFilters={(f) => setParams(Object.fromEntries(Object.entries(f).map(([k, v]) => [k, v || null])))}
        />
      </aside>
      <section className={cn("min-h-0 bg-surface", !selected && "hidden md:block")} aria-label="Conversation">
        {selected ? (
          <div className="flex h-full min-h-0 flex-col">
            <button className="flex items-center gap-1 border-b border-border px-4 py-2 text-sm text-muted-foreground md:hidden" onClick={() => setParams({ c: null })}>
              <ArrowLeft className="size-4" /> Back
            </button>
            <div className="min-h-0 flex-1"><ConversationPane key={selected} id={selected} /></div>
          </div>
        ) : (
          <EmptyState icon={MessageSquare} title="Select a conversation" description="Pick a conversation from the list to read and reply." className="h-full" />
        )}
      </section>
      <aside className="hidden min-h-0 flex-col border-l border-border bg-surface xl:flex" aria-label="Customer context and Copilot">
        {selected ? (
          <>
            <div role="tablist" aria-label="Side panel" className="flex shrink-0 gap-1 border-b border-border px-3 py-2">
              {([["customer", "Customer"], ["copilot", "Copilot"]] as const).map(([k, label]) => (
                <button key={k} role="tab" aria-selected={side === k} onClick={() => setSide(k)}
                  className={cn("rounded-md px-2.5 py-1 text-xs font-medium", side === k ? "bg-accent-soft text-accent" : "text-muted-foreground hover:text-foreground")}>
                  {k === "copilot" && <Sparkles className="mr-1 inline size-3" />}{label}
                </button>
              ))}
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto">
              {side === "customer" ? <CustomerContext key={selected} conversationId={selected} /> : <CopilotPanel key={selected} conversationId={selected} />}
            </div>
          </>
        ) : <p className="p-4 text-sm text-muted-foreground">Customer details appear here.</p>}
      </aside>
    </div>
  );
}
