"""The global key installer (`deploy/install-global-key.sh`) as a process.

It runs with a fake HOME and with fake `systemctl` and `uv` on the PATH, which only
write down the arguments they were called with: it never touches the user's systemd
or ~/.local.
"""

import os
import stat
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "deploy" / "install-global-key.sh"
UNIT = "eclipse-global-key.service"


class Host:
    def __init__(self, root: Path):
        self.home = root / "home"
        self.bin = root / "bin"
        self.log = root / "calls.log"
        self.home.mkdir()
        self.bin.mkdir()
        self.log.touch()
        for command in ("systemctl", "uv"):
            fake = self.bin / command
            fake.write_text(f'#!/bin/sh\necho "{command} $*" >> "{self.log}"\n')
            fake.chmod(fake.stat().st_mode | stat.S_IEXEC)

    @property
    def applications(self) -> Path:
        return self.home / ".local/share/applications"

    @property
    def units(self) -> Path:
        return self.home / ".config/systemd/user"

    def install(self) -> subprocess.CompletedProcess:
        env = {k: v for k, v in os.environ.items() if not k.startswith("XDG_")}
        env.update(HOME=str(self.home), PATH=f"{self.bin}:{os.environ['PATH']}")
        return subprocess.run(["bash", str(SCRIPT)], capture_output=True, text=True, env=env, timeout=30)

    def calls(self) -> list[str]:
        return self.log.read_text().splitlines()


@pytest.fixture
def host(tmp_path: Path) -> Host:
    return Host(tmp_path)


def test_it_installs_eclipses_desktop_and_unit_with_the_repo_paths(host: Host):
    result = host.install()

    assert result.returncode == 0, result.stderr
    desktop = (host.applications / "eclipse.desktop").read_text()
    unit = (host.units / UNIT).read_text()
    assert f"Exec={REPO}/.venv/bin/eclipse global-key" in desktop
    assert f"ExecStart={REPO}/.venv/bin/eclipse --config {REPO}/config.toml global-key" in unit
    assert f"systemctl --user enable {UNIT}" in host.calls()
    assert f"systemctl --user restart {UNIT}" in host.calls()


@pytest.mark.parametrize("old", ["eclipse-tecla-global.service", "aigis-tecla-global.service"])
def test_it_stops_disables_and_removes_a_unit_left_from_an_earlier_name(host: Host, old: str):
    host.units.mkdir(parents=True)
    (host.units / old).write_text("[Service]\n")

    result = host.install()

    assert result.returncode == 0, result.stderr
    assert not (host.units / old).exists()
    calls = host.calls()
    removal = calls.index(f"systemctl --user disable --now {old}")
    assert removal < calls.index("systemctl --user daemon-reload")
    assert sorted(p.name for p in host.units.iterdir()) == [UNIT]


def test_it_removes_aigiss_desktop_if_it_is_left(host: Host):
    host.applications.mkdir(parents=True)
    (host.applications / "aigis.desktop").write_text("[Desktop Entry]\n")

    result = host.install()

    assert result.returncode == 0, result.stderr
    assert not (host.applications / "aigis.desktop").exists()
    assert sorted(p.name for p in host.applications.iterdir()) == ["eclipse.desktop"]


def test_coming_from_tecla_global_and_running_it_again_leaves_only_the_new_unit(host: Host):
    host.units.mkdir(parents=True)
    (host.units / "eclipse-tecla-global.service").write_text("[Service]\n")
    assert host.install().returncode == 0
    first = len(host.calls())

    result = host.install()

    assert result.returncode == 0, result.stderr
    second = host.calls()[first:]
    assert not any("tecla-global" in call for call in second)
    assert sorted(p.name for p in host.units.iterdir()) == [UNIT]


def test_without_leftovers_it_touches_no_old_unit_and_can_be_repeated(host: Host):
    assert host.install().returncode == 0
    result = host.install()

    assert result.returncode == 0, result.stderr
    assert not any("aigis" in call or "tecla-global" in call for call in host.calls())
    assert sorted(p.name for p in host.units.iterdir()) == [UNIT]
