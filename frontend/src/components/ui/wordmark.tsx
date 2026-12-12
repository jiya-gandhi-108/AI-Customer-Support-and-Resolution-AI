import { cn } from "@/lib/utils";

/** The ResolveAI wordmark: just the name, set in the logo face (Syne ExtraBold). */
export function Wordmark({ className, short = false }: { className?: string; short?: boolean }) {
  return (
    <span className={cn("font-logo leading-none tracking-tight text-foreground", className)} aria-label="ResolveAI">
      {short ? (
        "R"
      ) : (
        <>
          Resolve<span className="text-accent">AI</span>
        </>
      )}
    </span>
  );
}
