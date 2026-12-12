import type { Metadata } from "next";
import { notFound } from "next/navigation";
import Script from "next/script";
import { Suspense } from "react";

export const metadata: Metadata = { title: "Support", robots: { index: false } };

async function SupportChat({ params }: { params: Promise<{ key: string }> }) {
  const { key } = await params;
  if (!/^pk_[A-Za-z0-9_-]{8,60}$/.test(key)) notFound();
  return <Script src="/widget.js" data-workspace={key} data-mode="page" strategy="afterInteractive" />;
}

/**
 * Public support page: a shareable link customers can open without the company having a website widget.
 * It is the same chat as the widget (same API, same AI pipeline), in full-page mode.
 */
export default function SupportPage({ params }: PageProps<"/support/[key]">) {
  return (
    <main className="min-h-screen bg-surface-muted">
      <noscript>
        <p className="p-8 text-center text-sm text-muted-foreground">This support chat needs JavaScript turned on.</p>
      </noscript>
      <Suspense>
        <SupportChat params={params} />
      </Suspense>
    </main>
  );
}
