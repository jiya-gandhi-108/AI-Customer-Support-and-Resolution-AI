"use client";

import { Bell, Building2, Check, ChevronsUpDown, LogOut, Menu, Plus, Settings } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { GlobalSearch } from "@/components/layout/global-search";
import { Avatar } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter } from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { EmptyState } from "@/components/ui/empty-state";
import { Field, Input } from "@/components/ui/input";
import { useToast } from "@/components/ui/toast";
import { api, errorMessage } from "@/lib/api";
import { useAuth, useSession } from "@/lib/auth";
import { humanize } from "@/lib/format";
import { useRealtimeStatus } from "@/lib/realtime";
import type { WorkspaceSummary } from "@/lib/types";

function NewWorkspaceDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const { reloadWorkspaces, switchWorkspace } = useAuth();
  const toast = useToast();
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent title="Create workspace" description="Each workspace keeps its own customers, tickets and settings.">
        <form
          onSubmit={async (e) => {
            e.preventDefault();
            setBusy(true);
            try {
              const ws = await api<WorkspaceSummary>("/workspaces", { method: "POST", body: { name } });
              await reloadWorkspaces();
              await switchWorkspace(ws.id);
              toast.success(`Created ${ws.name}`);
              onOpenChange(false);
              setName("");
            } catch (err) {
              toast.error(errorMessage(err));
            } finally {
              setBusy(false);
            }
          }}
        >
          <Field label="Name" htmlFor="ws-name">
            <Input id="ws-name" value={name} onChange={(e) => setName(e.target.value)} autoFocus />
          </Field>
          <DialogFooter>
            <Button type="submit" disabled={busy || name.trim().length < 2}>{busy ? "Creating…" : "Create"}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

export function Topbar({ onOpenMobileNav }: { onOpenMobileNav: () => void }) {
  const { user, workspace, workspaces } = useSession();
  const { switchWorkspace, logout } = useAuth();
  const router = useRouter();
  const live = useRealtimeStatus();
  const [creating, setCreating] = useState(false);

  return (
    <header className="sticky top-0 z-30 flex h-14 items-center gap-3 border-b border-border bg-surface/95 px-4 backdrop-blur md:px-6">
      <Button variant="ghost" size="icon-sm" className="md:hidden" aria-label="Open navigation" onClick={onOpenMobileNav}>
        <Menu />
      </Button>

      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button variant="secondary" size="sm" className="max-w-44 sm:max-w-60" aria-label="Switch workspace">
            <Building2 />
            <span className="truncate">{workspace?.name}</span>
            <ChevronsUpDown className="text-muted-foreground" />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start" className="w-72">
          <DropdownMenuLabel>Workspaces</DropdownMenuLabel>
          {workspaces.map((w) => (
            <DropdownMenuItem key={w.id} onSelect={() => void switchWorkspace(w.id).then(() => router.push("/overview"))}>
              <Building2 />
              <span className="flex-1 truncate">{w.name}</span>
              {w.is_demo && <Badge tone="warning">Demo</Badge>}
              {w.id === workspace?.id && <Check className="!text-accent" />}
            </DropdownMenuItem>
          ))}
          <DropdownMenuSeparator />
          <DropdownMenuItem onSelect={() => setCreating(true)}>
            <Plus /> New workspace
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      {workspace?.is_demo && <Badge tone="warning" className="hidden lg:inline-flex">Demo workspace · fictional data</Badge>}

      <div className="hidden flex-1 justify-center sm:flex">
        <GlobalSearch />
      </div>
      <div className="flex-1 sm:hidden" />

      <span
        className={`hidden size-2 rounded-full sm:block ${live ? "bg-success" : "bg-border-strong"}`}
        title={live ? "Live updates connected" : "Live updates reconnecting"}
        aria-label={live ? "Live updates connected" : "Live updates reconnecting"}
      />

      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button variant="ghost" size="icon-sm" aria-label="Notifications">
            <Bell />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent className="w-80 p-0">
          <div className="border-b border-border px-4 py-3 text-sm font-semibold">Notifications</div>
          <EmptyState icon={Bell} title="You're all caught up" description="SLA alerts, approvals and mentions appear here." className="py-8" />
        </DropdownMenuContent>
      </DropdownMenu>

      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <button type="button" aria-label="User menu" className="rounded-full">
            <Avatar name={user.full_name} />
          </button>
        </DropdownMenuTrigger>
        <DropdownMenuContent className="w-60">
          <div className="px-2 py-2">
            <p className="truncate text-sm font-medium">{user.full_name}</p>
            <p className="truncate text-xs text-muted-foreground">{user.email}</p>
            {workspace && <p className="mt-1 text-xs text-muted-foreground">{humanize(workspace.role)} · {workspace.name}</p>}
          </div>
          <DropdownMenuSeparator />
          <DropdownMenuItem asChild>
            <Link href="/settings">
              <Settings /> Settings
            </Link>
          </DropdownMenuItem>
          <DropdownMenuItem onSelect={() => void logout().then(() => router.replace("/login"))}>
            <LogOut /> Sign out
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      <NewWorkspaceDialog open={creating} onOpenChange={setCreating} />
    </header>
  );
}
