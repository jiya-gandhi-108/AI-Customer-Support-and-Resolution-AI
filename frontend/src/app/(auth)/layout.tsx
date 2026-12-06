export default function AuthLayout({ children }: LayoutProps<"/">) {
  return (
    <div className="flex min-h-screen items-center justify-center bg-background px-4 py-10">
      <div className="w-full max-w-sm">
        <div className="mb-8 flex items-center justify-center gap-2">
          <span className="flex size-8 items-center justify-center rounded-md bg-accent text-sm font-bold text-white">R</span>
          <span className="text-lg font-semibold tracking-tight">ResolveAI</span>
        </div>
        {children}
      </div>
    </div>
  );
}
