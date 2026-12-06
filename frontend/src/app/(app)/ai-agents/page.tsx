import type { Metadata } from "next";
import { AIAgentsView } from "@/components/ai/ai-agents-view";

export const metadata: Metadata = { title: "AI Agents" };

export default function Page() {
  return <AIAgentsView />;
}
