"use client";

import { CheckCircle2, RefreshCw, XCircle } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { API_URL, getReadiness, type Readiness } from "@/lib/api";

const LABELS: Record<string, string> = {
  database: "PostgreSQL",
  pgvector: "pgvector extension",
  migrations: "Database migrations",
  redis: "Redis",
};

type State = { kind: "loading" } | { kind: "ok"; data: Readiness } | { kind: "error"; message: string };

export function SystemStatus() {
  const [state, setState] = useState<State>({ kind: "loading" });

  const load = useCallback(async () => {
    setState({ kind: "loading" });
    try {
      setState({ kind: "ok", data: await getReadiness() });
    } catch (e) {
      setState({ kind: "error", message: e instanceof Error ? e.message : "Request failed" });
    }
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void load();
  }, [load]);

  return (
    <Card>
      <CardHeader className="flex-row items-start justify-between gap-4">
        <div>
          <CardTitle>System status</CardTitle>
          <CardDescription>Live readiness of the API and its dependencies ({API_URL}).</CardDescription>
        </div>
        <Button variant="secondary" size="sm" onClick={load} disabled={state.kind === "loading"}>
          <RefreshCw className={state.kind === "loading" ? "animate-spin" : undefined} /> Refresh
        </Button>
      </CardHeader>
      <CardContent>
        {state.kind === "loading" && <p className="text-sm text-muted-foreground">Checking…</p>}
        {state.kind === "error" && (
          <div role="alert" className="rounded-md border border-red-200 bg-danger-soft px-3 py-2 text-sm text-danger">
            API unreachable: {state.message}
          </div>
        )}
        {state.kind === "ok" && (
          <ul className="divide-y divide-border">
            <li className="flex items-center justify-between pb-3">
              <span className="text-sm font-medium">Overall</span>
              <Badge tone={state.data.status === "ok" ? "success" : "warning"}>
                {state.data.status === "ok" ? "Operational" : "Degraded"}
              </Badge>
            </li>
            {Object.entries(state.data.checks).map(([key, check]) => (
              <li key={key} className="flex items-center justify-between py-2.5 text-sm">
                <span className="flex items-center gap-2">
                  {check.ok ? (
                    <CheckCircle2 className="size-4 text-success" aria-label="ok" />
                  ) : (
                    <XCircle className="size-4 text-danger" aria-label="failing" />
                  )}
                  {LABELS[key] ?? key}
                </span>
                <span className="font-mono text-xs text-muted-foreground">
                  {String(check.version ?? check.revision ?? check.error ?? (check.ok ? "ok" : "unavailable"))}
                </span>
              </li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}
