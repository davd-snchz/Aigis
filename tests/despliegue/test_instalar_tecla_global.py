"""El instalador de la tecla global (`despliegue/instalar-tecla-global.sh`) como proceso.

Corre con un HOME de mentira y con `systemctl` y `uv` falsos en el PATH, que solo
apuntan con qué argumentos se les llamó: nunca toca el systemd ni el ~/.local del usuario.
"""

import os
import stat
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "despliegue" / "instalar-tecla-global.sh"


class Host:
    def __init__(self, raiz: Path):
        self.home = raiz / "home"
        self.bin = raiz / "bin"
        self.registro = raiz / "llamadas.log"
        self.home.mkdir()
        self.bin.mkdir()
        self.registro.touch()
        for orden in ("systemctl", "uv"):
            falso = self.bin / orden
            falso.write_text(f'#!/bin/sh\necho "{orden} $*" >> "{self.registro}"\n')
            falso.chmod(falso.stat().st_mode | stat.S_IEXEC)

    @property
    def aplicaciones(self) -> Path:
        return self.home / ".local/share/applications"

    @property
    def unidades(self) -> Path:
        return self.home / ".config/systemd/user"

    def instalar(self) -> subprocess.CompletedProcess:
        entorno = {k: v for k, v in os.environ.items() if not k.startswith("XDG_")}
        entorno.update(HOME=str(self.home), PATH=f"{self.bin}:{os.environ['PATH']}")
        return subprocess.run(
            ["bash", str(SCRIPT)], capture_output=True, text=True, env=entorno, timeout=30
        )

    def llamadas(self) -> list[str]:
        return self.registro.read_text().splitlines()


@pytest.fixture
def host(tmp_path: Path) -> Host:
    return Host(tmp_path)


def test_instala_el_desktop_y_la_unidad_de_eclipse_con_las_rutas_del_repo(host: Host):
    salida = host.instalar()

    assert salida.returncode == 0, salida.stderr
    desktop = (host.aplicaciones / "eclipse.desktop").read_text()
    unidad = (host.unidades / "eclipse-tecla-global.service").read_text()
    assert f"Exec={REPO}/.venv/bin/eclipse tecla-global" in desktop
    assert f"ExecStart={REPO}/.venv/bin/eclipse --config {REPO}/config.toml tecla-global" in unidad
    assert "systemctl --user enable eclipse-tecla-global.service" in host.llamadas()
    assert "systemctl --user restart eclipse-tecla-global.service" in host.llamadas()


def test_retira_la_unidad_y_el_desktop_de_aigis_si_quedan(host: Host):
    host.unidades.mkdir(parents=True)
    host.aplicaciones.mkdir(parents=True)
    (host.unidades / "aigis-tecla-global.service").write_text("[Service]\n")
    (host.aplicaciones / "aigis.desktop").write_text("[Desktop Entry]\n")

    salida = host.instalar()

    assert salida.returncode == 0, salida.stderr
    assert not (host.unidades / "aigis-tecla-global.service").exists()
    assert not (host.aplicaciones / "aigis.desktop").exists()
    llamadas = host.llamadas()
    retirar = llamadas.index("systemctl --user disable --now aigis-tecla-global.service")
    assert retirar < llamadas.index("systemctl --user daemon-reload")


def test_sin_restos_de_aigis_no_los_toca_y_se_puede_repetir(host: Host):
    assert host.instalar().returncode == 0
    salida = host.instalar()

    assert salida.returncode == 0, salida.stderr
    assert not any("aigis" in llamada for llamada in host.llamadas())
    assert sorted(p.name for p in host.unidades.iterdir()) == ["eclipse-tecla-global.service"]
