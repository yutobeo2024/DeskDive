# Operating the DeskDive factory

This workflow serves [yutobeo2024/DeskDive](https://github.com/yutobeo2024/DeskDive).
Only the fork owner can queue work. Its output is a draft pull request into
the fork's main branch. A person reviews changes and decides when to merge.

## One-time installation

1. Enable Issues and Actions on the fork. Create the label `codex:ready`.
   Review the setup PR, check all five CI jobs, mark it ready and merge it.
   GitHub loads issue workflows from the default branch.
2. In [Environments](https://github.com/yutobeo2024/DeskDive/settings/environments),
   create `codex-agent` and `codex-publish`. For both, select **Selected branches
   and tags** and add only the **branch** `main`. Store these credentials in
   the corresponding environments. Do this before the first run.
3. In `codex-agent`, add the environment secret `OPENAI_API_KEY` from a
   dedicated [OpenAI API project](https://platform.openai.com/api-keys).
   The GitHub runner uses API billing. Configure spending alerts for this project.
4. [Register the private GitHub App](https://github.com/settings/apps/new?name=deskdive-factory-yutobeo2024&url=https%3A%2F%2Fgithub.com%2Fyutobeo2024%2FDeskDive&public=false&webhook_active=false&contents=write&pull_requests=write).
   Confirm Contents and Pull requests are read/write, with webhooks disabled.
   Generate a private key and install the app only on this fork. In
   `codex-publish`, set the environment variable `FACTORY_APP_CLIENT_ID` to its
   Client ID, and the secret `FACTORY_APP_PRIVATE_KEY` to the entire PEM, including
   its header and footer. The short-lived installation token allows GitHub to
   [trigger PR CI automatically](https://docs.github.com/en/actions/concepts/security/github_token).
5. Open [Actions → Codex factory](https://github.com/yutobeo2024/DeskDive/actions/workflows/codex-factory.yml)
   and select **Run workflow** on main. This checks App token creation and the
   presence of the API key. It spends no model tokens. The first actual issue
   tests API authorization, model access, patch generation and publication.
6. To enforce review, configure a [branch ruleset](https://github.com/yutobeo2024/DeskDive/settings/rules)
   targeting main after bootstrap. Require a pull request and the five CI
   checks listed below. Set one required approval for App-authored PRs if you
   also have a reviewer for your own PRs. The author cannot approve their own
   changes. Keep the App off bypass lists and leave automatic merging disabled.

## Normal operation

1. [Open an engineering task](https://github.com/yutobeo2024/DeskDive/issues/new?template=codex_task.yml).
   Capture observed behavior, reproduction, acceptance criteria and affected
   platforms. For a missing feature, describe the smallest usable outcome.
2. Triage duplicates, inspect the entire issue including Markdown source and
   remove sensitive data. Reserve security-sensitive or cross-cutting work for
   manual engineering. Apply `codex:ready` after review. The workflow uses the
   event's title and body. Comments and linked resources are outside its input.
3. The intake job checks the current issue, main commit and active PRs. The
   Codex job works on that exact base with read-only repository permissions.
   A fresh runner checks the diff and runs fmt, installer syntax, Clippy and
   Xvfb tests for default and Wayland builds. The publisher stages the same
   immutable artifact in a clean index, checks the issue and base again, and
   pushes a unique branch. The publish job never runs proposed code.
4. Open the PR from the issue comment. Check **CI / factory**, **CI / fmt and
   installer**, **CI / Linux**, **CI / macOS** and **CI / Windows**. Compare
   the code, test coverage and remaining hardware gaps with the original issue.
   Verify real input takeover, Stop and confirmation on applicable hardware.
5. Mark **Ready for review** when appropriate. Review the diff line by line,
   record any remaining observations, approve and merge into the fork. The PR
   links the issue with a closing keyword. Verify the original scenario again
   on the affected platform and reopen the issue if it persists.

## Boundaries and recovery

- Eligible changes add or edit regular `.rs` files under `src/` and `tests/`,
  or the two root READMEs. The limit is 20 files and 256 KiB per patch.
  Dependency, installer, automation and release changes use manual review.
- A run is serialized per issue. Removing the label or editing the issue
  invalidates the final check. Use **Cancel workflow** to stop compute immediately.
  If the base changed, inspect the issue and remove and reapply the label.
- A blocked response or failed Linux check stops publication. Read the failed
  job and the agent's report, improve the issue and reapply the label. Artifacts
  expire after three days. If a push succeeded but PR creation failed, inspect
  the branch shown in the log and open a draft from it or retry after cleanup.
- A red platform check leaves the PR in draft. Fix that branch and push again
  to rerun CI. To regenerate from main, close the old draft first and reapply
  the label. A new run will not overwrite a reviewer’s changes.
- To pause all new work, disable **Codex factory** in Actions. Cancel any running
  jobs separately. Rotate credentials in their environments if needed.
- For recurring failures, add a regression test or compiler constraint to the
  product. Review time to a passing PR, manual rework and reopened issues
  alongside API usage before expanding the scope.

## Local verification

Run `python -m unittest discover -s .github/factory -v` with Python 3.10+ and
Git, then `actionlint`. Tests use a disposable Git remote and simulate the
GitHub API. Platform commands are documented in [CONTRIBUTING.md](../../CONTRIBUTING.md).
