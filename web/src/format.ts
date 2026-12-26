// Formatting only. Numbers are never computed here, only shown (PL23.R1).

/** A rate from the API as a percentage: no decimals in lists, one in detail. */
export function percent(rate: number | null | undefined, detail = false): string {
  if (rate === null || rate === undefined) return "n/a";
  return `${(rate * 100).toFixed(detail ? 1 : 0)}%`;
}

export const short = (hash: string | null | undefined, length = 8) => (hash ? hash.slice(0, length) : "none");

export function when(iso: string): string {
  return new Date(iso).toISOString().replace("T", " ").slice(0, 16) + " UTC";
}

/** PL15: a run's cost and latency as recorded, or "not recorded". Shown, never graded. */
export function usd(value: number | null | undefined): string {
  if (value === null || value === undefined) return "not recorded";
  return `$${value < 0.01 ? value.toFixed(4) : value.toFixed(2)}`;
}

export function duration(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return "not recorded";
  return ms < 1000 ? `${ms.toFixed(ms < 100 ? 1 : 0)} ms` : `${(ms / 1000).toFixed(1)} s`;
}
