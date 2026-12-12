import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { delta, fmtValue, MetricTile } from "@/components/analytics/kit";
import { ExecutionInspector } from "@/components/audit/execution-inspector";
import { Insights, withRates } from "@/components/overview/overview-view";
import type { ExecutionTrail } from "@/lib/types";
import { renderWithQuery } from "./test-utils";

vi.mock("@/lib/auth", () => ({ useSession: () => ({ can: () => true, user: { id: "u1", full_name: "Dana Reyes" } }) }));
vi.mock("@/lib/realtime", () => ({ useRealtime: () => {} }));

describe("analytics formatting", () => {
  it("formats units and never invents a change when data is missing", () => {
    expect(fmtValue(0.9612, "ratio")).toBe("96.1%");
    expect(fmtValue(1, "ratio")).toBe("100%");
    expect(fmtValue(95, "minutes")).toBe("1h 35m");
    expect(fmtValue(4.25, "score_5")).toBe("4.3 / 5");
    expect(fmtValue(null, "ratio")).toBe("—");
    expect(delta({ value: 0.9, previous: null, n: 10, kind: "measured", unit: "ratio" })).toBeNull();
    expect(delta({ value: 0.9, previous: 0.8, n: 10, kind: "measured", unit: "ratio" })?.text).toBe("+10.0 pts");
    expect(delta({ value: 12, previous: 0, n: null, kind: "measured", unit: "count" })?.text).toContain("none before");
  });

  it("shows an honest empty state and labels estimates", () => {
    render(<MetricTile label="CSAT" metric={{ value: null, n: 0, kind: "measured", unit: "score_5" }} emptyHint="No ratings yet" />);
    expect(screen.getByText("No ratings yet")).toBeInTheDocument();
    expect(screen.getByText("—")).toBeInTheDocument();
    render(<MetricTile label="Cost" metric={{ value: 0.42, n: 12, kind: "estimate", unit: "usd" }} />);
    expect(screen.getByText("Estimate")).toBeInTheDocument();
  });

  it("derives daily execution success only from days with executions", () => {
    const rows = withRates([
      { date: "2026-12-01", succeeded: 3, escalated: 1, failed: 1, other: 0 },
      { date: "2026-12-02", succeeded: 0, escalated: 0, failed: 0, other: 0 },
    ]);
    expect(rows[0].exec_success).toBe(0.8);
    expect(rows[1].exec_success).toBeNull();
  });

  it("explains when there are no insights instead of making some up", () => {
    render(<Insights items={[]} />);
    expect(screen.getByText(/Not enough activity in this period/)).toBeInTheDocument();
  });
});

const trail: ExecutionTrail = {
  execution: { id: "ex-1", conversation_id: "c-1", trigger: "inbound_message", status: "waiting_approval", outcome: "awaiting_approval", outcome_reason: "Sensitive action submitted for human approval", started_at: "2026-12-12T10:02:00Z", duration_ms: 84, intent: "missing_delivery", language: "en", provider: "heuristic", model: "rules-v1", tokens: 0, estimated_cost_usd: null, has_error: false },
  graph_version: "v3",
  timeline: [
    { at: "2026-12-12T10:02:00Z", kind: "message", label: "Customer message received" },
    { at: "2026-12-12T10:02:01Z", kind: "approval", label: "Human approval requested: Refund 80.00 USD" },
    { at: "2026-12-12T10:05:00Z", kind: "approval", label: "Approval approved by Mira", status: "approved" },
  ],
  trail: {
    original_message: { text: "my order ORD-81001 never arrived", received_at: "2026-12-12T10:02:00Z", sender: "customer" },
    language: { code: "en", detected: null }, normalized: "my order ORD-81001 never arrived",
    intents: [{ label: "missing_delivery", score: 0.85 }],
    entities: [{ type: "order_id", value: "ORD-81001", normalized: "ORD-81001", verified: true, source: "message", reason: "order status lost" }],
    sentiment: { sentiment: "negative", urgency: null }, context: { summary: "Loaded 2 earlier messages", details: null },
    knowledge: [], retrieval: { relevant: null, best_score: null, threshold: null },
    plan: { action: "await_approval", reason: "Sensitive action submitted for human approval" },
    policy: { summary: "Refund eligible: lost in transit", decisions: null },
    tool_calls: [{ id: "t1", tool: "create_refund_request", state_changing: true, arguments: { order_number: "ORD-81001" }, status: "succeeded", policy_decision: { allowed: true }, result: { ok: true, keys: ["ok"] }, error: null, attempt: 1, duration_ms: 12, requested_by: "ai", created_at: "2026-12-12T10:02:01Z" }],
    approvals: [{ id: "a1", action: "Refund 80.00 USD", risk: "high", status: "approved", decided_by: "Mira", decided_at: "2026-12-12T10:05:00Z", note: null, requested_at: "2026-12-12T10:02:01Z" }],
    response: { text: "Your refund request is under review.", sent: true, sent_at: "2026-12-12T10:02:02Z", suggested: null, message_id: "m2" },
    quality: { outcome: "pass", score: 1, failed_checks: [], dimensions: {} },
    outcome: { outcome: "awaiting_approval", reason: "Sensitive action submitted for human approval", handoff: null, clarification: null },
  },
  debug: null,
};

describe("execution inspector", () => {
  afterEach(() => vi.restoreAllMocks());

  it("shows all 17 decision points and the recorded timeline, without a developer tab for non-developers", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify(trail), { status: 200 }));
    renderWithQuery(<ExecutionInspector id="ex-1" />);
    expect(await screen.findByText("“my order ORD-81001 never arrived”")).toBeInTheDocument();
    for (const title of ["Original customer message", "Extracted entities", "Policy validation", "Approval decisions", "Escalation or resolution reason"]) {
      expect(screen.getByText(title)).toBeInTheDocument();
    }
    expect(screen.getByText("17")).toBeInTheDocument();
    expect(screen.queryByText("18")).toBeNull();
    expect(screen.getByText("verified")).toBeInTheDocument();
    expect(screen.getByText(/Refund 80.00 USD · risk high/)).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Developer" })).toBeNull();
    await userEvent.click(screen.getByRole("tab", { name: /Timeline/ }));
    expect(screen.getByText("Approval approved by Mira")).toBeInTheDocument();
  });
});
