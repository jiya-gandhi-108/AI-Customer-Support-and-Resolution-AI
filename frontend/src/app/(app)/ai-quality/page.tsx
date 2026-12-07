import type { Metadata } from "next";
import { QualityView } from "@/components/quality/quality-view";

export const metadata: Metadata = { title: "AI Quality" };

export default function Page() {
  return <QualityView />;
}
