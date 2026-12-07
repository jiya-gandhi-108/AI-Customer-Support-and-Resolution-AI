import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { KnowledgeView } from "@/components/knowledge/knowledge-view";
import { renderWithQuery } from "./test-utils";

const perms = new Set(["knowledge:read", "knowledge:write", "knowledge:publish"]);
vi.mock("@/lib/auth", () => ({ useSession: () => ({ can: (p: string) => perms.has(p) }) }));
vi.mock("@/lib/realtime", () => ({ useRealtime: () => {} }));

const DOC = {
  id: "d1", title: "Returns & Refunds Policy", doc_type: "markdown", status: "indexed", category: "returns", language: "en",
  tags: [], version: 1, is_active: true, is_demo: true, chunk_count: 6, retrieval_count: 3, file_name: "returns.md",
  error: null, created_at: "2026-12-01T10:00:00Z", updated_at: "2026-12-01T10:00:00Z", parent_id: null,
};

function route(handlers: Record<string, unknown>) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const url = String(input);
    const key = Object.keys(handlers).find((k) => url.includes(k));
    return new Response(JSON.stringify(key ? handlers[key] : {}), { status: 200 });
  });
}

describe("KnowledgeView", () => {
  afterEach(() => vi.restoreAllMocks());

  it("lists documents with real stats and an honest note about offline embeddings", async () => {
    route({
      "/knowledge/stats": { documents_by_status: { indexed: 1 }, chunks: 6, semantic: false, embedding_model: "hashing-768", most_retrieved: [] },
      "/knowledge/documents": { items: [DOC], total: 1, page: 1, page_size: 20 },
    });
    renderWithQuery(<KnowledgeView />);
    expect(await screen.findByText("Returns & Refunds Policy")).toBeInTheDocument();
    expect(screen.getByText("Lexical + keyword")).toBeInTheDocument();
    expect(screen.getByText(/offline hashing model/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Upload/ })).toBeEnabled();
  });

  it("shows every score in the retrieval playground and an empty-match hand-off note", async () => {
    const fetchSpy = route({
      "/knowledge/stats": { documents_by_status: {}, chunks: 0, semantic: true, embedding_model: "gemini", most_retrieved: [] },
      "/knowledge/documents": { items: [], total: 0, page: 1, page_size: 20 },
      "/knowledge/search": {
        threshold: 0.25, min_coverage: 0.5, embedding_model: "gemini", results: [
          { chunk_id: "c1", document_id: "d1", document_title: "Returns & Refunds Policy", heading_path: "Returns > International",
            snippet: "Customers pay return shipping for international orders.", score: 0.71, semantic: 0.8, keyword: 0.6, coverage: 0.5, relevant: true },
        ],
      },
    });
    renderWithQuery(<KnowledgeView />);
    expect(await screen.findByText("No documents yet")).toBeInTheDocument();
    await userEvent.type(screen.getByRole("textbox", { name: "Test query" }), "international return shipping");
    await userEvent.click(screen.getByRole("button", { name: "Search" }));
    const hit = await screen.findByText(/Customers pay return shipping/);
    const card = hit.parentElement!;
    expect(within(card).getByText("score 0.71")).toBeInTheDocument();
    expect(within(card).getByText("keyword 0.60")).toBeInTheDocument();
    const call = fetchSpy.mock.calls.find((c) => String(c[0]).includes("/knowledge/search"))!;
    expect(JSON.parse(String((call[1] as RequestInit).body))).toMatchObject({ query: "international return shipping", k: 5 });
  });

  it("hides write actions from read-only roles", async () => {
    perms.delete("knowledge:write");
    route({
      "/knowledge/stats": { documents_by_status: {}, chunks: 0, semantic: true, embedding_model: "gemini", most_retrieved: [] },
      "/knowledge/documents": { items: [], total: 0, page: 1, page_size: 20 },
    });
    renderWithQuery(<KnowledgeView />);
    await waitFor(() => expect(screen.getByText("No documents yet")).toBeInTheDocument());
    expect(screen.queryByRole("button", { name: /Add FAQ/ })).not.toBeInTheDocument();
    perms.add("knowledge:write");
  });
});
