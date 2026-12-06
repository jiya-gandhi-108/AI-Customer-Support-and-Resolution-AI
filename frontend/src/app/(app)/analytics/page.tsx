import type { Metadata } from "next";
import { ModulePage } from "@/components/layout/module-page";

export const metadata: Metadata = { title: "Analytics" };

export default function Page() {
  return <ModulePage href="/analytics" />;
}
