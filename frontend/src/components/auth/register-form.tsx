"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Field, Input } from "@/components/ui/input";
import { ApiError, errorMessage } from "@/lib/api";
import { useAuth } from "@/lib/auth";

export function RegisterForm() {
  const { register } = useAuth();
  const router = useRouter();
  const [form, setForm] = useState({ full_name: "", email: "", password: "", workspace_name: "" });
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (k: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement>) => setForm({ ...form, [k]: e.target.value });

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    setErrors({});
    try {
      await register(form);
      router.replace("/overview");
    } catch (err) {
      if (err instanceof ApiError && err.fields?.length) {
        setErrors(Object.fromEntries(err.fields.map((f) => [f.field, f.message.replace(/^Value error, /, "")])));
      } else setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card>
      <CardContent className="py-6">
        <h1 className="text-lg font-semibold">Create your workspace</h1>
        <p className="mt-1 text-sm text-muted-foreground">You&apos;ll be the owner. Invite your team afterwards.</p>
        <form onSubmit={submit} className="mt-6 space-y-4" noValidate>
          <Field label="Your name" htmlFor="full_name" error={errors.full_name}>
            <Input id="full_name" autoComplete="name" value={form.full_name} onChange={set("full_name")} />
          </Field>
          <Field label="Work email" htmlFor="email" error={errors.email}>
            <Input id="email" type="email" autoComplete="email" value={form.email} onChange={set("email")} />
          </Field>
          <Field label="Password" htmlFor="password" error={errors.password} hint="At least 10 characters, mixing letters with numbers or symbols.">
            <Input id="password" type="password" autoComplete="new-password" value={form.password} onChange={set("password")} />
          </Field>
          <Field label="Company or workspace name" htmlFor="workspace_name" error={errors.workspace_name}>
            <Input id="workspace_name" value={form.workspace_name} onChange={set("workspace_name")} />
          </Field>
          {error ? <p role="alert" className="text-sm text-danger">{error}</p> : null}
          <Button type="submit" className="w-full" disabled={busy}>{busy ? "Creating…" : "Create workspace"}</Button>
        </form>
        <p className="mt-6 text-center text-sm text-muted-foreground">
          Already have an account? <Link href="/login" className="font-medium text-accent hover:underline">Sign in</Link>
        </p>
      </CardContent>
    </Card>
  );
}
