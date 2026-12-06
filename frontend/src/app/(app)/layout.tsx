import { Suspense } from "react";
import { AppShell } from "@/components/layout/app-shell";

export default function AppLayout({ children }: LayoutProps<"/">) {
  // The shell reads the URL (active nav, auth redirects), so it renders inside a Suspense boundary.
  return (
    <Suspense>
      <AppShell>{children}</AppShell>
    </Suspense>
  );
}
