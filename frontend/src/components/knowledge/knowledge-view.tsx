"use client";

import { keepPreviousData, useMutation, useQuery } from "@tanstack/react-query";
import { BookOpen, FilePlus2, MessageSquarePlus, RefreshCw, Search } from "lucide-react";
import { useState } from "react";
import { GapsView } from "@/components/knowledge/gaps-view";
import { DocumentDialog, FAQDialog, StatusBadge, UploadDialog } from "@/components/knowledge/knowledge-dialogs";
import { PageHeader } from "@/components/layout/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { ConfirmDialog } from "@/components/ui/confirm";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Input, Select } from "@/components/ui/input";
import { Pagination } from "@/components/ui/pagination";
import { Skeleton, TableSkeleton } from "@/components/ui/skeleton";
import { useToast } from "@/components/ui/toast";
import { api, errorMessage } from "@/lib/api";
import { useSession } from "@/lib/auth";
import { humanize, relativeTime } from "@/lib/format";
import { useRealtime } from "@/lib/realtime";
import type { Gap, KnowledgeDoc, KnowledgeStats, Page, SearchResult } from "@/lib/types";
import { useQueryClient } from "@tanstack/react-query";

function Playground() {
  const toast = useToast();
  const [query, setQuery] = useState("");
  const search = useMutation({
    mutationFn: () => api<{ threshold: number; min_coverage: number; embedding_model: string; results: SearchResult[] }>("/knowledge/search", { method: "POST", body: { query, k: 5 } }),
    onError: (e) => toast.error(errorMessage(e)),
  });
  const data = search.data;
  return (
    <Card>
      <CardHeader>
        <CardTitle>Retrieval playground</CardTitle>
        <CardDescription>Ask what a customer might ask. This runs the same hybrid search the AI uses, with every score shown.</CardDescription>
      </CardHeader>
      <CardContent>
        <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); if (query.trim().length >= 2) search.mutate(); }}>
          <div className="relative flex-1">
            <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
            <Input aria-label="Test query" className="pl-9" placeholder="e.g. who pays for international return shipping?" value={query} onChange={(e) => setQuery(e.target.value)} />
          </div>
          <Button type="submit" disabled={search.isPending || query.trim().length < 2}>Search</Button>
        </form>
        {data && (
          <div className="mt-4 space-y-2">
            <p className="text-xs text-muted-foreground">Relevant = score ≥ {data.threshold} and covers ≥ {Math.round(data.min_coverage * 100)}% of your terms (or a strong semantic match) · embeddings: {data.embedding_model}</p>
            {data.results.length === 0 ? <p className="text-sm text-muted-foreground">No matching knowledge. The AI would hand this question to a person.</p> :
              data.results.map((r) => (
                <div key={r.chunk_id} className={`rounded-md border p-3 text-sm ${r.relevant ? "border-emerald-200" : "border-border opacity-70"}`}>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-medium">{r.document_title} <span className="text-muted-foreground">› {(r.heading_path ?? "").split(" > ").slice(1).join(" › ")}</span></span>
                    <span className="flex gap-1 text-[11px] tabular-nums">
                      <Badge tone={r.relevant ? "success" : "neutral"}>score {r.score.toFixed(2)}</Badge>
                      <Badge>semantic {r.semantic.toFixed(2)}</Badge><Badge>keyword {r.keyword.toFixed(2)}</Badge><Badge>coverage {r.coverage.toFixed(2)}</Badge>
                    </span>
                  </div>
                  <p className="mt-1 text-muted-foreground">{r.snippet}</p>
                </div>
              ))}
          </div>
        )}
      </CardContent>
    </Card>
  );
}

export function KnowledgeView() {
  const { can } = useSession();
  const qc = useQueryClient();
  const [uploading, setUploading] = useState(false);
  const [faq, setFaq] = useState(false);
  const [openId, setOpenId] = useState<string | null>(null);
  const [f, setF] = useState({ q: "", status: "", doc_type: "", page: 1 });
  const docs = useQuery({
    queryKey: ["knowledge", "docs", f],
    queryFn: () => api<Page<KnowledgeDoc>>("/knowledge/documents", { query: { ...f, page_size: 20 } }),
    placeholderData: keepPreviousData,
    refetchInterval: (q) => (q.state.data?.items.some((d) => ["uploaded", "processing"].includes(d.status)) ? 2000 : false),
  });
  const stats = useQuery({ queryKey: ["knowledge", "stats"], queryFn: () => api<KnowledgeStats>("/knowledge/stats") });
  useRealtime((e) => { if (e.event === "knowledge.updated") qc.invalidateQueries({ queryKey: ["knowledge"] }); });
  const s = stats.data;
  const items = docs.data?.items ?? [];
  const [tab, setTab] = useState<"documents" | "gaps">("documents");
  const [confirmReindex, setConfirmReindex] = useState(false);
  const toast = useToast();
  const reindex = useMutation({
    mutationFn: () => api<{ status: string; embedding_model: string }>("/knowledge/reindex", { method: "POST" }),
    onSuccess: (r) => toast.success(`Rebuilding the index with ${r.embedding_model}. Search keeps working meanwhile.`),
    onError: (e) => toast.error(errorMessage(e)),
  });
  const gapCount = useQuery({ queryKey: ["gaps", "list", { signal: "", status: "", page: 1 }], queryFn: () => api<Page<Gap>>("/knowledge/gaps", { query: { page: 1, page_size: 10 } }) });

  return (
    <>
      <PageHeader title="Knowledge Base" description="Documents the AI answers from. It never invents policies: no relevant source means a hand-off."
        actions={can("knowledge:write") && tab === "documents" ? (
          <>
            {can("knowledge:publish") && (
              <Button variant="ghost" disabled={reindex.isPending} onClick={() => setConfirmReindex(true)}
                title="Re-embed every document with the current embedding model (needed after adding or changing the AI provider key)">
                <RefreshCw className={reindex.isPending ? "animate-spin" : undefined} />Rebuild search index
              </Button>
            )}
            <Button variant="secondary" onClick={() => setFaq(true)}><MessageSquarePlus />Add FAQ</Button>
            <Button onClick={() => setUploading(true)}><FilePlus2 />Upload</Button>
          </>
        ) : undefined} />
      <ConfirmDialog open={confirmReindex} onOpenChange={setConfirmReindex} confirmLabel="Rebuild"
        title="Rebuild the search index?"
        description="Every document is re-embedded with the current model. Do this after adding or changing the AI provider key. It runs in the background."
        onConfirm={async () => { await reindex.mutateAsync(); }} />

      <div role="tablist" aria-label="Knowledge Base sections" className="mb-5 inline-flex rounded-md border border-border bg-surface-muted p-0.5">
        {([["documents", "Documents"], ["gaps", "Knowledge gaps"]] as const).map(([k, label]) => (
          <button key={k} role="tab" aria-selected={tab === k} onClick={() => setTab(k)}
            className={`rounded px-3 py-1 text-sm font-medium ${tab === k ? "bg-surface shadow-sm" : "text-muted-foreground hover:text-foreground"}`}>
            {label}{k === "gaps" && !!gapCount.data?.total && <span className="ml-1.5 rounded-full bg-danger px-1.5 text-[10px] font-semibold text-white">{gapCount.data.total}</span>}
          </button>
        ))}
      </div>

      {tab === "gaps" ? <GapsView /> : <>
      <div className="mb-6 grid grid-cols-2 gap-4 lg:grid-cols-4">
        {[
          ["Indexed documents", s?.documents_by_status.indexed ?? 0],
          ["Searchable chunks", s?.chunks ?? 0],
          ["Failed", s?.documents_by_status.failed ?? 0],
          ["Retrieval mode", s ? (s.semantic ? "Semantic + keyword" : "Lexical + keyword") : "—"],
        ].map(([label, value]) => (
          <Card key={label as string}><CardContent className="py-4"><p className="text-xs text-muted-foreground">{label}</p>
            {stats.isPending ? <Skeleton className="mt-1 h-7 w-16" /> : <p className="mt-1 text-lg font-semibold">{value}</p>}</CardContent></Card>
        ))}
      </div>
      {s && !s.semantic && (
        <p className="mb-4 rounded-md bg-warning-soft px-3 py-2 text-xs text-amber-800">
          No Gemini key is configured, so embeddings use an offline hashing model (word overlap rather than meaning). Add GEMINI_API_KEY, then re-index for semantic search.
        </p>
      )}

      <div className="grid gap-6 xl:grid-cols-[1fr_380px]">
        <Card>
          <div className="flex flex-wrap gap-2 border-b border-border p-3">
            <Input aria-label="Search documents" placeholder="Search titles" className="min-w-48 flex-1" value={f.q} onChange={(e) => setF({ ...f, q: e.target.value, page: 1 })} />
            <Select aria-label="Status" className="w-36" value={f.status} onChange={(e) => setF({ ...f, status: e.target.value, page: 1 })}>
              <option value="">All statuses</option>
              {["indexed", "processing", "failed", "inactive"].map((x) => <option key={x} value={x}>{humanize(x)}</option>)}
            </Select>
            <Select aria-label="Type" className="w-32" value={f.doc_type} onChange={(e) => setF({ ...f, doc_type: e.target.value, page: 1 })}>
              <option value="">All types</option>
              {["pdf", "docx", "txt", "csv", "markdown", "html", "faq"].map((x) => <option key={x} value={x}>{x.toUpperCase()}</option>)}
            </Select>
          </div>
          {docs.isPending ? <TableSkeleton /> : docs.isError ? <ErrorState error={docs.error} onRetry={() => docs.refetch()} /> :
            items.length === 0 ? <EmptyState icon={BookOpen} title="No documents yet" description="Upload policies, FAQs and guides. The AI only answers from what is here." /> : (
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead className="border-b border-border bg-surface-muted/60 text-left text-xs font-medium text-muted-foreground">
                    <tr><th className="px-4 py-2.5">Document</th><th className="px-4 py-2.5">Status</th><th className="px-4 py-2.5">Category</th>
                      <th className="px-4 py-2.5 text-right">Chunks</th><th className="px-4 py-2.5 text-right">Retrieved</th><th className="px-4 py-2.5">Updated</th></tr>
                  </thead>
                  <tbody className="divide-y divide-border">
                    {items.map((d) => (
                      <tr key={d.id} className="cursor-pointer hover:bg-surface-muted/50" onClick={() => setOpenId(d.id)}>
                        <td className="px-4 py-2.5">
                          <p className="font-medium">{d.title}</p>
                          <p className="text-xs text-muted-foreground">{d.doc_type.toUpperCase()} · v{d.version}{d.file_name ? ` · ${d.file_name}` : ""}</p>
                        </td>
                        <td className="px-4 py-2.5"><StatusBadge status={d.status} /></td>
                        <td className="px-4 py-2.5 text-muted-foreground">{d.category ?? "—"}</td>
                        <td className="px-4 py-2.5 text-right tabular-nums">{d.chunk_count}</td>
                        <td className="px-4 py-2.5 text-right tabular-nums">{d.retrieval_count}</td>
                        <td className="px-4 py-2.5 text-muted-foreground">{relativeTime(d.updated_at)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          {docs.data && docs.data.total > 0 && <Pagination page={f.page} pageSize={20} total={docs.data.total} onPage={(p) => setF({ ...f, page: p })} />}
        </Card>
        <div className="space-y-6">
          <Playground />
          {!!s?.most_retrieved.length && (
            <Card>
              <CardHeader><CardTitle>Most used by the AI</CardTitle></CardHeader>
              <CardContent><ul className="space-y-1.5 text-sm">{s.most_retrieved.map((m) => (
                <li key={m.id} className="flex justify-between"><button className="truncate text-left hover:text-accent" onClick={() => setOpenId(m.id)}>{m.title}</button><span className="tabular-nums text-muted-foreground">{m.retrievals}</span></li>
              ))}</ul></CardContent>
            </Card>
          )}
        </div>
      </div>
      </>}
      <UploadDialog open={uploading} onOpenChange={setUploading} />
      <FAQDialog open={faq} onOpenChange={setFaq} />
      <DocumentDialog id={openId} onClose={() => setOpenId(null)} />
    </>
  );
}
