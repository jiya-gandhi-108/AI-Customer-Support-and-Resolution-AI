"use client";

import { createContext, useContext, useEffect, useRef, useState } from "react";
import { getSession } from "@/lib/api";

export type RealtimeEvent = { event: string; data: Record<string, unknown> };
type Listener = (e: RealtimeEvent) => void;

type Ctx = { subscribe: (fn: Listener) => () => void; connected: boolean };
const RealtimeContext = createContext<Ctx>({ subscribe: () => () => {}, connected: false });

/** Parses an SSE byte stream into events. Exported for tests. */
export function createSseParser(onEvent: (e: RealtimeEvent) => void) {
  let buffer = "";
  return (chunk: string) => {
    buffer += chunk;
    let idx: number;
    while ((idx = buffer.indexOf("\n\n")) !== -1) {
      const raw = buffer.slice(0, idx);
      buffer = buffer.slice(idx + 2);
      let event = "message";
      const data: string[] = [];
      for (const line of raw.split("\n")) {
        if (line.startsWith(":")) continue;
        if (line.startsWith("event:")) event = line.slice(6).trim();
        else if (line.startsWith("data:")) data.push(line.slice(5).trim());
      }
      if (!data.length) continue;
      try {
        onEvent({ event, data: JSON.parse(data.join("\n")) });
      } catch {
        /* ignore malformed frame */
      }
    }
  };
}

/** One SSE connection per workspace, fanned out to subscribers. Reconnects with backoff. */
export function RealtimeProvider({ workspaceId, children }: { workspaceId: string | null; children: React.ReactNode }) {
  const listeners = useRef(new Set<Listener>());
  const [connected, setConnected] = useState(false);

  useEffect(() => {
    if (!workspaceId) return;
    let stopped = false;
    let controller: AbortController | null = null;
    let attempt = 0;

    const run = async () => {
      while (!stopped) {
        controller = new AbortController();
        try {
          const { token } = getSession();
          const res = await fetch("/api/stream", {
            headers: { Authorization: `Bearer ${token}`, "X-Workspace-Id": workspaceId, Accept: "text/event-stream" },
            signal: controller.signal,
          });
          if (!res.ok || !res.body) throw new Error(`stream ${res.status}`);
          setConnected(true);
          attempt = 0;
          const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
          const parse = createSseParser((e) => listeners.current.forEach((fn) => fn(e)));
          for (;;) {
            const { value, done } = await reader.read();
            if (done) break;
            parse(value);
          }
        } catch {
          /* fall through to reconnect */
        }
        setConnected(false);
        if (stopped) break;
        attempt += 1;
        await new Promise((r) => setTimeout(r, Math.min(30_000, 1000 * 2 ** Math.min(attempt, 5))));
      }
    };
    void run();
    return () => {
      stopped = true;
      controller?.abort();
    };
  }, [workspaceId]);

  const value = useRef<Ctx>({
    subscribe: (fn) => {
      listeners.current.add(fn);
      return () => listeners.current.delete(fn);
    },
    connected: false,
  });
  return (
    <RealtimeContext.Provider value={{ ...value.current, connected }}>{children}</RealtimeContext.Provider>
  );
}

export function useRealtime(handler: Listener) {
  const { subscribe } = useContext(RealtimeContext);
  const ref = useRef(handler);
  useEffect(() => {
    ref.current = handler;
  });
  useEffect(() => subscribe((e) => ref.current(e)), [subscribe]);
}

export function useRealtimeStatus() {
  return useContext(RealtimeContext).connected;
}
