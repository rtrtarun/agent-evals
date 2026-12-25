"""OIDC sign-in: authorization code with PKCE (PL2.R1, D4 A, M2.3).

    GET /api/v1/auth/login        start(): store state, nonce and verifier; redirect to the IdP
    GET /api/v1/auth/callback     finish(): use the state once, exchange the code, check the
                                  ID token, and return who signed in

The service stores no passwords. The ID token is checked with joserfc (Authlib's JOSE
library): signature by the provider's published keys (asymmetric algorithms only), issuer,
audience, expiry and the nonce of this sign-in. The PKCE challenge comes from Authlib.
Discovery and keys are fetched over HTTPS with httpx and cached; an unknown key id fetches
the keys once more, so the provider can rotate them.
"""
import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import httpx
from authlib.oauth2.rfc7636 import create_s256_code_challenge
from joserfc import jwt
from joserfc.errors import JoseError
from joserfc.jwk import KeySet

ALGORITHMS = ["RS256", "PS256", "ES256"]   # never "none" or a shared-secret algorithm
LOGIN_TTL = timedelta(minutes=10)


class SignInError(Exception):
    """The sign-in cannot complete. code is a short word for the sign-in page."""

    def __init__(self, code, detail):
        super().__init__(detail)
        self.code = code


def _sha(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def safe_return_to(value):
    """A path on this site only: '/runs?x=1' yes; '//evil.example', 'https://...' no."""
    if not value or not value.startswith("/") or value.startswith("//") or "\\" in value:
        return "/"
    return value[:500]


class Provider:
    def __init__(self, settings, http=None):
        self.settings = settings
        self.http = http or httpx.Client(timeout=10, follow_redirects=False)
        self._metadata = None
        self._keys = None
        self._keys_at = None

    @property
    def redirect_uri(self):
        return f"{self.settings.public_url}/api/v1/auth/callback"

    def _json(self, method, url, **kwargs):
        if not url.startswith("https://"):
            raise SignInError("provider", f"the identity provider URL is not https: {url}")
        try:
            response = self.http.request(method, url, **kwargs)
        except httpx.HTTPError as error:
            raise SignInError("provider", f"identity provider unreachable: {error}") from error
        if response.status_code != 200:
            raise SignInError("provider", f"{url} answered {response.status_code}")
        try:
            return response.json()
        except ValueError as error:
            raise SignInError("provider", f"{url} did not answer JSON") from error

    def metadata(self):
        if self._metadata is None:
            issuer = self.settings.oidc_issuer.rstrip("/")
            found = self._json("GET", f"{issuer}/.well-known/openid-configuration")
            if found.get("issuer", "").rstrip("/") != issuer:
                raise SignInError("provider", "discovery names a different issuer")
            self._metadata = found
        return self._metadata

    def keys(self, refresh=False):
        """The provider's keys. refresh fetches them again, at most once a minute."""
        now = datetime.now(timezone.utc)
        stale = refresh and (self._keys_at is None or now - self._keys_at > timedelta(minutes=1))
        if self._keys is None or stale:
            self._keys = KeySet.import_key_set(self._json("GET", self.metadata()["jwks_uri"]))
            self._keys_at = now
        return self._keys

    def start(self, conn, return_to):
        """Record one sign-in attempt and return the provider URL to send the browser to."""
        state, nonce = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64)
        conn.execute("DELETE FROM oidc_logins WHERE created_at < now() - %s", (LOGIN_TTL,))
        conn.execute("INSERT INTO oidc_logins (state_sha256, code_verifier, nonce, return_to) "
                     "VALUES (%s, %s, %s, %s)",
                     (_sha(state), verifier, nonce, safe_return_to(return_to)))
        query = urlencode({
            "response_type": "code", "client_id": self.settings.oidc_client_id,
            "redirect_uri": self.redirect_uri, "scope": "openid email profile",
            "state": state, "nonce": nonce,
            "code_challenge": create_s256_code_challenge(verifier),
            "code_challenge_method": "S256"})
        return f"{self.metadata()['authorization_endpoint']}?{query}"

    def finish(self, conn, code, state, now=None):
        """Complete a sign-in. Returns {"subject", "email", "name", "return_to"}."""
        if not code or not state:
            raise SignInError("request", "the provider sent no code or state")
        attempt = conn.execute("DELETE FROM oidc_logins WHERE state_sha256 = %s RETURNING *",
                               (_sha(state),)).fetchone()   # used once, even if it fails
        now = now or datetime.now(timezone.utc)
        if attempt is None or now - attempt["created_at"] > LOGIN_TTL:
            raise SignInError("state", "unknown or expired sign-in; start again")
        tokens = self._json(
            "POST", self.metadata()["token_endpoint"],
            data={"grant_type": "authorization_code", "code": code,
                  "redirect_uri": self.redirect_uri, "code_verifier": attempt["code_verifier"]},
            auth=(self.settings.oidc_client_id, self.settings.oidc_client_secret))
        claims = self._verify(tokens.get("id_token"), attempt["nonce"])
        if not claims.get("email"):
            raise SignInError("claims", "the identity provider sent no email")
        if claims.get("email_verified") is False:
            raise SignInError("claims", "the identity provider says the email is not verified")
        return {"subject": f"{self.settings.oidc_issuer.rstrip('/')} {claims['sub']}",
                "email": claims["email"], "name": claims.get("name") or claims["email"],
                "return_to": attempt["return_to"]}

    def _verify(self, id_token, nonce):
        if not id_token:
            raise SignInError("token", "the token response has no id_token")
        try:
            try:
                token = jwt.decode(id_token, self.keys(), algorithms=ALGORITHMS)
            except (ValueError, JoseError):   # perhaps a rotated key: fetch the keys again
                token = jwt.decode(id_token, self.keys(refresh=True), algorithms=ALGORITHMS)
            jwt.JWTClaimsRegistry(
                leeway=60,
                iss={"essential": True, "value": self.metadata()["issuer"]},
                aud={"essential": True, "value": self.settings.oidc_client_id},
                sub={"essential": True}, exp={"essential": True},
                nonce={"essential": True, "value": nonce}).validate(token.claims)
        except (ValueError, JoseError) as error:
            raise SignInError("token", f"ID token refused: {error}") from error
        return token.claims
