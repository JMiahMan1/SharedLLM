"""Every Python service installs the central log handler at startup."""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

#: service name -> the file that starts it
SERVICES = {
    "gateway": "services/gateway/main.py",
    "identity": "services/identity/main.py",
    "execution": "services/execution/main.py",
    "automation": "services/automation/main.py",
    "telemetry": "services/telemetry/main.py",
    "health": "services/health/main.py",
    "geo": "services/geo/main.py",
    "bible": "services/bible/main.py",
    "storage": "services/storage/main.py",
    "control_plane": "services/control_plane/main.py",
    "workspace_runtime": "services/workspace_runtime/main.py",
    "garden": "services/garden/main.py",
    "dns": "services/dns/main.py",
    "homehub": "services/homehub/main.py",
    "rag": "services/rag/main.py",
}


@pytest.mark.parametrize("service,path", SERVICES.items())
def test_service_installs_the_shared_handler(service, path):
    text = (ROOT / path).read_text()
    assert f'install_central_logging("{service}")' in text
    assert "from services.common.central_log import install_central_logging" in text
