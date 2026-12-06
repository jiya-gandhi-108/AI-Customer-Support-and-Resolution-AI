"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Check, Copy, MoreHorizontal, UserPlus, Users } from "lucide-react";
import { useState } from "react";
import { PageHeader } from "@/components/layout/page-header";
import { Avatar } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { ConfirmDialog } from "@/components/ui/confirm";
import { Dialog, DialogContent, DialogFooter } from "@/components/ui/dialog";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Field, Input, Select } from "@/components/ui/input";
import { TableSkeleton } from "@/components/ui/skeleton";
import { useToast } from "@/components/ui/toast";
import { api, errorMessage } from "@/lib/api";
import { useSession } from "@/lib/auth";
import { humanize, relativeTime } from "@/lib/format";
import { useMembers } from "@/lib/queries";
import type { Member, Role } from "@/lib/types";

const ROLES: { value: Role; description: string }[] = [
  { value: "owner", description: "Everything, including billing and deleting the workspace" },
  { value: "admin", description: "Team, integrations and settings" },
  { value: "support_manager", description: "Approvals, SLA, automation, knowledge, bulk actions" },
  { value: "support_agent", description: "Conversations, tickets and customers" },
  { value: "viewer", description: "Read-only" },
];
const RANK: Record<Role, number> = { viewer: 0, support_agent: 1, support_manager: 2, admin: 3, owner: 4 };

function InviteDialog({ open, onOpenChange, myRole }: { open: boolean; onOpenChange: (o: boolean) => void; myRole: Role }) {
  const qc = useQueryClient();
  const toast = useToast();
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<Role>("support_agent");
  const [link, setLink] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const invite = useMutation({
    mutationFn: () => api<{ invite_url: string }>("/team/invites", { method: "POST", body: { email, role } }),
    onSuccess: (r) => { setLink(r.invite_url); qc.invalidateQueries({ queryKey: ["members"] }); },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const close = (o: boolean) => { onOpenChange(o); if (!o) { setLink(null); setEmail(""); setCopied(false); } };
  return (
    <Dialog open={open} onOpenChange={close}>
      <DialogContent title="Invite a teammate">
        {link ? (
          <div className="space-y-3">
            <p className="text-sm">Invitation created for <strong>{email}</strong>. Share this link with them. It expires in 7 days.</p>
            <div className="flex gap-2">
              <Input readOnly value={link} aria-label="Invitation link" onFocus={(e) => e.target.select()} />
              <Button variant="secondary" onClick={async () => { await navigator.clipboard.writeText(link); setCopied(true); }}>
                {copied ? <Check /> : <Copy />} {copied ? "Copied" : "Copy"}
              </Button>
            </div>
            <p className="text-xs text-muted-foreground">Invitation emails are sent automatically once an email integration is connected.</p>
            <DialogFooter><Button onClick={() => close(false)}>Done</Button></DialogFooter>
          </div>
        ) : (
          <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); invite.mutate(); }}>
            <Field label="Email" htmlFor="inv-email"><Input id="inv-email" type="email" value={email} onChange={(e) => setEmail(e.target.value)} autoFocus /></Field>
            <Field label="Role" htmlFor="inv-role" hint={ROLES.find((r) => r.value === role)?.description}>
              <Select id="inv-role" value={role} onChange={(e) => setRole(e.target.value as Role)}>
                {ROLES.filter((r) => RANK[r.value] <= RANK[myRole] && (r.value !== "owner" || myRole === "owner")).map((r) => (
                  <option key={r.value} value={r.value}>{humanize(r.value)}</option>
                ))}
              </Select>
            </Field>
            <DialogFooter>
              <Button type="button" variant="secondary" onClick={() => close(false)}>Cancel</Button>
              <Button type="submit" disabled={!email || invite.isPending}>{invite.isPending ? "Creating…" : "Create invitation"}</Button>
            </DialogFooter>
          </form>
        )}
      </DialogContent>
    </Dialog>
  );
}

export function TeamView() {
  const { user, workspace, can } = useSession();
  const qc = useQueryClient();
  const toast = useToast();
  const members = useMembers();
  const [inviting, setInviting] = useState(false);
  const [removing, setRemoving] = useState<Member | null>(null);
  const myRole = workspace!.role;

  const update = useMutation({
    mutationFn: ({ id, body }: { id: string; body: Record<string, unknown> }) => api(`/team/members/${id}`, { method: "PATCH", body }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["members"] }); toast.success("Member updated"); },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const manageable = (m: Member) => can("members:manage") && m.user_id !== user.id && RANK[m.role] <= RANK[myRole];

  return (
    <>
      <PageHeader title="Team" description="Members, invitations and role-based access."
        actions={can("members:invite") ? <Button onClick={() => setInviting(true)}><UserPlus /> Invite</Button> : undefined} />
      <Card>
        {members.isPending ? <TableSkeleton rows={4} /> : members.isError ? <ErrorState error={members.error} onRetry={() => members.refetch()} /> :
          !members.data.length ? <EmptyState icon={Users} title="No members" /> : (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead className="border-b border-border bg-surface-muted/60 text-left text-xs font-medium text-muted-foreground">
                  <tr><th className="px-4 py-2.5">Member</th><th className="px-4 py-2.5">Role</th><th className="px-4 py-2.5">Status</th>
                    <th className="px-4 py-2.5 text-right">Open tickets</th><th className="px-4 py-2.5 text-right">Open conversations</th>
                    <th className="px-4 py-2.5">Last sign-in</th><th className="w-12" /></tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {members.data.map((m) => (
                    <tr key={m.id}>
                      <td className="px-4 py-2.5">
                        <div className="flex items-center gap-3">
                          <Avatar name={m.full_name ?? m.email} />
                          <div className="min-w-0"><p className="truncate font-medium">{m.full_name ?? "Pending invite"}{m.user_id === user.id && <span className="ml-1 text-xs text-muted-foreground">(you)</span>}</p><p className="truncate text-xs text-muted-foreground">{m.email}</p></div>
                        </div>
                      </td>
                      <td className="px-4 py-2.5">
                        {manageable(m) && m.status !== "invited" ? (
                          <Select aria-label={`Role for ${m.email}`} className="h-8 w-44" value={m.role}
                            onChange={(e) => update.mutate({ id: m.id, body: { role: e.target.value } })}>
                            {ROLES.filter((r) => RANK[r.value] <= RANK[myRole] && (r.value !== "owner" || myRole === "owner")).map((r) => <option key={r.value} value={r.value}>{humanize(r.value)}</option>)}
                          </Select>
                        ) : humanize(m.role)}
                      </td>
                      <td className="px-4 py-2.5"><Badge tone={m.status === "active" ? "success" : m.status === "invited" ? "accent" : "neutral"}>{humanize(m.status)}</Badge></td>
                      <td className="px-4 py-2.5 text-right tabular-nums">{m.open_tickets}</td>
                      <td className="px-4 py-2.5 text-right tabular-nums">{m.open_conversations}</td>
                      <td className="px-4 py-2.5 text-muted-foreground">{relativeTime(m.last_login_at)}</td>
                      <td className="px-2 py-2.5">
                        {manageable(m) && (
                          <DropdownMenu>
                            <DropdownMenuTrigger asChild><Button variant="ghost" size="icon-sm" aria-label={`Actions for ${m.email}`}><MoreHorizontal /></Button></DropdownMenuTrigger>
                            <DropdownMenuContent>
                              {m.status === "active" && <DropdownMenuItem onSelect={() => update.mutate({ id: m.id, body: { status: "disabled" } })}>Deactivate</DropdownMenuItem>}
                              {m.status === "disabled" && <DropdownMenuItem onSelect={() => update.mutate({ id: m.id, body: { status: "active" } })}>Reactivate</DropdownMenuItem>}
                              <DropdownMenuItem className="text-danger" onSelect={() => setRemoving(m)}>{m.status === "invited" ? "Revoke invitation" : "Remove from workspace"}</DropdownMenuItem>
                            </DropdownMenuContent>
                          </DropdownMenu>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
      </Card>
      <InviteDialog open={inviting} onOpenChange={setInviting} myRole={myRole} />
      <ConfirmDialog open={!!removing} onOpenChange={(o) => !o && setRemoving(null)} destructive confirmLabel="Remove"
        title={`Remove ${removing?.full_name ?? removing?.email}?`}
        description="They will lose access to this workspace immediately. Their past activity stays in the audit log."
        onConfirm={async () => {
          try { await api(`/team/members/${removing!.id}`, { method: "DELETE" }); qc.invalidateQueries({ queryKey: ["members"] }); toast.success("Member removed"); }
          catch (e) { toast.error(errorMessage(e)); }
        }} />
    </>
  );
}
