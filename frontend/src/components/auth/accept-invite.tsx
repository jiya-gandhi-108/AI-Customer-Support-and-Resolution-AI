"use client";

import { useQuery } from "@tanstack/react-query";
import { useParams, useRouter } from "next/navigation";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { ErrorState } from "@/components/ui/error-state";
import { Field, Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { api, errorMessage } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { humanize } from "@/lib/format";

type InviteInfo = { workspace_name: string; email: string; role: string; has_account: boolean };

export function AcceptInvite() {
  const { token } = useParams<{ token: string }>();
  const { acceptInvite } = useAuth();
  const router = useRouter();
  const info = useQuery({ queryKey: ["invite", token], queryFn: () => api<InviteInfo>(`/auth/invites/${token}`, { auth: false }), retry: false });
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  if (info.isPending) return <Card><CardContent className="space-y-3 py-6"><Skeleton className="h-6 w-2/3" /><Skeleton className="h-9" /></CardContent></Card>;
  if (info.isError) return <Card><ErrorState error={info.error} /></Card>;
  const inv = info.data;

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await acceptInvite({ token, password, full_name: inv.has_account ? undefined : name });
      router.replace("/inbox");
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card>
      <CardContent className="py-6">
        <h1 className="text-lg font-semibold">Join {inv.workspace_name}</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          You were invited as <strong>{humanize(inv.role)}</strong> ({inv.email}).
        </p>
        <form onSubmit={submit} className="mt-6 space-y-4">
          {!inv.has_account && (
            <Field label="Your name" htmlFor="name">
              <Input id="name" value={name} onChange={(e) => setName(e.target.value)} required />
            </Field>
          )}
          <Field label={inv.has_account ? "Your existing password" : "Choose a password"} htmlFor="password"
            hint={inv.has_account ? undefined : "At least 10 characters, mixing letters with numbers or symbols."}>
            <Input id="password" type="password" value={password} onChange={(e) => setPassword(e.target.value)} required />
          </Field>
          {error ? <p role="alert" className="text-sm text-danger">{error}</p> : null}
          <Button type="submit" className="w-full" disabled={busy || !password}>{busy ? "Joining…" : "Accept invitation"}</Button>
        </form>
      </CardContent>
    </Card>
  );
}
