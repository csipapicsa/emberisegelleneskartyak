"""Production's container, timers and Promote workflow agree with each other and with nginx."""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
DEPLOY = ROOT / "deploy"


def unit(path: str) -> str:
    return (DEPLOY / path).read_text()


def values(text: str, key: str) -> list[str]:
    return re.findall(rf"^{key}=(.*)$", text, flags=re.M)


def test_production_container_takes_over_the_host_services_address():
    prod = unit("containers/eek-prod.container")
    nginx = unit("nginx/emberisegellenes.conf")
    assert values(prod, "PublishPort") == ["127.0.0.1:8010:8010"]
    assert "proxy_pass http://127.0.0.1:8010;" in nginx, "nginx needs no change"
    assert values(prod, "Image") == ["ghcr.io/csipapicsa/emberisegelleneskartyak:prod"]
    assert values(prod, "AutoUpdate") == ["registry"]


def test_production_and_staging_are_isolated_but_both_reach_the_model():
    prod, staging, model = (unit(f"containers/{n}.container") for n in ("eek-prod", "eek-staging", "eek-model"))
    assert values(prod, "Network") == ["eek-prod.network"]
    assert values(staging, "Network") == ["eek-staging.network"]
    assert set(values(model, "Network")) == {"eek-prod.network", "eek-staging.network"}
    assert "EEK_MODEL_NAME=champion" in values(prod, "Environment")
    assert "EEK_MODEL_URL=http://eek-model:8020" in values(prod, "Environment")


def test_the_data_directory_is_the_same_everywhere():
    prod = unit("containers/eek-prod.container")
    assert values(prod, "Volume") == ["/srv/eek/prod:/data:Z"]
    assert "/srv/eek/prod:/data:ro" in values(unit("containers/eek-backup-prod.container"), "Volume")
    assert "/srv/eek/prod/generated/print" in unit("systemd/eek-prod-print-cleanup.service")
    assert "EEK_DATA_DIR=/srv/eek/prod" in unit("systemd/eek-ml-train.service.d/prod-container.conf")
    assert "Unit=eek-prod-print-cleanup.service" in unit("systemd/eek-prod-print-cleanup.timer")
    assert "User=eek" in unit("systemd/eek-prod-print-cleanup.service")


@pytest.mark.parametrize("name, live", [("eek-backup-prod", "eek-prod"), ("eek-backup-mlflow", "eek-mlflow")])
def test_backup_containers_cannot_disturb_the_running_service(name, live):
    backup, running = unit(f"containers/{name}.container"), unit(f"containers/{live}.container")
    data = values(running, "Volume")[0].split(":")[0]
    assert values(backup, "Volume") == [f"{data}:/data:ro", f"/srv/eek/backups/{data.rsplit('/', 1)[1]}:/backups"], (
        "read-only data, and never :Z/:z: relabelling locks the running container out of its databases")
    assert values(backup, "SecurityLabelDisable") == ["true"], "without :Z, SELinux would deny the read"
    assert values(backup, "Network") == ["none"]
    assert values(backup, "Image") == values(unit("containers/eek-prod.container"), "Image")
    assert values(backup, "UserNS") == values(unit("containers/eek-prod.container"), "UserNS")
    assert not values(backup, "AutoUpdate"), "eek-prod.container pulls :prod"
    assert values(backup, "Type") == ["oneshot"]
    assert values(backup, "WantedBy") == [], "started by the timer only"
    assert values(unit(f"systemd/user/{name}.timer"), "Unit") == [f"{name}.service"]


@pytest.mark.parametrize("name", ["eek-backup-prod", "eek-backup-mlflow"])
def test_backup_containers_run_a_command_the_image_has(name, tmp_path, capsys):
    from scripts import backup_databases

    program, script, *args = values(unit(f"containers/{name}.container"), "Exec")[0].split()
    assert (program, script) == ("python", "scripts/backup_databases.py")
    assert "COPY scripts/ scripts/" in (ROOT / "Dockerfile").read_text()
    (tmp_path / "data").mkdir()
    sqlite3.connect(tmp_path / "data" / "one.db").close()
    folders = {"/data": str(tmp_path / "data"), "/backups": str(tmp_path / "backups")}
    assert backup_databases.main([folders.get(a, a) for a in args]) == 0
    assert "Created 1 backup(s)" in capsys.readouterr().out


def test_promote_workflow_needs_an_approval_and_only_retags():
    wf = yaml.safe_load((ROOT / ".github/workflows/promote.yml").read_text())
    assert set(wf[True]) == {"workflow_dispatch"}, "manual only"   # yaml reads the key `on` as True
    assert wf["permissions"] == {"contents": "read"}
    job = wf["jobs"]["promote"]
    assert job["environment"] == "production"
    assert job["permissions"] == {"contents": "read", "packages": "write"}
    steps = "\n".join(s.get("run", "") for s in job["steps"])
    assert "imagetools create --tag \"$REPO_IMAGE:prod\"" in steps
    assert not re.search(r"docker (buildx )?build\s", steps), "never rebuild: production runs the tested image"
    assert "^[0-9a-f]{7}$" in steps, "the commit input is validated"
    assert "${{ inputs.commit }}" not in steps, "inputs reach scripts through env, not template expansion"
