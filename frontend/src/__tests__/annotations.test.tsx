import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { MessageAnnotationsView } from "@/components/ai/annotations";

describe("MessageAnnotationsView", () => {
  it("shows interpretation, intents and verification state", async () => {
    const onTrace = vi.fn();
    render(
      <MessageAnnotationsView
        original="i havnt recived my order"
        normalized="i haven't received my order"
        onTrace={onTrace}
        ann={{
          execution_id: "ex1", is_follow_up: true, sentiment: "negative",
          intents: [{ label: "missing_delivery", score: 0.85 }],
          entities: [
            { type: "order_id", value: "ORD-1", normalized: "ORD-1", verified: true, source: "pending_question", reason: null },
            { type: "order_id", value: "ORD-9", normalized: "ORD-9", verified: false, source: "message", reason: "no such order" },
          ],
          injection_signals: ["x"],
        }}
      />,
    );
    expect(screen.getByText(/Interpreted as/)).toBeInTheDocument();
    expect(screen.getByText("Missing delivery")).toBeInTheDocument();
    expect(screen.getByText(/ORD-1 \(from reply\)/)).toBeInTheDocument();
    expect(screen.getByTitle("no such order")).toBeInTheDocument();
    expect(screen.getByText(/Instruction override attempt/)).toBeInTheDocument();
    await userEvent.click(screen.getByText("AI trace"));
    expect(onTrace).toHaveBeenCalledWith("ex1");
  });

  it("renders nothing for messages the AI has not processed", () => {
    const { container } = render(<MessageAnnotationsView ann={{ test_channel: true }} normalized={null} original="hi" onTrace={() => {}} />);
    expect(container).toBeEmptyDOMElement();
  });
});
