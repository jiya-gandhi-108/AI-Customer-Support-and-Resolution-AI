import { Badge } from "@/components/ui/badge";
import { humanize } from "@/lib/format";
import type { ConversationStatus, HandlingMode, Priority, Sentiment, TicketStatus } from "@/lib/types";

type Tone = "neutral" | "accent" | "success" | "warning" | "danger";

const PRIORITY_TONE: Record<Priority, Tone> = { low: "neutral", normal: "neutral", high: "warning", critical: "danger" };
const TICKET_TONE: Record<TicketStatus, Tone> = {
  new: "accent", open: "accent", in_progress: "accent", waiting_for_customer: "neutral",
  waiting_for_internal: "neutral", escalated: "danger", resolved: "success", closed: "neutral",
};
const CONV_TONE: Record<ConversationStatus, Tone> = {
  open: "accent", waiting_for_agent: "warning", waiting_for_customer: "neutral", escalated: "danger",
  resolved: "success", archived: "neutral",
};
const SENTIMENT_TONE: Record<Sentiment, Tone> = {
  positive: "success", neutral: "neutral", negative: "warning", highly_frustrated: "danger",
};

export const PriorityBadge = ({ value }: { value: Priority }) => (
  <Badge tone={PRIORITY_TONE[value]}>{humanize(value)}</Badge>
);
export const TicketStatusBadge = ({ value }: { value: TicketStatus }) => (
  <Badge tone={TICKET_TONE[value]}>{humanize(value)}</Badge>
);
export const ConversationStatusBadge = ({ value }: { value: ConversationStatus }) => (
  <Badge tone={CONV_TONE[value]}>{humanize(value)}</Badge>
);
export const SentimentBadge = ({ value }: { value: Sentiment | null }) =>
  value ? <Badge tone={SENTIMENT_TONE[value]}>{humanize(value)}</Badge> : null;
export const ModeBadge = ({ value }: { value: HandlingMode }) => (
  <Badge tone={value === "ai" ? "accent" : "neutral"}>{value === "ai" ? "AI" : humanize(value)}</Badge>
);
export const DemoBadge = () => <Badge tone="warning">Demo data</Badge>;

export const TICKET_STATUSES: TicketStatus[] = [
  "new", "open", "in_progress", "waiting_for_customer", "waiting_for_internal", "escalated", "resolved", "closed",
];
export const PRIORITIES: Priority[] = ["critical", "high", "normal", "low"];
export const CONVERSATION_STATUSES: ConversationStatus[] = [
  "open", "waiting_for_agent", "waiting_for_customer", "escalated", "resolved", "archived",
];
