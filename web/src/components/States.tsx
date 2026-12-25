import type { UseMutationResult, UseQueryResult } from "@tanstack/react-query";
import type { ReactNode } from "react";

// Every screen has loading, error and empty states (PL23.R8).

export function Loading({ what }: { what: string }) {
  return (
    <p className="state" role="status">
      Loading {what}…
    </p>
  );
}

export function ErrorState({ error }: { error: unknown }) {
  const message = error instanceof Error ? error.message : String(error);
  return (
    <p className="state error" role="alert">
      <span aria-hidden="true">✗ </span>
      Could not load: {message}
    </p>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <p className="state empty">{children}</p>;
}

export function Query<T>({
  query,
  what,
  empty,
  children,
}: {
  query: UseQueryResult<T>;
  what: string;
  empty?: ReactNode;
  children: (data: T) => ReactNode;
}) {
  if (query.isPending && query.fetchStatus === "idle") return null;
  if (query.isPending) return <Loading what={what} />;
  if (query.isError) return <ErrorState error={query.error} />;
  if (empty && Array.isArray(query.data) && query.data.length === 0) return <Empty>{empty}</Empty>;
  return <>{children(query.data)}</>;
}

/** Untrusted recorded text: escaped by React, shown as-is in a monospace block. */
export function RecordedText({ text, label }: { text: string; label: string }) {
  return (
    <pre className="recorded" aria-label={label}>
      {text}
    </pre>
  );
}

/** The server's reason when a write is refused; nothing while it has not failed. */
export function MutationError({ mutation }: { mutation: Pick<UseMutationResult<unknown, Error, never>, "error"> }) {
  if (!mutation.error) return null;
  return (
    <p className="state error" role="alert">
      <span aria-hidden="true">✗ </span>
      {mutation.error.message}
    </p>
  );
}

/** A link to a URL the service stored, shown only if it is https (never javascript: or data:). */
export function SafeLink({ href, children }: { href: string | null | undefined; children: ReactNode }) {
  if (!href || !/^https:\/\//.test(href)) return <>{children}</>;
  return (
    <a href={href} target="_blank" rel="noopener noreferrer">
      {children}
    </a>
  );
}
