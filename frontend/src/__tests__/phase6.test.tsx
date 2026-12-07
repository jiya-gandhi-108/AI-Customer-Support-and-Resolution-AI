import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { GapsView } from "@/components/knowledge/gaps-view";
import { renderWithQuery } from "./test-utils";

const perms = new Set(["knowledge:read", "knowledge:write", "knowledge:publish"]);
vi.mock("@/lib/auth", () => ({ useSession: () => ({ can: (p: string) => perms.has(p), workspace: { default_language: "en" } }) }));
vi.mock("@/lib/realtime", () => ({ useRealtime: () => {} }));

function route(handlers: Record<string, unknown>) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const url = String(input);
    const key = Object.keys(handlers).sort((a, b) => b.length - a.length).find((k) => url.includes(k));
    return new Response(JSON.stringify(key ? handlers[key] : {}), { status: 200 });
  });
}

const EMPTY = {
  days: 30, open_gaps: 0, affected_conversations: 0,
  signals: { no_retrieval: 0, low_confidence: 0, repeated_clarification: 0, escalated_topic: 0, unresolved: 0, contradictory_docs: 0 },
  top_gaps: [], unanswered_questions: [], missing_categories: [], recommended_faqs: [], suggested_articles: [],
  coverage: { answered: 0, total: 0, rate: null, daily: [] },
};
const GAP = {
  id: "g1", topic: "Price match cheaper elsewhere", status: "open", signals: ["no_retrieval", "escalated_topic"], primary_signal: "no_retrieval",
  affected_conversations: 3, sample_questions: ["do you price match?"], suggested_category: "store",
  recommendation: "Customers asked about “price match” in 3 conversations, but no knowledge-base article answers it.",
  avg_retrieval_score: 0.1, first_seen_at: "2026-12-01T10:00:00Z", last_seen_at: "2026-12-06T10:00:00Z",
  has_draft: false, published_at: null, published_document_id: null, evidence: {},
};

describe("Knowledge gaps", () => {
  afterEach(() => vi.restoreAllMocks());

  it("shows honest empty states", async () => {
    route({ "/knowledge/gaps/summary": EMPTY, "/knowledge/gaps": { items: [], total: 0, page: 1, page_size: 10 } });
    renderWithQuery(<GapsView />);
    expect(await screen.findByText("No open knowledge gaps")).toBeInTheDocument();
    expect(screen.getByText("—")).toBeInTheDocument();
    expect(screen.getByText("no knowledge questions yet")).toBeInTheDocument();
  });

  it("only allows publishing once placeholders are replaced and accuracy is confirmed", async () => {
    const draft = "Q: Do you price match?\nA: [Write the answer. Confirm the actual policy before publishing.]";
    const DETAIL = { ...GAP, status: "in_review", has_draft: true, draft_title: "Price matching", draft_content: draft, draft_origin: "template",
      draft_placeholders: ["[Write the answer...]"], recent_events: [], impact: null, events_by_language: { en: 3 } };
    const fetchSpy = route({
      "/knowledge/gaps/summary": { ...EMPTY, open_gaps: 1, affected_conversations: 3, signals: { ...EMPTY.signals, no_retrieval: 3 } },
      "/knowledge/gaps/g1/publish": { ...DETAIL, status: "resolved" },
      "/knowledge/gaps/g1/draft": DETAIL,
      "/knowledge/gaps/g1": DETAIL,
      "/knowledge/gaps": { items: [GAP], total: 1, page: 1, page_size: 10 },
    });
    renderWithQuery(<GapsView />);
    await userEvent.click(await screen.findByText("Price match cheaper elsewhere"));
    const publish = await screen.findByRole("button", { name: "Approve and publish" });
    expect(screen.getByText(/1 placeholder\(s\) left/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("checkbox", { name: /accurate company policy/ }));
    expect(publish).toBeDisabled();
    const box = screen.getByLabelText(/Content/);
    await userEvent.clear(box);
    await userEvent.type(box, "Q: Do you price match?{enter}A: Yes, within 14 days of purchase.");
    expect(publish).toBeEnabled();
    await userEvent.click(publish);
    await waitFor(() => {
      const call = fetchSpy.mock.calls.find((c) => String(c[0]).includes("/publish"));
      expect(JSON.parse(String((call![1] as RequestInit).body))).toEqual({ confirm_accurate: true });
    });
  });

  it("hides the publish action from people without publish permission", async () => {
    perms.delete("knowledge:publish");
    const DETAIL = { ...GAP, status: "in_review", has_draft: true, draft_title: "t", draft_content: "Q: a?\nA: b.", draft_origin: "human",
      draft_placeholders: [], recent_events: [], impact: null, events_by_language: {} };
    route({ "/knowledge/gaps/summary": EMPTY, "/knowledge/gaps/g1": DETAIL, "/knowledge/gaps": { items: [GAP], total: 1, page: 1, page_size: 10 } });
    renderWithQuery(<GapsView />);
    await userEvent.click(await screen.findByText("Price match cheaper elsewhere"));
    expect(await screen.findByRole("button", { name: "Save draft" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve and publish" })).not.toBeInTheDocument();
    perms.add("knowledge:publish");
  });
});
