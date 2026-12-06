import type { Metadata } from "next";
import { ModulePage } from "@/components/layout/module-page";

export const metadata: Metadata = { title: "Knowledge Base" };

export default function Page() {
  return <ModulePage href="/knowledge" />;
}
