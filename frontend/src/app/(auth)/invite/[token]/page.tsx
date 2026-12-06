import type { Metadata } from "next";
import { Suspense } from "react";
import { AcceptInvite } from "@/components/auth/accept-invite";

export const metadata: Metadata = { title: "Join workspace" };

export default function Page() {
  return (
    <Suspense>
      <AcceptInvite />
    </Suspense>
  );
}
