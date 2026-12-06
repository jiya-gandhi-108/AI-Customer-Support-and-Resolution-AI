import { describe, expect, it } from "vitest";
import { toQuery } from "@/lib/api";
import { humanize, relativeTime } from "@/lib/format";
import { createSseParser, type RealtimeEvent } from "@/lib/realtime";

describe("toQuery", () => {
  it("skips empty values and repeats arrays", () => {
    expect(toQuery({ q: "", status: ["open", "new"], page: 2, x: undefined })).toBe("?status=open&status=new&page=2");
    expect(toQuery({})).toBe("");
  });
});

describe("SSE parser", () => {
  it("handles events split across chunks and ignores comments", () => {
    const got: RealtimeEvent[] = [];
    const feed = createSseParser((e) => got.push(e));
    feed(": connected\n\nevent: message.created\ndata: {\"conversation_id\":");
    expect(got).toHaveLength(0);
    feed("\"c1\"}\n\n: ping\n\nevent: typing\ndata: {\"is_typing\":true}\n\n");
    expect(got).toEqual([
      { event: "message.created", data: { conversation_id: "c1" } },
      { event: "typing", data: { is_typing: true } },
    ]);
  });
});

describe("format", () => {
  it("humanizes enum values", () => {
    expect(humanize("waiting_for_customer")).toBe("Waiting for customer");
    expect(humanize(null)).toBe("—");
  });
  it("formats relative time", () => {
    const now = Date.parse("2026-12-06T12:00:00Z");
    expect(relativeTime("2026-12-06T11:58:00Z", now)).toBe("2m ago");
    expect(relativeTime("2026-12-06T15:00:00Z", now)).toBe("in 3h");
  });
});
