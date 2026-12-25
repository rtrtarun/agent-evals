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
