import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { GlobalSearch } from "@/components/layout/global-search";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));

describe("GlobalSearch", () => {
  it("filters sections and navigates with the keyboard", async () => {
    render(<GlobalSearch />);
    const input = screen.getByRole("combobox", { name: "Search" });
    await userEvent.type(input, "sla");
    expect(screen.getByRole("option", { name: /SLA Management/ })).toBeInTheDocument();
    await userEvent.keyboard("{Enter}");
    expect(push).toHaveBeenCalledWith("/sla");
  });

  it("shows an empty state for no matches", async () => {
    render(<GlobalSearch />);
    await userEvent.type(screen.getByRole("combobox", { name: "Search" }), "zzzz");
    expect(screen.getByText(/No matches/)).toBeInTheDocument();
  });
});
