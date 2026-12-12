import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ProviderDialog, statsLine } from "@/components/integrations/provider-dialog";
import { parseOrigins, validateWidget } from "@/components/integrations/widget-settings";
import type { IntegrationDetail, WidgetSettings } from "@/lib/types";
import { renderWithQuery } from "./test-utils";

vi.mock("@/lib/auth", () => ({ useSession: () => ({ can: () => true, user: { id: "u1" } }) }));

const base: WidgetSettings = {
  title: "Help", welcome_message: "Hi!", brand_color: "#4F46E5", logo_url: null, position: "bottom-right",
  supported_languages: [], handling_mode: "ai", knowledge_categories: [], business_hours: {}, escalation_contact: null,
  enabled_features: { attachments: true, human_escalation: true }, allowed_origins: [], is_enabled: true, test_mode: false,
  rate_limit_per_minute: 20,
};

describe("widget settings validation", () => {
  it("parses allowed websites and flags bad lines", () => {
    const r = parseOrigins("https://Shop.example.com/\nhttps://*.example.org, http://localhost:3000\nnot a url\nhttps://shop.example.com");
    expect(r.origins).toEqual(["https://shop.example.com", "https://*.example.org", "http://localhost:3000"]);
    expect(r.invalid).toEqual(["not a url"]);
    expect(parseOrigins("javascript:alert(1)").invalid).toHaveLength(1);
  });

  it("rejects insecure logos, bad colours and inverted hours", () => {
    const e = validateWidget({ ...base, brand_color: "red", logo_url: "http://x.com/a.png", business_hours: { mon: [["18:00", "09:00"]] } }, "ftp://nope");
    expect(Object.keys(e).sort()).toEqual(["allowed_origins", "brand_color", "business_hours", "logo_url"]);
    expect(validateWidget(base, "https://shop.example.com")).toEqual({});
  });
});

const detail: IntegrationDetail = {
  provider: "shopify", name: "Shopify", category: "ecommerce", description: "Customers and orders.", can_sync: true,
  status: "connected",
  fields: [
    { key: "shop_domain", label: "Shop domain", secret: false, required: true, placeholder: "yourstore.myshopify.com", help: null },
    { key: "access_token", label: "Admin API access token", secret: true, required: true, placeholder: null, help: null },
  ],
  config: { shop_domain: "lumen.myshopify.com" }, secrets: { access_token: { set: true, hint: "••••1234" } },
  last_sync_at: null, last_error: null,
  history: [{ at: new Date().toISOString(), kind: "sync", ok: true, detail: "Synced", stats: { customers_created: 2 }, user_id: null }],
  inbound: null,
};

describe("provider dialog", () => {
  afterEach(() => vi.restoreAllMocks());

  it("never shows a stored secret and keeps it when the field is left blank", async () => {
    const calls: { url: string; body: unknown }[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      calls.push({ url: String(input), body: init?.body ? JSON.parse(String(init.body)) : null });
      const payload = init?.method === "PUT" ? { ...detail, test: { ok: true, detail: "Connected to Lumen Home" } } : detail;
      return new Response(JSON.stringify(payload), { status: 200 });
    });
    renderWithQuery(<ProviderDialog provider="shopify" open onOpenChange={() => {}} />);
    expect(await screen.findByText("Saved (••••1234). Leave blank to keep it.")).toBeInTheDocument();
    expect((screen.getByLabelText("Admin API access token") as HTMLInputElement).value).toBe("");
    expect(screen.getByText("2 customers created")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Save and test" }));
    await waitFor(() => expect(calls.some((c) => c.body)).toBe(true));
    const put = calls.find((c) => c.body)!;
    expect(put.body).toEqual({ config: { shop_domain: "lumen.myshopify.com" }, secrets: {} });
    expect(await screen.findByText("Connected to Lumen Home")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Sync now/ })).toBeInTheDocument();
  });

  it("summarises sync stats", () => {
    expect(statsLine({ customers_created: 3, orders_updated: 0 })).toBe("3 customers created");
    expect(statsLine({})).toBe("Nothing new");
  });
});
