import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { CopilotPanel } from "@/components/ai/copilot-panel";
import { QualityView } from "@/components/quality/quality-view";
import { onComposerInsert } from "@/lib/composer-bridge";
import { renderWithQuery } from "./test-utils";

const perms = new Set(["conversations:reply", "tools:execute_write", "quality:read", "quality:manage", "approvals:read"]);
vi.mock("@/lib/auth", () => ({ useSession: () => ({ can: (p: string) => perms.has(p), user: { id: "u1" } }) }));
vi.mock("@/lib/realtime", () => ({ useRealtime: () => {} }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));

function route(handlers: Record<string, unknown>) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const url = String(input);
    const key = Object.keys(handlers).sort((a, b) => b.length - a.length).find((k) => url.includes(k));
    return new Response(JSON.stringify(key ? handlers[key] : {}), { status: 200 });
  });
}

const EMPTY_SUMMARY = {
  days: 30, evaluated: 0, average_score: null, outcomes: { pass: 0, review: 0, block: 0 }, sent: 0,
  dimensions: [], top_failed_checks: [], daily: [], labelled: 0, by_language: [],
};
const SETTINGS = {
  thresholds: { intent_min: 0.5, language_min: 0.5, max_clarifications: 2 },
  quality: { pass_min: 0.8, review_min: 0.6, review_action: "hold", llm_judge: true },
  analyze_in_human_mode: true, provider: { provider: "heuristic", configured: false, model: "rules-v1", fallback: "heuristic", pricing_configured: false },
  execution_mode: "inline", graph_version: "x", pipeline: [],
};
const CAL_EMPTY = { labelled: 0, agreement: null, evaluator_pass_human_block: 0, confusion: { pass: { pass: 0, review: 0, block: 0 }, review: { pass: 0, review: 0, block: 0 }, block: { pass: 0, review: 0, block: 0 } }, recommended: null, enough_data: false };

describe("AI Quality page", () => {
  afterEach(() => vi.restoreAllMocks());

  it("shows honest empty states instead of sample numbers", async () => {
    route({ "/quality/summary": EMPTY_SUMMARY, "/quality/calibration": CAL_EMPTY, "/quality/scores": { items: [], total: 0, page: 1, page_size: 20 }, "/ai/settings": SETTINGS });
    renderWithQuery(<QualityView />);
    expect(await screen.findByText("No AI drafts evaluated yet")).toBeInTheDocument();
    expect(screen.getByText("—")).toBeInTheDocument(); // average score unknown, not 0
    expect(screen.getByText(/No labels yet/)).toBeInTheDocument();
    expect(await screen.findByText(/Needs a Gemini key/)).toBeInTheDocument();
  });

  it("saves thresholds as fractions and labels a draft", async () => {
    const SCORE = {
      id: "s1", created_at: "2026-12-07T10:00:00Z", execution_id: "e1", message_id: "m1", conversation_id: "c1", customer_name: "Jane",
      draft_text: "Hi Jane, gift wrapping is available at checkout.", overall_score: 0.97, outcome: "pass",
      dimensions: { tone: { label: "Tone", score: 1, passed: true, evidence: "no dismissive phrasing" } }, deterministic_checks: [], failed_checks: [],
      suggestions: [], thresholds: { pass_min: 0.8, review_min: 0.6 }, evaluator_model: "quality-v1", sent: true, human_label: null, human_reviewer_id: null,
    };
    const fetchSpy = route({
      "/quality/summary": { ...EMPTY_SUMMARY, evaluated: 1, average_score: 0.97, outcomes: { pass: 1, review: 0, block: 0 }, sent: 1, daily: [{ date: "2026-12-07", average: 0.97, count: 1 }], dimensions: [{ key: "tone", label: "Tone", average: 1 }] },
      "/quality/calibration": CAL_EMPTY, "/quality/scores/s1": SCORE, "/quality/scores": { items: [SCORE], total: 1, page: 1, page_size: 20 }, "/ai/settings": SETTINGS,
    });
    renderWithQuery(<QualityView />);
    const pass = await screen.findByLabelText("Pass at or above");
    await userEvent.clear(pass);
    await userEvent.type(pass, "85");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => {
      const put = fetchSpy.mock.calls.find((c) => (c[1] as RequestInit | undefined)?.method === "PUT");
      expect(JSON.parse(String((put![1] as RequestInit).body))).toMatchObject({ quality_pass_min: 0.85, quality_review_min: 0.6, quality_review_action: "hold" });
    });
    await userEvent.click(await screen.findByText(/gift wrapping is available/));
    await userEvent.click(await screen.findByRole("button", { name: "Block" }));
    await waitFor(() => expect(fetchSpy.mock.calls.some((c) => String(c[0]).includes("/quality/scores/s1/label"))).toBe(true));
  });
});

describe("Copilot panel", () => {
  afterEach(() => vi.restoreAllMocks());
  const VIEW = {
    conversation_id: "c1", execution_id: "e1", analysed_at: "2026-12-07T10:00:00Z", stale: false, analysed: true,
    summary: { text: "Customer reports a lost parcel.", intents: ["missing_delivery"], sentiment: "negative", language: "en" },
    suggested_reply: { text: "Hi Mina, I'm sorry. A refund request has been submitted for review.", origin: "copilot", quality: { outcome: "pass", score: 0.95, failed_checks: [], suggestions: [] } },
    articles: [{ document_id: "d1", title: "Shipping", section: "Lost parcels", excerpt: "Lost parcels are refunded or replaced.", score: 0.6 }],
    missing_information: [],
    resolution: { recommended: "Resolve with account data", reason: "Lost in transit", next_steps: ["Refund or replace"], facts: ["The carrier has reported order ORD-83001 as lost."],
      suggested_actions: [{ tool: "create_refund_request", args: { order_number: "ORD-83001", reason: "missing_delivery" }, description: "Request a refund", needs_approval: true }], pending_approvals: [] },
    note_draft: "Issue: lost parcel",
  };

  it("puts edited suggestions into the composer and only requests write actions", async () => {
    const fetchSpy = route({ "/copilot": VIEW, "/tools/create_refund_request/execute": { status: "awaiting_approval", error: null } });
    const inserted: string[] = [];
    const off = onComposerInsert("c1", (t) => inserted.push(t));
    renderWithQuery(<CopilotPanel conversationId="c1" />);
    const box = await screen.findByRole("textbox", { name: "Suggested reply" });
    await userEvent.type(box, " Thanks!");
    await userEvent.click(screen.getByRole("button", { name: "Use in reply" }));
    expect(inserted[0]).toMatch(/submitted for review\. Thanks!$/);
    await userEvent.click(screen.getByRole("button", { name: "Quote in reply" }));
    expect(inserted[1]).toBe("Lost parcels are refunded or replaced.");
    await userEvent.click(screen.getByRole("button", { name: "Request approval" }));
    await waitFor(() => {
      const call = fetchSpy.mock.calls.find((c) => String(c[0]).includes("/execute"))!;
      expect(JSON.parse(String((call[1] as RequestInit).body))).toEqual({ arguments: { order_number: "ORD-83001", reason: "missing_delivery" }, conversation_id: "c1" });
    });
    off();
  });

  it("hides actions from read-only users", async () => {
    perms.delete("conversations:reply"); perms.delete("tools:execute_write");
    route({ "/copilot": VIEW });
    renderWithQuery(<CopilotPanel conversationId="c1" />);
    expect(await screen.findByText("Customer reports a lost parcel.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Use in reply" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Request approval" })).not.toBeInTheDocument();
    perms.add("conversations:reply"); perms.add("tools:execute_write");
  });
});
