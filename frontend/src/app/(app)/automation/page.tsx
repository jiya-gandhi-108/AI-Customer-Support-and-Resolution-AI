import type { Metadata } from "next";
import { AutomationView } from "@/components/automation/automation-view";

export const metadata: Metadata = { title: "Automation Rules" };

export default function Page() {
  return <AutomationView />;
}
