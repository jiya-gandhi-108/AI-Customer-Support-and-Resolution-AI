import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { RuleDialog } from "@/components/automation/rule-builder";
import { fmtMinutes } from "@/components/sla/sla-badge";
import { TicketSLACard } from "@/components/sla/ticket-sla-card";
import type { AutomationCatalogue } from "@/lib/types";
import { renderWithQuery } from "./test-utils";

vi.mock("@/lib/auth", () => ({ useSession: () => ({ can: () => true, user: { id: "u1" } }) }));
vi.mock("@/lib/realtime", () => ({ useRealtime: () => {} }));
vi.mock("@/lib/queries", () => ({ useAssignableAgents: () => ({ agents: [{ user_id: "a1", full_name: "Ava Agent", role: "support_agent" }] }) }));

function route(handlers: Record<string, unknown>) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const url = String(input);
    const key = Object.keys(handlers).sort((a, b) => b.length - a.length).find((k) => url.includes(k));
    return new Response(JSON.stringify(key ? handlers[key] : {}), { status: 200 });
  });
}

describe("SLA", () => {
  afterEach(() => vi.restoreAllMocks());

  it("formats durations, including overdue time", () => {
    expect(fmtMinutes(45)).toBe("45m");
    expect(fmtMinutes(135)).toBe("2h 15m");
    expect(fmtMinutes(1500)).toBe("1d 1h");
    expect(fmtMinutes(-30)).toBe("30m over");
    expect(fmtMinutes(null)).toBe("—");
  });

  it("shows status, both clocks and every risk factor with its weight", async () => {
    route({
      "/tickets/t1/sla": {
        policy: { id: "p", name: "Default SLA", business_hours: true, timezone: "Asia/Kolkata", at_risk_threshold: 0.75 },
        status: "at_risk", active_metric: "first_response", target_minutes: 15, due_at: "2026-12-07T10:15:00Z",
        elapsed_minutes: 12, remaining_minutes: 3, risk: 0.9, risk_level: "high",
        factors: [{ key: "time_used", label: "Time used", weight: 0.8, detail: "80% of the 15m target used" },
          { key: "priority", label: "Critical priority", weight: 0.1, detail: "Critical tickets have the least slack" }],
        first_response: { due_at: "2026-12-07T10:15:00Z", target_minutes: 15, status: "running", elapsed_minutes: 12, remaining_minutes: 3 },
        resolution: { due_at: "2026-12-07T14:00:00Z", target_minutes: 240, status: "running", elapsed_minutes: 12, remaining_minutes: 228 },
        paused_minutes: 0, paused_since: null, escalated_at: null, model: "rules-v1", events: [],
      },
    });
    renderWithQuery(<TicketSLACard ticketId="t1" />);
    expect(await screen.findByText("At risk")).toBeInTheDocument();
    expect(screen.getByText(/Breach risk: 90%/)).toBeInTheDocument();
    expect(screen.getByText("80% of the 15m target used")).toBeInTheDocument();
    expect(screen.getByText("+80")).toBeInTheDocument();
    expect(screen.getByText(/not a trained prediction/)).toBeInTheDocument();
    expect(screen.getByText(/3m left/)).toBeInTheDocument();
  });
});

const CAT: AutomationCatalogue = {
  triggers: [{ key: "ticket.created", label: "A ticket is created" }, { key: "sla.at_risk", label: "A ticket's SLA becomes at risk" }],
  fields: [
    { key: "ticket.priority", type: "enum", label: "Ticket priority", values: ["low", "normal", "high", "critical"], ops: ["eq", "neq", "in", "not_in"] },
    { key: "ticket.subject", type: "text", label: "Ticket subject", values: null, ops: ["eq", "contains", "contains_any"] },
  ],
  no_value_ops: ["is_empty", "is_not_empty", "is_true", "is_false"],
  actions: [{ type: "add_tag", label: "Add tag" }, { type: "notify", label: "Notify" }, { type: "assign_agent", label: "Assign to a teammate" }],
  placeholders: ["ticket.number"], templates: [],
};

describe("Rule builder", () => {
  afterEach(() => vi.restoreAllMocks());

  it("builds a structured rule and saves exactly what was configured", async () => {
    const fetchSpy = route({ "/automation/rules": { id: "r1" } });
    renderWithQuery(<RuleDialog id={null} cat={CAT} onClose={() => {}} initial={{ name: "Urgent", description: null, trigger: "ticket.created",
      conditions: { match: "all", conditions: [] }, actions: [{ type: "add_tag", tag: "" }], is_enabled: true, run_order: 100, stop_processing: false }} />);
    await userEvent.click(screen.getByRole("button", { name: /Add condition/ }));
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Value" }), "critical");
    await userEvent.type(screen.getByRole("textbox", { name: "Tag" }), "urgent");
    await userEvent.click(screen.getByRole("button", { name: /Add action/ }));
    const actions = screen.getAllByRole("combobox", { name: "Action" });
    await userEvent.selectOptions(actions[1], "assign_agent");
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Teammate" }), "a1");
    await userEvent.click(screen.getByRole("button", { name: "Save rule" }));
    await waitFor(() => {
      const call = fetchSpy.mock.calls.find((c) => String(c[0]).includes("/automation/rules"))!;
      expect(JSON.parse(String((call[1] as RequestInit).body))).toMatchObject({
        trigger: "ticket.created",
        conditions: { match: "all", conditions: [{ field: "ticket.priority", op: "eq", value: "critical" }] },
        actions: [{ type: "add_tag", tag: "urgent" }, { type: "assign_agent", user_id: "a1" }],
      });
    });
  });
});
