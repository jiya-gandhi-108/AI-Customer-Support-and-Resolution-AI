import type { Metadata } from "next";
import { ModulePage } from "@/components/layout/module-page";

export const metadata: Metadata = { title: "Audit Logs" };

export default function Page() {
  return <ModulePage href="/audit-logs" />;
}
