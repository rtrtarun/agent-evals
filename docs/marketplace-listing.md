# Marketplace listing

This page gives the steps to list the GitHub Action and the Claude Code plugin. The owner does each step. Listing is free in both places.

## What is ready

| Item | Where | State |
|---|---|---|
| GitHub Action | `action.yml` | Name, description (124 characters), icon and colour are set |
| Claude Code plugin | `.claude-plugin/plugin.json` | `claude plugin validate .` passes. The only warning is that Claude Code does not load the root `CLAUDE.md` for plugin users |
| Plugin marketplace | `.claude-plugin/marketplace.json` | Lists the plugin at the repository root |
| Plugin icon | `.claude-plugin/icon.png` | 512 by 512 pixels, PNG |

## GitHub Marketplace (the Action)

GitHub requires these items:

- The repository is public.
- `action.yml` is at the root of the repository.
- The action name is unique on GitHub Marketplace. GitHub checks the name when you publish.
- The account has two-factor authentication.
- The owner accepts the GitHub Marketplace Developer Agreement.

Do these steps:

1. Merge the pull request that adds this page.
2. On GitHub, open **Releases** and select **Draft a new release**.
3. Select **Publish this Action to the GitHub Marketplace**.
4. Accept the agreement if GitHub asks for it.
5. Select the primary category **Testing** and the second category **Continuous integration**.
6. Create the tag `v1.0.0` on `main` and give the release a title.
7. Select **Publish release**.
8. Create the tag `v1` on the same commit, so that `uses: rtrtarun/agent-evals@v1` in the README works.

If GitHub refuses the name, change `name` in `action.yml`, and change the name in the README and on this page.

## Claude Code plugin

After the merge, anyone can install the plugin from this repository. See [Claude Code plugin](../README.md#claude-code-plugin). No account is necessary.

To list the plugin in the Anthropic plugin directory, the owner submits it. The submission needs a paid Claude plan. The directory listing is free. Before you submit, do these steps:

1. Run `claude plugin validate --profile directory .` and make sure that it passes.
   On 2026-12-29 this command passed. The directory checks found nothing. It gave two notes: Claude Code does not load the root `CLAUDE.md` for plugin users, and `plugin.json` does not declare network hosts. The server uses no network, so no host is necessary.
2. Add `supportUrl` to `.claude-plugin/plugin.json` if you want a support link on the listing.
3. Add `privacyPolicyUrl` if the directory asks for it. The server sends no data, so the policy can be one short page.

The icon is read one time only, when you first save or submit the plugin. Change `.claude-plugin/icon.png` before that time if you want a different icon.

## How to measure interest

| Place | What to count | Where to see it |
|---|---|---|
| GitHub | Stars, forks, and workflows that use the action | The repository page and **Insights** |
| GitHub Marketplace | Views and installs of the listing | The listing page |
| Claude Code | Installs of the plugin | The directory listing, after it is listed |

A target for the first 30 days is about 100 stars, 25 active installs or one customer who pays. This target is an estimate, not a benchmark.

## What is not done

- The checks grade a cloud disk agent only. To be useful in other domains, the tool needs the generalization plan (M5). See [generalization.md](milestones/generalization.md).
- `claude --plugin-dir . mcp list` shows that Claude Code loads the plugin and finds the server file. Nobody used the tools in a live Claude Code session. The unit test starts the server from another folder and lists its tools.
