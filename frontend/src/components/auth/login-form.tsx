"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Field, Input } from "@/components/ui/input";
import { errorMessage } from "@/lib/api";
import { useAuth } from "@/lib/auth";

export const DEMO_LOGIN = { email: "demo@resolveai.dev", password: "ResolveAI-demo-2026" };

function safeNext(next: string | null) {
  return next && next.startsWith("/") && !next.startsWith("//") ? next : "/overview";
}

export function LoginForm() {
  const { login, state } = useAuth();
  const router = useRouter();
  const params = useSearchParams();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const next = safeNext(params.get("next"));

  useEffect(() => {
    if (state.status === "authenticated") router.replace(next);
  }, [state.status, router, next]);

  const submit = async (e: React.FormEvent, creds?: { email: string; password: string }) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await login(creds?.email ?? email, creds?.password ?? password);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card>
      <CardContent className="py-6">
        <h1 className="text-lg font-semibold">Sign in</h1>
        <p className="mt-1 text-sm text-muted-foreground">Welcome back to your support workspace.</p>
        <form onSubmit={submit} className="mt-6 space-y-4" noValidate>
          <Field label="Email" htmlFor="email">
            <Input id="email" type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
          </Field>
          <Field label="Password" htmlFor="password">
            <Input id="password" type="password" autoComplete="current-password" required value={password}
              onChange={(e) => setPassword(e.target.value)} />
          </Field>
          {error ? <p role="alert" className="text-sm text-danger">{error}</p> : null}
          <Button type="submit" className="w-full" disabled={busy || !email || !password}>
            {busy ? "Signing in…" : "Sign in"}
          </Button>
        </form>
        <div className="mt-4 rounded-md border border-dashed border-border bg-surface-muted p-3 text-xs text-muted-foreground">
          Exploring? <button type="button" className="font-medium text-accent hover:underline" disabled={busy}
            onClick={(e) => submit(e, DEMO_LOGIN)}>Open the demo workspace</button> — fictional data, safe to change.
        </div>
        <p className="mt-6 text-center text-sm text-muted-foreground">
          New to ResolveAI? <Link href="/register" className="font-medium text-accent hover:underline">Create a workspace</Link>
        </p>
      </CardContent>
    </Card>
  );
}
