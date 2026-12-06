"use client";

import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import type { Member } from "@/lib/types";

export function useMembers() {
  return useQuery({ queryKey: ["members"], queryFn: () => api<Member[]>("/team/members"), staleTime: 60_000 });
}

/** Active members who can be assigned work (not viewers). */
export function useAssignableAgents() {
  const q = useMembers();
  const agents = (q.data ?? []).filter((m) => m.status === "active" && m.user_id && m.role !== "viewer");
  return { ...q, agents };
}
