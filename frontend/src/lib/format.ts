export function humanize(value: string | null | undefined): string {
  if (!value) return "—";
  const s = value.replace(/_/g, " ");
  return s.charAt(0).toUpperCase() + s.slice(1);
}

export function relativeTime(iso: string | null | undefined, now = Date.now()): string {
  if (!iso) return "—";
  const diff = Math.round((now - new Date(iso).getTime()) / 1000);
  const abs = Math.abs(diff);
  const fmt = (n: number, unit: string) => `${n}${unit}`;
  let out: string;
  if (abs < 45) out = "just now";
  else if (abs < 3600) out = fmt(Math.round(abs / 60), "m");
  else if (abs < 86400) out = fmt(Math.round(abs / 3600), "h");
  else if (abs < 86400 * 30) out = fmt(Math.round(abs / 86400), "d");
  else return new Date(iso).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
  if (out === "just now") return out;
  return diff >= 0 ? `${out} ago` : `in ${out}`;
}

export function dateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

export function money(amount: string | number, currency = "USD"): string {
  return new Intl.NumberFormat(undefined, { style: "currency", currency }).format(Number(amount));
}

export function initials(name: string | null | undefined): string {
  if (!name) return "?";
  return name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((p) => p[0]!.toUpperCase())
    .join("");
}

const LANG_NAMES: Record<string, string> = {
  en: "English", hi: "Hindi", es: "Spanish", fr: "French", de: "German", pt: "Portuguese", ar: "Arabic",
};
export const languageName = (code: string | null | undefined) => (code ? LANG_NAMES[code] ?? code : "—");
export const RTL_LANGS = new Set(["ar"]);
