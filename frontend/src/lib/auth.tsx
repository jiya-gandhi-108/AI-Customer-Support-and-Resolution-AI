"use client";

import { useQueryClient } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { api, onUnauthorized, setSession } from "@/lib/api";
import type { TokenResponse, User, Workspace, WorkspaceSummary } from "@/lib/types";

const WS_KEY = "resolveai.workspace";

type AuthState =
  | { status: "loading" }
  | { status: "anonymous" }
  | {
      status: "authenticated";
      user: User;
      workspaces: WorkspaceSummary[];
      workspace: Workspace | null;
    };

type AuthContextValue = {
  state: AuthState;
  login: (email: string, password: string) => Promise<void>;
  register: (data: { full_name: string; email: string; password: string; workspace_name: string }) => Promise<void>;
  acceptInvite: (data: { token: string; full_name?: string; password: string }) => Promise<void>;
  logout: () => Promise<void>;
  switchWorkspace: (id: string) => Promise<void>;
  refreshWorkspace: () => Promise<void>;
  reloadWorkspaces: () => Promise<void>;
  updateProfile: (data: { full_name: string }) => Promise<void>;
  can: (permission: string) => boolean;
};

const AuthContext = createContext<AuthContextValue | null>(null);

function storedWorkspace(): string | null {
  try {
    return window.localStorage.getItem(WS_KEY);
  } catch {
    return null;
  }
}
function storeWorkspace(id: string | null) {
  try {
    if (id) window.localStorage.setItem(WS_KEY, id);
    else window.localStorage.removeItem(WS_KEY);
  } catch {
    /* storage unavailable */
  }
}

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [state, setState] = useState<AuthState>({ status: "loading" });
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const queryClient = useQueryClient();

  const refreshRef = useRef<() => Promise<string | null>>(async () => null);
  const scheduleRefresh = useCallback((expiresIn: number) => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => void refreshRef.current(), Math.max(expiresIn - 60, 15) * 1000);
  }, []);

  const loadWorkspace = useCallback(async (workspaces: WorkspaceSummary[], preferred?: string | null) => {
    const pick = workspaces.find((w) => w.id === preferred) ?? workspaces[0] ?? null;
    setSession({ workspaceId: pick?.id ?? null });
    storeWorkspace(pick?.id ?? null);
    if (!pick) return null;
    return api<Workspace>("/workspace");
  }, []);

  const applyTokens = useCallback(
    async (res: TokenResponse, preferredWs?: string | null) => {
      setSession({ token: res.access_token });
      scheduleRefresh(res.expires_in);
      const workspace = await loadWorkspace(res.workspaces, preferredWs ?? storedWorkspace());
      setState({ status: "authenticated", user: res.user, workspaces: res.workspaces, workspace });
    },
    [loadWorkspace, scheduleRefresh],
  );

  const refreshToken = useCallback(async (): Promise<string | null> => {
    try {
      const res = await api<TokenResponse>("/auth/refresh", { method: "POST", auth: false });
      setSession({ token: res.access_token });
      scheduleRefresh(res.expires_in);
      setState((s) =>
        s.status === "authenticated" ? { ...s, user: res.user, workspaces: res.workspaces } : s,
      );
      return res.access_token;
    } catch {
      setSession({ token: null, workspaceId: null });
      setState({ status: "anonymous" });
      return null;
    }
  }, [scheduleRefresh]);

  useEffect(() => {
    refreshRef.current = refreshToken;
    onUnauthorized(refreshToken);
    let cancelled = false;
    (async () => {
      try {
        const res = await api<TokenResponse>("/auth/refresh", { method: "POST", auth: false });
        if (!cancelled) await applyTokens(res);
      } catch {
        if (!cancelled) setState({ status: "anonymous" });
      }
    })();
    return () => {
      cancelled = true;
      if (timer.current) clearTimeout(timer.current);
    };
  }, [applyTokens, refreshToken]);

  const login = useCallback(
    async (email: string, password: string) => {
      const res = await api<TokenResponse>("/auth/login", { method: "POST", body: { email, password }, auth: false });
      queryClient.clear();
      await applyTokens(res);
    },
    [applyTokens, queryClient],
  );

  const register = useCallback(
    async (data: { full_name: string; email: string; password: string; workspace_name: string }) => {
      const res = await api<TokenResponse>("/auth/register", { method: "POST", body: data, auth: false });
      queryClient.clear();
      await applyTokens(res, res.workspaces[0]?.id);
    },
    [applyTokens, queryClient],
  );

  const acceptInvite = useCallback(
    async (data: { token: string; full_name?: string; password: string }) => {
      const res = await api<TokenResponse>("/auth/invites/accept", { method: "POST", body: data, auth: false });
      queryClient.clear();
      await applyTokens(res);
    },
    [applyTokens, queryClient],
  );

  const logout = useCallback(async () => {
    try {
      await api("/auth/logout", { method: "POST", auth: false });
    } finally {
      if (timer.current) clearTimeout(timer.current);
      setSession({ token: null, workspaceId: null });
      queryClient.clear();
      setState({ status: "anonymous" });
    }
  }, [queryClient]);

  const switchWorkspace = useCallback(
    async (id: string) => {
      if (state.status !== "authenticated") return;
      const workspace = await loadWorkspace(state.workspaces, id);
      queryClient.clear();
      setState({ ...state, workspace });
    },
    [state, loadWorkspace, queryClient],
  );

  const refreshWorkspace = useCallback(async () => {
    const ws = await api<Workspace>("/workspace");
    setState((s) => (s.status === "authenticated" ? { ...s, workspace: ws } : s));
  }, []);

  const reloadWorkspaces = useCallback(async () => {
    const list = await api<WorkspaceSummary[]>("/workspaces");
    setState((s) => (s.status === "authenticated" ? { ...s, workspaces: list } : s));
  }, []);

  const updateProfile = useCallback(async (data: { full_name: string }) => {
    const me = await api<{ user: User }>("/auth/me", { method: "PATCH", body: data });
    setState((s) => (s.status === "authenticated" ? { ...s, user: me.user } : s));
    void queryClient.invalidateQueries({ queryKey: ["members"] });
  }, [queryClient]);

  const can = useCallback(
    (permission: string) => state.status === "authenticated" && !!state.workspace?.permissions.includes(permission),
    [state],
  );

  const value = useMemo(
    () => ({ state, login, register, acceptInvite, logout, switchWorkspace, refreshWorkspace, reloadWorkspaces, updateProfile, can }),
    [state, login, register, acceptInvite, logout, switchWorkspace, refreshWorkspace, reloadWorkspaces, updateProfile, can],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
}

/** Narrowed accessor for pages rendered inside the authenticated shell. */
export function useSession() {
  const { state, can } = useAuth();
  if (state.status !== "authenticated") throw new Error("useSession used outside an authenticated shell");
  return { user: state.user, workspace: state.workspace, workspaces: state.workspaces, can };
}
