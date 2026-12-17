"""Trusted coordination for the DeskDive issue-to-draft workflow."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import unicodedata


REPO = "yutobeo2024/DeskDive"
AGENTS = {"codex:ready": "codex", "claude:ready": "claude"}
NAMES = {"codex": "Codex", "claude": "Claude Code"}
ROOT = Path(__file__).resolve().parent
ALLOWED = re.compile(r"(?:src|tests)/(?:[\w-]+/)*[\w-]+\.rs|README(?:\.zh-CN)?\.md", re.ASCII)


def run(*args, data=None):
    return subprocess.run(args, input=data, stdout=subprocess.PIPE, check=True).stdout


def api(path, payload=None):
    args = ["gh", "api", f"repos/{REPO}/{path}"]
    if payload is None:
        return json.loads(run(*args))
    return json.loads(run(*args, "--method", "POST", "--input", "-",
                          data=json.dumps(payload).encode()))


def issue_agent(issue):
    labels = AGENTS.keys() & {label["name"] for label in issue["labels"]}
    if len(labels) != 1:
        raise ValueError("Review the issue and apply exactly one agent label.")
    return AGENTS[labels.pop()]


def event_issue():
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
    owner = REPO.split("/")[0]
    if (event["repository"]["full_name"] != REPO or event["sender"]["login"] != owner
            or event["action"] != "labeled" or event["label"]["name"] not in AGENTS
            or AGENTS[event["label"]["name"]] != issue_agent(event["issue"])
            or os.environ["GITHUB_REF"] != "refs/heads/main"):
        raise ValueError("Only owner-approved DeskDive issues on main are eligible.")
    return event["issue"]


def check_issue(issue):
    number = issue["number"]
    current = api(f"issues/{number}")
    if current["state"] != "open" or issue_agent(current) != issue_agent(issue):
        raise ValueError("Issue closed or agent approval changed.")
    if any(current.get(key) != issue.get(key) for key in ("title", "body")):
        raise ValueError("Issue changed. Review the new text and reapply the label.")
    if api("git/ref/heads/main")["object"]["sha"] != os.environ["GITHUB_SHA"]:
        raise ValueError("Main advanced. Reapply the label to use the new base.")
    heads = run("gh", "api", "--paginate", f"repos/{REPO}/pulls?state=open&per_page=100",
                "--jq", '.[] | select(.head.repo.full_name == .base.repo.full_name) | .head.ref')
    prefixes = tuple(f"{agent}/issue-{number}-" for agent in AGENTS.values())
    if any(head.startswith(prefixes) for head in heads.decode().splitlines()):
        raise ValueError("An open factory PR already exists for this issue.")


def issue_text(issue):
    title = issue["title"]
    body = issue.get("body") or ""
    text = title + body
    if not body.strip() or len(text) > 12000 or "<!--" in text:
        raise ValueError("Use a concise, visible issue description without HTML comments.")
    if any(unicodedata.category(c) in {"Cf", "Cc"} and c not in "\r\n\t" for c in text):
        raise ValueError("Remove hidden control characters from the issue.")
    return json.dumps({"title": title, "body": body}, ensure_ascii=False)


def result(folder):
    report = json.loads((folder / "result.json").read_text(encoding="utf-8"))
    for field in ("summary", "verification", "limitations"):
        if not isinstance(report.get(field), str) or not 0 < len(report[field].strip()) <= 4000:
            raise ValueError("Invalid agent report. Inspect the agent step.")
    if report.get("status") != "ready":
        raise ValueError("The agent could not verify this issue. See the agent step for details.")
    return report


def stage(folder):
    """Only touch the Git index. Never import or execute submitted source here."""
    result(folder)
    patch = folder / "changes.patch"
    if not 0 < patch.stat().st_size <= 256 * 1024:
        raise ValueError("Expected a nonempty patch of at most 256 KiB.")
    if run("git", "rev-parse", "HEAD").decode().strip() != os.environ["GITHUB_SHA"]:
        raise ValueError("Unexpected base commit.")
    run("git", "apply", "--cached", "--whitespace=error", str(patch))
    raw = run("git", "diff", "--cached", "--raw", "--no-renames", "-z", "HEAD")
    records = raw.split(b"\0")[:-1]
    if not 1 <= len(records) // 2 <= 20:
        raise ValueError("Expected changes to 1–20 files.")
    for meta, path in zip(records[::2], records[1::2], strict=True):
        old, new, _, _, status = meta.split()
        if (old not in (b":000000", b":100644") or new != b"100644"
                or status not in (b"A", b"M") or not ALLOWED.fullmatch(path.decode())):
            raise ValueError("Only regular Rust sources, tests and project READMEs may be added or edited.")
    stats = run("git", "diff", "--cached", "--numstat", "--no-renames", "HEAD")
    if any(row.startswith(b"-\t") for row in stats.splitlines()):
        raise ValueError("Binary changes are outside the factory scope.")
    run("git", "diff", "--cached", "--check", "HEAD")


def quoted(text):
    # Model output is data, never an issue command or a new Markdown section.
    return "\n".join("    " + line.replace("@", "@ ") for line in text.splitlines())


def publish(issue, folder):
    report = result(folder)
    number = issue["number"]
    run_id = os.environ["GITHUB_RUN_ID"]
    agent = issue_agent(issue)
    name = NAMES[agent]
    branch = f"{agent}/issue-{number}-{run_id}-{os.environ['GITHUB_RUN_ATTEMPT']}"
    title = f"DeskDive changes for issue #{number}"
    bot = os.environ["APP_SLUG"] + "[bot]"
    tree = run("git", "write-tree").decode().strip()
    commit = run("git", "-c", f"user.name={bot}", "-c", f"user.email={bot}@users.noreply.github.com",
                 "commit-tree", tree, "-p", os.environ["GITHUB_SHA"], "-m", title).decode().strip()
    run("git", "-c", "credential.helper=", "-c", "credential.helper=!gh auth git-credential",
        "push", f"https://github.com/{REPO}.git", f"{commit}:refs/heads/{branch}")
    body = f"""Closes #{number}

## Change reported by {name}

{quoted(report['summary'])}

## Verification

Independent Linux checks passed with default and Wayland features.
Review the [factory run](https://github.com/{REPO}/actions/runs/{run_id}) and this PR's CI checks.

Agent-reported reproduction and test results

{quoted(report['verification'])}

## Unverified and hardware checks

{quoted(report['limitations'])}

## AI assistance

{name} generated this change. Human review is pending.

- [ ] Review the full diff line by line, including tests and DeskDive safety boundaries.
- [ ] Confirm acceptance criteria, platform CI and any necessary hardware checks.
"""
    pr = api("pulls", {"title": title, "head": branch, "base": "main", "draft": True, "body": body})
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        print(f"pr={int(pr['number'])}", file=output)
    print(pr["html_url"])


def main():
    issue = event_issue()
    folder = Path(os.environ["RUNNER_TEMP"]) / "proposal"
    command = sys.argv[1]
    if command == "check":
        check_issue(issue)
        issue_text(issue)
    elif command == "prompt":
        instructions = (ROOT / "prompt.md").read_text(encoding="utf-8")
        agent = NAMES[issue_agent(issue)]
        task = f"Assigned agent: {agent}\n\n{instructions}\n{issue_text(issue)}"
        (ROOT / "task.md").write_text(task, encoding="utf-8")
    elif command == "stage":
        stage(folder)
    elif command == "publish":
        publish(issue, folder)
    else:
        raise ValueError("Unknown factory step.")


if __name__ == "__main__":
    main()
