import { useSearchParams } from "react-router";

// The codes /api/v1/auth/callback puts in ?error= (evalservice/auth/oidc.py SignInError).
const ERRORS: Record<string, string> = {
  provider: "The identity provider could not be reached, or answered in a way the service does not accept.",
  request: "The identity provider sent the browser back without a sign-in code.",
  state: "That sign-in expired or was already used. Start again.",
  claims: "Your account at the identity provider has no verified email address.",
  token: "The identity provider's answer could not be verified.",
};

/** Only a path on this site: the server checks too (safe_return_to). */
export function returnPath(value: string | null): string {
  return value && value.startsWith("/") && !value.startsWith("//") && !value.startsWith("/\\") ? value : "/";
}

/** S9: sign in through the organization's identity provider (PL2.R1). */
export function SignIn() {
  const [params] = useSearchParams();
  const error = params.get("error");
  const login = `/api/v1/auth/login?return_to=${encodeURIComponent(returnPath(params.get("return_to")))}`;
  return (
    <main id="main" className="signin">
      <h1>Agent evals</h1>
      {error && (
        <p className="state error" role="alert">
          <span aria-hidden="true">✗ </span>
          {ERRORS[error] ?? "Sign-in failed."}
        </p>
      )}
      <p>Sign in with your organization's account. You then choose a tenant, if you are in more than one.</p>
      <p>
        <a className="button" href={login}>
          Sign in
        </a>
      </p>
    </main>
  );
}
