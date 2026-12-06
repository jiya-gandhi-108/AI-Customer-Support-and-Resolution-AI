"use client";

import { useQuery } from "@tanstack/react-query";
import { CornerDownLeft, Search, Ticket, UserRound } from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "@/lib/api";
import { NAV_ITEMS } from "@/lib/navigation";
import type { SearchHit } from "@/lib/types";
import { cn } from "@/lib/utils";

type Result = { key: string; href: string; label: string; description: string; icon: typeof Search };

function useDebounced<T>(value: T, ms: number): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}

/** Global search across pages, tickets (#number or subject) and customers (name or email). */
export function GlobalSearch() {
  const router = useRouter();
  const inputRef = useRef<HTMLInputElement>(null);
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);

  const debounced = useDebounced(query.trim(), 200);
  const records = useQuery({
    queryKey: ["search", debounced],
    queryFn: () => api<SearchHit[]>("/search", { query: { q: debounced } }),
    enabled: debounced.length >= 2,
    staleTime: 10_000,
  });

  const results = useMemo<Result[]>(() => {
    const q = query.trim().toLowerCase();
    if (!q) return [];
    const pages: Result[] = NAV_ITEMS.filter(
      (i) => i.label.toLowerCase().includes(q) || i.description.toLowerCase().includes(q),
    )
      .slice(0, 4)
      .map((i) => ({ key: i.href, href: i.href, label: i.label, description: i.description, icon: i.icon }));
    const hits: Result[] = (records.data ?? []).map((h) => ({
      key: `${h.kind}:${h.id}`, href: h.href, label: h.title, description: h.subtitle ?? h.kind,
      icon: h.kind === "ticket" ? Ticket : UserRound,
    }));
    return [...hits, ...pages].slice(0, 10);
  }, [query, records.data]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        inputRef.current?.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const go = (href: string) => {
    router.push(href);
    setQuery("");
    setOpen(false);
    (document.activeElement as HTMLElement | null)?.blur();
  };

  return (
    <div className="relative w-full max-w-md">
      <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
      <input
        ref={inputRef}
        type="text"
        role="combobox"
        aria-expanded={open && results.length > 0}
        aria-controls="global-search-results"
        aria-label="Search"
        placeholder="Search…"
        value={query}
        onChange={(e) => {
          setQuery(e.target.value);
          setActive(0);
          setOpen(true);
        }}
        onFocus={() => setOpen(true)}
        onBlur={() => setTimeout(() => setOpen(false), 120)}
        onKeyDown={(e) => {
          if (e.key === "ArrowDown") {
            e.preventDefault();
            setActive((a) => Math.min(a + 1, results.length - 1));
          } else if (e.key === "ArrowUp") {
            e.preventDefault();
            setActive((a) => Math.max(a - 1, 0));
          } else if (e.key === "Enter" && results[active]) {
            go(results[active].href);
          } else if (e.key === "Escape") {
            setOpen(false);
            e.currentTarget.blur();
          }
        }}
        className="h-9 w-full rounded-md border border-border bg-surface-muted pl-9 pr-14 text-sm placeholder:text-muted-foreground focus:border-border-strong focus:bg-surface focus:outline-none"
      />
      <kbd className="pointer-events-none absolute right-2 top-1/2 hidden -translate-y-1/2 rounded border border-border bg-surface px-1.5 font-mono text-[10px] text-muted-foreground sm:block">
        Ctrl K
      </kbd>

      {open && query.trim() && (
        <ul
          id="global-search-results"
          role="listbox"
          className="absolute left-0 right-0 top-11 z-50 overflow-hidden rounded-lg border border-border bg-surface p-1 shadow-lg"
        >
          {results.length === 0 ? (
            <li className="px-3 py-6 text-center text-sm text-muted-foreground">
              {records.isFetching ? "Searching…" : <>No matches for “{query}”</>}
            </li>
          ) : (
            results.map((r, idx) => {
              const Icon = r.icon;
              return (
                <li
                  key={r.key}
                  role="option"
                  aria-selected={idx === active}
                  onMouseDown={(e) => {
                    e.preventDefault();
                    go(r.href);
                  }}
                  onMouseEnter={() => setActive(idx)}
                  className={cn(
                    "flex cursor-pointer items-center gap-3 rounded-md px-2 py-2",
                    idx === active && "bg-surface-muted",
                  )}
                >
                  <Icon className="size-4 text-muted-foreground" />
                  <div className="min-w-0 flex-1">
                    <p className="text-sm font-medium text-foreground">{r.label}</p>
                    <p className="truncate text-xs text-muted-foreground">{r.description}</p>
                  </div>
                  {idx === active && <CornerDownLeft className="size-3.5 text-muted-foreground" />}
                </li>
              );
            })
          )}
        </ul>
      )}
    </div>
  );
}
