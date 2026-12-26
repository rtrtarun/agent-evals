"""The permission table of platform-spec PL2 as data (PL2.R3).

Each route names one action; auth.require(action) lets a role through when its rank is at
least the action's minimum. No action edits a check or a verdict, for any role (PL2.R4):
stored results are insert-only, and a test scans the routes for one that could change them.
"""
ROLES = ("viewer", "author", "maintainer", "admin")

ACTIONS = {
    "read": "viewer",                 # see runs, reports, comparisons
    "evaluation.start": "author",     # start an evaluation
    "review.record": "author",        # record a review (PL11)
    "audit.read": "maintainer",       # read and verify the audit log (PL3)
    "imports.create": "maintainer",   # queue a trace import from Langfuse (PL21)
    "drafts.read": "author",          # the drafts inbox and a draft's case (S10, S11)
    "drafts.edit": "author",          # fill in fields to confirm; ask GitHub about a PR
    "drafts.reject": "author",        # reject a draft, with a reason
    "drafts.approve": "maintainer",   # open the pull request that adds the case
    "drafts.generate": "maintainer",  # queue synthetic drafts from a brief (PL17)
    "jobs.read": "author",            # the jobs screen (S12, PL5)
    "jobs.act": "maintainer",         # retry or discard a job (PL5.R5)
    "judge.start": "maintainer",      # queue the advisory judge for an evaluation (PL5.R6)
    "judge.align": "maintainer",      # judge criteria versions and alignments (PL14.R4)
    "export.start": "maintainer",     # queue a Langfuse export of an evaluation (PL5, B3)
    "alerts.manage": "maintainer",    # add, delete and mute alert rules (PL18)
    "online.submit": "author",        # send live traces to be scored online (PL22)
    "online.manage": "admin",         # turn online evaluation on or off, and its tag (PL22)
    "members.manage": "admin",        # members and roles
    "keys.manage": "admin",           # API keys
    "integrations.manage": "admin",   # Langfuse and GitHub credentials, limits
    "tenant.export": "admin",         # export this tenant (PL1.R6)
    "redaction.manage": "admin",      # allow list, extra patterns, patterns-only mode (PL19)
}

# Actions no tenant role grants: they need users.service_admin (a person, never an API key).
SERVICE_ACTIONS = {"tenants.manage": "create, list and delete tenants"}


def allows(role, action):
    if action in SERVICE_ACTIONS:
        return False
    return ROLES.index(role) >= ROLES.index(ACTIONS[action])


def minimum(action):
    return "service admin" if action in SERVICE_ACTIONS else ACTIONS[action]


# Routes that need no tenant role: anyone, or anyone signed in.
PUBLIC, SIGNED_IN = "public", "signed-in"


def openapi(action):
    """Route keyword arguments that put the action and its least role in the OpenAPI
    operation (x-action, x-minimum-role). Tests and docs build the route table from them."""
    least = action if action in (PUBLIC, SIGNED_IN) else minimum(action)
    return {"openapi_extra": {"x-action": action, "x-minimum-role": least}}
