import Link from "next/link";
import { Button } from "@/components/ui/button";

export default function NotFound() {
  return (
    <div className="flex min-h-screen flex-col items-center justify-center gap-3 text-center">
      <p className="text-sm font-medium text-accent">404</p>
      <h1 className="text-2xl font-semibold">Page not found</h1>
      <Button asChild variant="secondary">
        <Link href="/overview">Back to overview</Link>
      </Button>
    </div>
  );
}
