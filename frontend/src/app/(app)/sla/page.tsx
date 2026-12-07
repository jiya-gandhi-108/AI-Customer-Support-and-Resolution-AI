import type { Metadata } from "next";
import { SLAView } from "@/components/sla/sla-view";

export const metadata: Metadata = { title: "SLA Management" };

export default function Page() {
  return <SLAView />;
}
