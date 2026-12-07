"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FileUp, RefreshCw, Trash2, Upload } from "lucide-react";
import { useRef, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm";
import { Dialog, DialogContent, DialogFooter } from "@/components/ui/dialog";
import { ErrorState } from "@/components/ui/error-state";
import { Checkbox, Field, Input, Select, Textarea } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { useToast } from "@/components/ui/toast";
import { api, errorMessage, upload } from "@/lib/api";
import { useSession } from "@/lib/auth";
import { dateTime, humanize, languageName } from "@/lib/format";
import type { KnowledgeDoc, KnowledgeDocDetail } from "@/lib/types";

const LANGS = ["en", "hi", "es", "fr", "de", "pt", "ar"];
const ACCEPT = ".pdf,.docx,.txt,.csv,.md,.markdown,.html,.htm";

export function StatusBadge({ status }: { status: string }) {
  const tone = status === "indexed" ? "success" : status === "failed" ? "danger" : status === "inactive" ? "neutral" : "accent";
  return <Badge tone={tone}>{humanize(status)}</Badge>;
}

export function UploadDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const qc = useQueryClient();
  const toast = useToast();
  const fileRef = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [meta, setMeta] = useState({ title: "", category: "", language: "en", tags: "" });
  const mut = useMutation({
    mutationFn: () => {
      const fd = new FormData();
      fd.append("file", file!);
      if (meta.title) fd.append("title", meta.title);
      if (meta.category) fd.append("category", meta.category);
      fd.append("language", meta.language);
      fd.append("tags", meta.tags);
      return upload<KnowledgeDoc>("/knowledge/documents", fd);
    },
    onSuccess: (d) => {
      qc.invalidateQueries({ queryKey: ["knowledge"] });
      toast.success(`“${d.title}” uploaded — indexing now`);
      onOpenChange(false);
      setFile(null);
      setMeta({ title: "", category: "", language: "en", tags: "" });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent title="Upload document" description="PDF, DOCX, TXT, CSV, Markdown or HTML, up to 15 MB. The AI answers only from active documents.">
        <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); if (file) mut.mutate(); }}>
          <button type="button" onClick={() => fileRef.current?.click()}
            onDragOver={(e) => e.preventDefault()} onDrop={(e) => { e.preventDefault(); if (e.dataTransfer.files[0]) setFile(e.dataTransfer.files[0]); }}
            className="flex w-full flex-col items-center justify-center gap-2 rounded-lg border-2 border-dashed border-border-strong bg-surface-muted px-4 py-8 text-sm text-muted-foreground hover:border-accent">
            <FileUp className="size-6" />
            {file ? <span className="font-medium text-foreground">{file.name} · {(file.size / 1024).toFixed(0)} KB</span> : "Drop a file here or click to choose"}
          </button>
          <input ref={fileRef} type="file" accept={ACCEPT} className="hidden" aria-label="File" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
          <Field label="Title" htmlFor="kd-title" hint="Defaults to the file name"><Input id="kd-title" value={meta.title} onChange={(e) => setMeta({ ...meta, title: e.target.value })} /></Field>
          <div className="grid grid-cols-2 gap-3">
            <Field label="Category" htmlFor="kd-cat"><Input id="kd-cat" placeholder="e.g. returns" value={meta.category} onChange={(e) => setMeta({ ...meta, category: e.target.value })} /></Field>
            <Field label="Language" htmlFor="kd-lang">
              <Select id="kd-lang" value={meta.language} onChange={(e) => setMeta({ ...meta, language: e.target.value })}>
                {LANGS.map((l) => <option key={l} value={l}>{languageName(l)}</option>)}
              </Select>
            </Field>
          </div>
          <Field label="Tags" htmlFor="kd-tags" hint="Comma separated"><Input id="kd-tags" value={meta.tags} onChange={(e) => setMeta({ ...meta, tags: e.target.value })} /></Field>
          <DialogFooter>
            <Button type="button" variant="secondary" onClick={() => onOpenChange(false)}>Cancel</Button>
            <Button type="submit" disabled={!file || mut.isPending}><Upload />{mut.isPending ? "Uploading…" : "Upload"}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

export function FAQDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const qc = useQueryClient();
  const toast = useToast();
  const [form, setForm] = useState({ title: "", category: "", language: "en", content: "" });
  const mut = useMutation({
    mutationFn: () => api<KnowledgeDoc>("/knowledge/faqs", { method: "POST", body: { ...form, category: form.category || null } }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["knowledge"] }); toast.success("FAQ added — indexing now"); onOpenChange(false); setForm({ title: "", category: "", language: "en", content: "" }); },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent title="Add FAQ" description="Write question/answer pairs. Each pair is indexed on its own so answers are retrieved whole." className="max-w-xl">
        <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); mut.mutate(); }}>
          <Field label="Title" htmlFor="faq-title"><Input id="faq-title" value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} /></Field>
          <div className="grid grid-cols-2 gap-3">
            <Field label="Category" htmlFor="faq-cat"><Input id="faq-cat" value={form.category} onChange={(e) => setForm({ ...form, category: e.target.value })} /></Field>
            <Field label="Language" htmlFor="faq-lang">
              <Select id="faq-lang" value={form.language} onChange={(e) => setForm({ ...form, language: e.target.value })}>
                {LANGS.map((l) => <option key={l} value={l}>{languageName(l)}</option>)}
              </Select>
            </Field>
          </div>
          <Field label="Questions and answers" htmlFor="faq-content">
            <Textarea id="faq-content" className="min-h-48 font-mono text-xs" placeholder={"Q: Do you ship internationally?\nA: Yes, to 30 countries.\nQ: ...\nA: ..."}
              value={form.content} onChange={(e) => setForm({ ...form, content: e.target.value })} />
          </Field>
          <DialogFooter>
            <Button type="button" variant="secondary" onClick={() => onOpenChange(false)}>Cancel</Button>
            <Button type="submit" disabled={!form.title.trim() || form.content.trim().length < 5 || mut.isPending}>Add FAQ</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

export function DocumentDialog({ id, onClose }: { id: string | null; onClose: () => void }) {
  const qc = useQueryClient();
  const toast = useToast();
  const { can } = useSession();
  const fileRef = useRef<HTMLInputElement>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const doc = useQuery({ queryKey: ["knowledge", "doc", id], queryFn: () => api<KnowledgeDocDetail>(`/knowledge/documents/${id}`), enabled: !!id,
    refetchInterval: (q) => (q.state.data && ["uploaded", "processing"].includes(q.state.data.status) ? 1500 : false) });
  const refresh = () => qc.invalidateQueries({ queryKey: ["knowledge"] });
  const patch = useMutation({
    mutationFn: (body: Record<string, unknown>) => api(`/knowledge/documents/${id}`, { method: "PATCH", body }),
    onSuccess: () => { refresh(); toast.success("Document updated"); },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const reprocess = useMutation({
    mutationFn: () => api(`/knowledge/documents/${id}/reprocess`, { method: "POST" }),
    onSuccess: () => { refresh(); toast.success("Re-indexing…"); },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const newVersion = useMutation({
    mutationFn: (file: File) => { const fd = new FormData(); fd.append("file", file); return upload<KnowledgeDoc>(`/knowledge/documents/${id}/versions`, fd); },
    onSuccess: () => { refresh(); toast.success("New version uploaded; the previous one was deactivated"); onClose(); },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const d = doc.data;
  const editable = can("knowledge:write");
  return (
    <Dialog open={!!id} onOpenChange={(o) => !o && onClose()}>
      <DialogContent title={d?.title ?? "Document"} description={d ? `${humanize(d.doc_type)} · version ${d.version} · ${languageName(d.language)}` : undefined} className="max-w-3xl">
        {doc.isPending ? <Skeleton className="h-64" /> : doc.isError ? <ErrorState error={doc.error} /> : d && (
          <div className="space-y-5">
            <div className="flex flex-wrap items-center gap-2">
              <StatusBadge status={d.status} />
              {d.is_demo && <Badge tone="warning">Demo data</Badge>}
              <span className="text-xs text-muted-foreground">{d.chunk_count} chunks · retrieved {d.retrieval_count}× · updated {dateTime(d.updated_at)}</span>
            </div>
            {d.error && <p role="alert" className="rounded-md bg-danger-soft px-3 py-2 text-sm text-danger">{d.error}</p>}
            <div className="grid gap-3 sm:grid-cols-3">
              <Field label="Category" htmlFor="dd-cat"><Input id="dd-cat" defaultValue={d.category ?? ""} key={`c${d.id}`} disabled={!editable} onBlur={(e) => e.target.value !== (d.category ?? "") && patch.mutate({ category: e.target.value || null })} /></Field>
              <Field label="Language" htmlFor="dd-lang">
                <Select id="dd-lang" value={d.language} disabled={!editable} onChange={(e) => patch.mutate({ language: e.target.value })}>
                  {LANGS.map((l) => <option key={l} value={l}>{languageName(l)}</option>)}
                </Select>
              </Field>
              <label className="mt-7 flex items-center gap-2 text-sm">
                <Checkbox checked={d.is_active} disabled={!can("knowledge:publish") || patch.isPending} onChange={(e) => patch.mutate({ is_active: e.target.checked })} />
                Active (used by the AI)
              </label>
            </div>
            {editable && (
              <div className="flex flex-wrap gap-2">
                {d.doc_type !== "faq" && (
                  <>
                    <Button variant="secondary" size="sm" onClick={() => fileRef.current?.click()} disabled={newVersion.isPending}><Upload />Upload new version</Button>
                    <input ref={fileRef} type="file" accept={ACCEPT} className="hidden" aria-label="New version file" onChange={(e) => e.target.files?.[0] && newVersion.mutate(e.target.files[0])} />
                  </>
                )}
                <Button variant="secondary" size="sm" onClick={() => reprocess.mutate()} disabled={reprocess.isPending}><RefreshCw />Re-index</Button>
                {can("knowledge:publish") && <Button variant="ghost" size="sm" className="text-danger" onClick={() => setConfirmDelete(true)}><Trash2 />Delete version</Button>}
              </div>
            )}
            {d.versions.length > 1 && (
              <div>
                <p className="mb-1 text-sm font-medium">Versions</p>
                <ul className="divide-y divide-border rounded-md border border-border text-sm">
                  {d.versions.map((v) => (
                    <li key={v.id} className="flex items-center justify-between px-3 py-2">
                      <span>v{v.version} · {dateTime(v.created_at)}{v.id === d.id && " (viewing)"}</span>
                      {v.is_active ? <Badge tone="success">Active</Badge> : <Badge>Inactive</Badge>}
                    </li>
                  ))}
                </ul>
              </div>
            )}
            <div>
              <p className="mb-1 text-sm font-medium">Indexed chunks</p>
              {d.chunks.length === 0 ? <p className="text-sm text-muted-foreground">No chunks yet.</p> : (
                <ol className="max-h-80 space-y-2 overflow-y-auto pr-1">
                  {d.chunks.map((c) => (
                    <li key={c.id} className="rounded-md border border-border p-2.5 text-sm">
                      <p className="mb-1 text-xs text-muted-foreground">#{c.chunk_index + 1} · {c.heading_path} · ~{c.token_count} tokens</p>
                      <p className="whitespace-pre-wrap leading-relaxed">{c.content}</p>
                    </li>
                  ))}
                </ol>
              )}
            </div>
          </div>
        )}
      </DialogContent>
      <ConfirmDialog open={confirmDelete} onOpenChange={setConfirmDelete} destructive confirmLabel="Delete"
        title="Delete this version?" description="Its chunks and embeddings are removed and the AI stops using it. Other versions are kept."
        onConfirm={async () => {
          try { await api(`/knowledge/documents/${id}`, { method: "DELETE" }); refresh(); toast.success("Deleted"); onClose(); }
          catch (e) { toast.error(errorMessage(e)); }
        }} />
    </Dialog>
  );
}
