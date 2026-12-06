import type { Metadata } from "next";
import { ModulePage } from "@/components/layout/module-page";
import { SystemStatus } from "@/components/system-status";

export const metadata: Metadata = { title: "Settings" };

export default function Page() {
  return (
    <ModulePage href="/settings">
      <div className="grid gap-6 lg:grid-cols-2">
        <SystemStatus />
      </div>
    </ModulePage>
  );
}
