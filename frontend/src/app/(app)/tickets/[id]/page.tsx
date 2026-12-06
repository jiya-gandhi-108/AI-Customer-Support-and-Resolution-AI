import type { Metadata } from "next";
import { Suspense } from "react";
import { TicketDetail } from "@/components/tickets/ticket-detail";

export const metadata: Metadata = { title: "Ticket" };

export default function Page() {
  return (
    <Suspense>
      <TicketDetail />
    </Suspense>
  );
}
