import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { Sidebar } from "@/components/layout/sidebar";
import { NAV_ITEMS, findNavItem } from "@/lib/navigation";

vi.mock("next/navigation", () => ({ usePathname: () => "/tickets", useRouter: () => ({ push: vi.fn() }) }));

const SPEC_NAV = [
  "Overview", "Inbox", "Tickets", "AI Agents", "Knowledge Base", "Customers", "Automation Rules",
  "Analytics", "AI Quality", "SLA Management", "Integrations", "Team", "Audit Logs", "Settings",
];

describe("navigation", () => {
  it("contains exactly the 14 sections from the spec", () => {
    expect(NAV_ITEMS.map((i) => i.label).sort()).toEqual([...SPEC_NAV].sort());
    expect(new Set(NAV_ITEMS.map((i) => i.href)).size).toBe(14);
  });

  it("resolves nested paths to their section", () => {
    expect(findNavItem("/tickets/123")?.label).toBe("Tickets");
    expect(findNavItem("/nope")).toBeUndefined();
  });

  it("marks the active item and toggles collapse", async () => {
    const onToggle = vi.fn();
    render(<Sidebar collapsed={false} onToggle={onToggle} />);
    expect(screen.getByRole("link", { name: "Tickets" })).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("link", { name: "Inbox" })).not.toHaveAttribute("aria-current");
    await userEvent.click(screen.getByRole("button", { name: "Collapse sidebar" }));
    expect(onToggle).toHaveBeenCalledOnce();
  });
});
