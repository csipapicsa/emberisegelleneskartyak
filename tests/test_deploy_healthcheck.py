"""Every container unit that waits for "healthy" sets its own healthcheck.

podman ignores the HEALTHCHECK of an OCI image, and CI pushes OCI images since 2026-11-14. A unit with
Notify=healthy but no HealthCmd= then fails to start ('sdnotify policy "healthy" requires a healthcheck'), and
auto-update rolls staging back every 5 minutes (it did, from 2026-11-14 to 2026-12-17).
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CONTAINERS = ROOT / "deploy" / "containers"
GAME_UNITS = ["eek-staging.container", "eek-prod.container"]


def values(text: str, key: str) -> list[str]:
    return re.findall(rf"^{key}=(.*)$", text, flags=re.M)


def dockerfile_healthcheck() -> dict[str, str]:
    text = (ROOT / "Dockerfile").read_text().replace("\\\n", " ")
    line = re.search(r"^HEALTHCHECK (.*)$", text, flags=re.M).group(1)
    options = dict(re.findall(r"--([a-z-]+)=(\S+)", line))
    exec_form = re.search(r"CMD \[(.*)\]", line).group(1)
    argv = re.findall(r'"((?:[^"\\]|\\.)*)"', exec_form)
    return {"interval": options["interval"], "timeout": options["timeout"],
            "start-period": options["start-period"], "retries": options["retries"], "argv": argv}


@pytest.mark.parametrize("path", sorted(p.name for p in CONTAINERS.glob("*.container")))
def test_a_unit_that_waits_for_healthy_has_its_own_healthcheck(path):
    text = (CONTAINERS / path).read_text()
    if values(text, "Notify") == ["healthy"]:
        assert len(values(text, "HealthCmd")) == 1, f"{path}: Notify=healthy needs HealthCmd="


@pytest.mark.parametrize("path", GAME_UNITS)
def test_the_game_units_check_health_like_the_image(path):
    text = (CONTAINERS / path).read_text()
    image = dockerfile_healthcheck()
    assert values(text, "HealthInterval") == [image["interval"]]
    assert values(text, "HealthTimeout") == [image["timeout"]]
    assert values(text, "HealthStartPeriod") == [image["start-period"]]
    assert values(text, "HealthRetries") == [image["retries"]]
    # HealthCmd is a shell-style string; the image's exec form is the same command split into argv.
    program, flag, code = image["argv"]
    assert values(text, "HealthCmd") == [f'{program} {flag} "{code}"']


def test_the_image_healthcheck_hits_the_port_the_app_listens_on():
    image = dockerfile_healthcheck()
    cmd = (ROOT / "Dockerfile").read_text()
    port = re.search(r'"--port", "(\d+)"', cmd).group(1)
    assert f"http://127.0.0.1:{port}/healthz" in image["argv"][2]
