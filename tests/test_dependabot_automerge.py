from __future__ import annotations

from scripts import dependabot_automerge as am

PIP = "dependabot/pip/python-5c486156fe"


def message(*deps: tuple[str, str]) -> str:
    """A Dependabot commit message with the given (name, patch/minor/major) updates."""
    lines = ["build(deps): Bump things", "", "Bumps things.", "", "---", "updated-dependencies:"]
    for name, kind in deps:
        lines += [
            f"- dependency-name: {name}",
            "  dependency-version: 1.2.3",
            "  dependency-type: direct:production",
            f"  update-type: version-update:semver-{kind}",
            "  dependency-group: python",
        ]
    return "\n".join(lines + ["...", "", "Signed-off-by: dependabot[bot] <support@github.com>"])


def test_updates_reads_every_dependency():
    msg = message(("pyphen", "minor"), ("reportlab", "patch"), ("torch", "major"))
    assert am.updates(msg) == {"pyphen": "minor", "reportlab": "patch", "torch": "major"}


def test_updates_ignores_a_message_without_metadata():
    assert am.updates("Bump filelock from 4.2.9 to 4.3.3") == {}


def test_patch_and_minor_pip_updates_are_merged():
    assert am.refusal(PIP, message(("pyphen", "minor"), ("reportlab", "patch"))) is None


def test_github_actions_updates_are_merged():
    assert am.refusal("dependabot/github_actions/actions/cache-5", message(("actions/cache", "minor"))) is None


def test_one_major_update_holds_the_whole_pr():
    reason = am.refusal(PIP, message(("pyphen", "minor"), ("torch", "major")))
    assert reason and "torch" in reason and "pyphen" not in reason


def test_docker_updates_are_never_merged():
    # python 3.11-slim -> 3.15-slim is "minor" to Dependabot
    reason = am.refusal("dependabot/docker/library/python-3.15-slim-bookworm", message(("library/python", "minor")))
    assert reason and "docker" in reason


def test_manual_packages_are_held():
    reason = am.refusal(PIP, message(("mlflow-skinny", "patch")))
    assert reason and "mlflow-skinny" in reason


def test_missing_metadata_is_held():
    assert am.refusal(PIP, "Bump filelock from 4.2.9 to 4.3.3")


def test_unfinished_checks_sorts_running_and_failed():
    rollup = [
        {"__typename": "CheckRun", "name": "test", "status": "COMPLETED", "conclusion": "SUCCESS"},
        {"__typename": "CheckRun", "name": "lint", "status": "COMPLETED", "conclusion": "SKIPPED"},
        {"__typename": "CheckRun", "name": "e2e", "status": "IN_PROGRESS", "conclusion": ""},
        {"__typename": "CheckRun", "name": "audit", "status": "COMPLETED", "conclusion": "FAILURE"},
        {"__typename": "CheckRun", "name": "ml", "status": "COMPLETED", "conclusion": "CANCELLED"},
        {"__typename": "StatusContext", "context": "ext/ok", "state": "SUCCESS"},
        {"__typename": "StatusContext", "context": "ext/wait", "state": "PENDING"},
        {"__typename": "StatusContext", "context": "ext/bad", "state": "ERROR"},
    ]
    assert am.unfinished_checks(rollup) == (["e2e", "ext/wait"], ["audit", "ml", "ext/bad"])


def test_all_passed_checks_leave_nothing():
    rollup = [{"__typename": "CheckRun", "name": "test", "status": "COMPLETED", "conclusion": "SUCCESS"}]
    assert am.unfinished_checks(rollup) == ([], [])
