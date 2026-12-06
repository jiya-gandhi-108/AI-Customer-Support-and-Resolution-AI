import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { GlobalSearch } from "@/components/layout/global-search";
import { renderWithQuery } from "./test-utils";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));

function mockSearch(hits: unknown[]) {
  return vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify(hits), { status: 200 }));
}

describe("GlobalSearch", () => {
  afterEach(() => vi.restoreAllMocks());

  it("filters sections and navigates with the keyboard", async () => {
    mockSearch([]);
    renderWithQuery(<GlobalSearch />);
    await userEvent.type(screen.getByRole("combobox", { name: "Search" }), "sla");
    expect(screen.getByRole("option", { name: /SLA Management/ })).toBeInTheDocument();
    await userEvent.keyboard("{Enter}");
    expect(push).toHaveBeenCalledWith("/sla");
  });

  it("shows ticket and customer hits from the API first", async () => {
    const fetchSpy = mockSearch([
      { kind: "ticket", id: "t1", title: "#1042 Order not received", subtitle: "open", href: "/tickets/t1" },
      { kind: "customer", id: "c1", title: "Priya Sharma", subtitle: "priya@example.com", href: "/customers/c1" },
    ]);
    renderWithQuery(<GlobalSearch />);
    await userEvent.type(screen.getByRole("combobox", { name: "Search" }), "priya");
    await waitFor(() => expect(screen.getByRole("option", { name: /Priya Sharma/ })).toBeInTheDocument());
    expect(String(fetchSpy.mock.calls[0]![0])).toContain("/api/search?q=priya");
    const options = screen.getAllByRole("option");
    expect(options[0]).toHaveTextContent("#1042");
  });

  it("shows an empty state for no matches", async () => {
    mockSearch([]);
    renderWithQuery(<GlobalSearch />);
    await userEvent.type(screen.getByRole("combobox", { name: "Search" }), "zzzz");
    await waitFor(() => expect(screen.getByText(/No matches/)).toBeInTheDocument());
  });
});
