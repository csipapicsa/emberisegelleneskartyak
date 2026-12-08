"""Merge a Dependabot PR once every check on it has passed, then start the workflows a push to main would.

Run by .github/workflows/dependabot-automerge.yml each time CI or an image workflow finishes on a PR. It
merges only when
- the PR is open against main, opened by dependabot[bot], every commit on it is Dependabot's, and its head
  is still the commit the checks ran on;
- it updates pip packages or GitHub Actions (never the Docker base image: python 3.11 -> 3.15 is "minor"
  to Dependabot), every update is a patch or minor version (Dependabot's commit metadata), and none is in
  MANUAL;
- every check on the head commit has finished and passed or was skipped. The workflows finish one by one;
  only the run that sees the last one done merges, the others stop with a notice.

A merge made with GITHUB_TOKEN creates no push event, so publish (CI) and the image workflows would not run
for the merge commit, and Promote would find no sha-<commit> image. workflow_dispatch is the one event
GITHUB_TOKEN can start, so after the merge this script dispatches CI on main, plus each image workflow that
ran on the PR (their pull_request and push path filters are the same).

    python scripts/dependabot_automerge.py SHA            # needs GH_TOKEN and GH_REPO (owner/name)
    python scripts/dependabot_automerge.py SHA --dry-run  # decide and print, change nothing
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess

DEPENDABOT = "dependabot[bot]"
ECOSYSTEM_BRANCHES = ("dependabot/pip/", "dependabot/github_actions/")
ALLOWED_UPDATES = {"patch", "minor"}
# Packages a person updates, together with something Dependabot doesn't touch.
MANUAL = {
    "mlflow-skinny": "same version as the MLflow server (deploy/mlflow/Dockerfile)",
}
# Image workflows that publish on a push to main; dispatched after the merge if they ran on the PR.
IMAGE_WORKFLOWS = ("ml-image.yml", "mlflow-image.yml")
PASSED = {"SUCCESS", "SKIPPED", "NEUTRAL"}

_UPDATE = re.compile(
    r"^- dependency-name: (?P<name>\S+)$(?:\n  .*$)*?\n  update-type: version-update:semver-(?P<type>\w+)$",
    re.MULTILINE,
)


def updates(message: str) -> dict[str, str]:
    """name -> patch/minor/major from the `updated-dependencies` metadata in a Dependabot commit message."""
    return {m["name"]: m["type"] for m in _UPDATE.finditer(message)}


def refusal(branch: str, message: str) -> str | None:
    """Why the updates in this PR can't be merged automatically, or None if they can."""
    if not branch.startswith(ECOSYSTEM_BRANCHES):
        return f"{branch}: only pip and GitHub Actions updates are merged automatically"
    found = updates(message)
    if not found:
        return "no update-type metadata in the commit message"
    major = sorted(name for name, kind in found.items() if kind not in ALLOWED_UPDATES)
    if major:
        return "not a patch or minor update: " + ", ".join(major)
    manual = sorted(set(found) & set(MANUAL))
    if manual:
        return "updated by hand: " + "; ".join(f"{name} ({MANUAL[name]})" for name in manual)
    return None


def unfinished_checks(rollup: list[dict]) -> tuple[list[str], list[str]]:
    """(still running, failed) check names from `gh pr view --json statusCheckRollup`."""
    running, failed = [], []
    for check in rollup:
        if check.get("__typename") == "StatusContext":  # commit statuses (none today), not Actions jobs
            name, state = check.get("context", "?"), check.get("state")
            done, ok = state not in ("PENDING", "EXPECTED"), state == "SUCCESS"
        else:
            name = check.get("name", "?")
            done, ok = check.get("status") == "COMPLETED", check.get("conclusion") in PASSED
        if not done:
            running.append(name)
        elif not ok:
            failed.append(name)
    return running, failed


def gh(*args: str) -> str:
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True).stdout


def notice(text: str) -> None:
    print(f"::notice::{text}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("sha", help="head commit the finished workflow ran on")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    repo, sha = os.environ["GH_REPO"], args.sha

    prs = [
        pr for pr in json.loads(gh("api", f"repos/{repo}/commits/{sha}/pulls"))
        if pr["state"] == "open" and pr["head"]["sha"] == sha and pr["base"]["ref"] == "main"
        and pr["head"]["repo"]["full_name"] == repo
    ]
    if len(prs) != 1:
        notice(f"no single open PR to main with head {sha[:7]} (already merged, or a newer push)")
        return 0
    pr = prs[0]
    number, branch = pr["number"], pr["head"]["ref"]
    if pr["user"]["login"] != DEPENDABOT:
        notice(f"#{number} is not a Dependabot PR")
        return 0

    commits = json.loads(gh("api", f"repos/{repo}/pulls/{number}/commits?per_page=100"))
    others = [c["sha"][:7] for c in commits if (c.get("author") or {}).get("login") != DEPENDABOT]
    if others or commits[-1]["sha"] != sha:
        notice(f"#{number} has commits not made by Dependabot ({', '.join(others)}): merge it by hand")
        return 0
    reason = refusal(branch, commits[-1]["commit"]["message"])
    if reason:
        notice(f"#{number} stays for a person to merge: {reason}")
        return 0

    rollup = json.loads(gh("pr", "view", str(number), "--json", "statusCheckRollup"))["statusCheckRollup"]
    running, failed = unfinished_checks(rollup)
    if failed:
        notice(f"#{number} not merged, failed checks: {', '.join(failed)}")
        return 0
    if running:
        notice(f"#{number} waits for: {', '.join(running)} (the run after the last one merges)")
        return 0

    runs = json.loads(gh("api", f"repos/{repo}/actions/runs?head_sha={sha}&event=pull_request&per_page=100"))
    ran = {run["path"].rsplit("/", 1)[-1] for run in runs["workflow_runs"]}
    dispatch = ["ci.yml", *(w for w in IMAGE_WORKFLOWS if w in ran)]

    print(f"Merging #{number} ({branch}), then dispatching on main: {', '.join(dispatch)}")
    if args.dry_run:
        return 0
    gh("pr", "merge", str(number), "--merge", "--match-head-commit", sha)
    for workflow in dispatch:
        gh("workflow", "run", workflow, "--ref", "main")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
