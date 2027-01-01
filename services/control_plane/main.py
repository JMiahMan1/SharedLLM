import logging
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, suppress

import requests
import urllib3
from docker.errors import APIError, NotFound
from fastapi import Depends, FastAPI, Header, HTTPException

import docker
from services.common.logging_utils import redact_secrets, secret_env_values
from services.common.secrets import secret_matches
from services.config import GEO_SVC_URL, IDENTITY_SVC_URL, INTERNAL_SECRET, WORKSPACE_RUNTIME_SVC_URL
from services.control_plane import backup_watch, disk_alerts, network_routes, osrm_map, registry
from services.control_plane import recreate as _recreate
from services.control_plane.admin_notice import notify_admins
from services.shared.info_endpoint import info_router

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("control_plane")

from services.common.central_log import install_central_logging  # noqa: E402

install_central_logging("control_plane")

TRACEBACK_RE = re.compile(r"^Traceback \(most recent call last\)|^\s+File ", re.MULTILINE)
#: This service's own secrets (read once at start), masked wherever they appear in a container's log.
KNOWN_SECRETS = secret_env_values()

CONTAINER_PREFIX = "wsbox-"
NETWORK_PREFIX = "wsnet-"
# How often (seconds) the reaper sweeps for orphaned sandbox containers.
SANDBOX_REAP_INTERVAL = int(__import__("os").getenv("SANDBOX_REAP_INTERVAL", "3600"))

# How often (seconds) to check FERNET_KEY rotation status (default: 6h = 21600s).
ROTATION_CHECK_INTERVAL = int(os.getenv("ROTATION_CHECK_INTERVAL", "21600"))


def _slugify_workspace_id(workspace_id: str) -> str:
    """Mirror workspace_sandbox._slug so container-name suffixes match ids."""
    s = re.sub(r"[^a-z0-9]+", "-", (workspace_id or "").strip().lower()).strip("-")
    return s or "workspace"


def _known_workspace_slugs() -> set[str] | None:
    """Slug set of every registered workspace id, or None if lookup failed.

    Returns None on any error so the reaper can skip the sweep entirely;
    failing closed (keep everything) instead of destroying live sandboxes.
    """
    try:
        resp = requests.get(
            f"{WORKSPACE_RUNTIME_SVC_URL}/workspaces/internal/ids",
            headers={"X-Internal-Secret": INTERNAL_SECRET},
            timeout=10.0,
        )
        if resp.status_code != 200:
            log.warning(
                f"[reap] workspace id list returned {resp.status_code}; skipping sweep"
            )
            return None
        ids = resp.json().get("ids") or []
        return {_slugify_workspace_id(str(i)) for i in ids}
    except Exception as e:
        log.warning(f"[reap] workspace id list failed: {e}")
        return None  # assume alive on error to avoid destroying a live workspace


def _reap_orphan_sandboxes() -> int:
    """Remove wsbox-* containers (and wsnet-* networks) with no DB workspace.

    Catches sandboxes leaked by deletes that happened before teardown was wired
    into delete_workspace, plus any container the runtime failed to clean up.
    """
    if client is None:
        return 0
    removed = 0
    try:
        containers = client.containers.list(all=True, filters={"name": CONTAINER_PREFIX})
    except Exception as e:
        log.warning(f"[reap] list failed: {e}")
        return 0
    known_slugs = _known_workspace_slugs()
    if known_slugs is None:
        return 0
    for c in containers:
        name = c.name
        if not name.startswith(CONTAINER_PREFIX):
            continue
        ws_slug = name[len(CONTAINER_PREFIX):]
        if ws_slug in known_slugs:
            continue
        log.info(f"[reap] removing orphaned sandbox container {name}")
        try:
            with __import__("contextlib").suppress(Exception):
                if c.status == "running":
                    c.stop(timeout=5)
            c.remove(force=True)
        except Exception as e:
            log.warning(f"[reap] failed to remove {name}: {e}")
            continue
        try:
            net = client.networks.get(f"{NETWORK_PREFIX}{ws_slug}")
            net.remove()
        except NotFound:
            pass
        except Exception as e:
            log.warning(f"[reap] failed to remove network for {ws_slug}: {e}")
        removed += 1
    if removed:
        log.info(f"[reap] removed {removed} orphaned sandbox container(s)")
    return removed


OSRM_MAP_CHECK_INTERVAL = int(os.getenv("OSRM_MAP_CHECK_INTERVAL", "3600"))


def osrm_map_tick() -> None:
    """Extend the road map to regions trips needed, and deploy a rebuilt map
    (services/control_plane/osrm_map.py)."""
    token = _github_token()
    if not token:
        log.info("[osrm-map] no GitHub token; not managing the map")
        return
    try:
        resp = requests.get(f"{GEO_SVC_URL}/map/regions", headers={"X-Internal-Secret": INTERNAL_SECRET}, timeout=15)
        resp.raise_for_status()
        osrm_map.extend(resp.json().get("needed") or [], token)
    except Exception as e:
        log.warning(f"[osrm-map] could not extend the map: {e}")
    try:
        built_at = osrm_map.latest_build_finished_at(token)
        # One build makes both networks: roads (trips) and paths (workouts)
        for service in ("osrm", "osrm-foot"):
            container = _resolve_container(service) if client else None
            created = container.attrs.get("Created") if container else None
            if container and osrm_map.needs_deploy(created, built_at):
                log.info(f"[osrm-map] a newer map was built; deploying {service}")
                pull_and_restart(service)
    except Exception as e:
        log.warning(f"[osrm-map] could not deploy the map: {e}")


def _osrm_map_loop() -> None:
    while True:
        time.sleep(OSRM_MAP_CHECK_INTERVAL)
        try:
            osrm_map_tick()
        except Exception as e:  # never let the thread die
            log.error(f"[osrm-map] unexpected error: {e}")


def _disk_alert_loop() -> None:
    """Hourly free-space check on the data disks (disk_alerts.py)."""
    import asyncio

    from services import config as runtime_config

    low: set[str] = set()
    while True:
        try:
            # The threshold is an Identity setting (alert_disk_free_percent).
            asyncio.run(runtime_config.resolve_runtime_config())
            disk_alerts.tick(low, runtime_config.ALERT_DISK_FREE_PERCENT)
        except Exception as e:  # never let the thread die
            log.error(f"[disk] unexpected error: {e}")
        time.sleep(disk_alerts.CHECK_SECONDS)


def _reaper_loop() -> None:
    while True:
        time.sleep(SANDBOX_REAP_INTERVAL)
        try:
            _reap_orphan_sandboxes()
        except Exception as e:  # never let the reaper thread die
            log.error(f"[reap] unexpected error: {e}")


def _settings_file() -> str:
    """The .env the rotation scripts read (their ENV_FILE, else the checkout's)."""
    return os.getenv("ENV_FILE", "").strip() or os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "..", "..", ".env")


def _rotation_settings_present() -> bool:
    return os.path.exists(_settings_file())


def _rotation_check_loop() -> None:
    """Periodically check FERNET_KEY rotation status using rotate_fernet_key.sh status."""

    script_path = os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "rotate_fernet_key.sh")
    script_path = os.path.abspath(script_path)

    if not os.path.exists(script_path):
        log.warning(f"[rotation-check] rotation script not found at {script_path}; rotation check loop will not run")
        return

    # Without the settings file the status script can only fail; say so once
    # at INFO and stop instead of an error every interval.
    if not _rotation_settings_present():
        log.info("[rotation-check] no settings file in this container; rotation check stopped")
        return

    # Run once at startup after a short delay
    time.sleep(60)
    _check_rotation_status(script_path)

    while True:
        time.sleep(ROTATION_CHECK_INTERVAL)
        try:
            _check_rotation_status(script_path)
        except Exception as e:  # never let the rotation check thread die
            log.error(f"[rotation-check] unexpected error: {e}")


def _check_rotation_status(script_path: str) -> None:
    """Run rotate_fernet_key.sh status and log if a rotation is in progress."""
    import subprocess

    try:
        result = subprocess.run(
            [script_path, "status"],
            capture_output=True,
            text=True,
            timeout=60,
            env={**os.environ, "COMPOSE": os.getenv("COMPOSE", "docker compose")},
        )
        output = (result.stdout + result.stderr).strip()
        if result.returncode == 0:
            if "rotating" in output.lower() or "rotation is in progress" in output.lower():
                log.warning(f"[rotation-check] FERNET_KEY rotation in progress:\n{output}")
            else:
                log.info("[rotation-check] FERNET_KEY rotation status OK")
        else:
            log.warning(f"[rotation-check] status check failed (exit {result.returncode}): {output}")
    except subprocess.TimeoutExpired:
        log.error("[rotation-check] status check timed out")
    except Exception as e:
        log.error(f"[rotation-check] failed to run status check: {e}")


def _internal_secret_rotation_check_loop() -> None:
    """Periodically check INTERNAL_SECRET rotation status using rotate_internal_secret.sh status."""

    script_path = os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "rotate_internal_secret.sh")
    script_path = os.path.abspath(script_path)

    if not os.path.exists(script_path):
        log.warning(f"[internal-secret-rotation-check] rotation script not found at {script_path}; rotation check loop will not run")
        return

    # Without the settings file the status script can only fail; say so once
    # at INFO and stop instead of an error every interval.
    if not _rotation_settings_present():
        log.info("[internal-secret-rotation-check] no settings file in this container; rotation check stopped")
        return

    # Run once at startup after a short delay
    time.sleep(90)
    _check_internal_secret_rotation_status(script_path)

    while True:
        time.sleep(ROTATION_CHECK_INTERVAL)
        try:
            _check_internal_secret_rotation_status(script_path)
        except Exception as e:  # never let the rotation check thread die
            log.error(f"[internal-secret-rotation-check] unexpected error: {e}")


def _check_internal_secret_rotation_status(script_path: str) -> None:
    """Run rotate_internal_secret.sh status and log if a rotation is in progress."""
    import subprocess

    try:
        result = subprocess.run(
            [script_path, "status"],
            capture_output=True,
            text=True,
            timeout=60,
            env={**os.environ, "COMPOSE": os.getenv("COMPOSE", "docker compose")},
        )
        output = (result.stdout + result.stderr).strip()
        if result.returncode == 0:
            if "rotating" in output.lower() or "rotation is in progress" in output.lower():
                log.warning(f"[internal-secret-rotation-check] INTERNAL_SECRET rotation in progress:\n{output}")
            else:
                log.info("[internal-secret-rotation-check] INTERNAL_SECRET rotation status OK")
        else:
            log.warning(f"[internal-secret-rotation-check] status check failed (exit {result.returncode}): {output}")
    except subprocess.TimeoutExpired:
        log.error("[internal-secret-rotation-check] status check timed out")
    except Exception as e:
        log.error(f"[internal-secret-rotation-check] failed to run status check: {e}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    t = threading.Thread(target=_reaper_loop, name="sandbox-reaper", daemon=True)
    t.start()
    threading.Thread(target=_osrm_map_loop, name="osrm-map", daemon=True).start()
    threading.Thread(target=_disk_alert_loop, name="disk-alerts", daemon=True).start()
    threading.Thread(target=backup_watch.watch_loop, name="backup-watch", daemon=True).start()
    threading.Thread(target=_rotation_check_loop, name="rotation-check", daemon=True).start()
    threading.Thread(target=_internal_secret_rotation_check_loop, name="internal-secret-rotation-check", daemon=True).start()
    network_routes.start()
    log.info(f"Sandbox reaper started (interval={SANDBOX_REAP_INTERVAL}s)")
    log.info(f"Backup watch started (interval={backup_watch.CHECK_SECONDS}s, first check in {backup_watch.FIRST_CHECK_SECONDS}s)")
    log.info(f"Rotation check loop started (interval={ROTATION_CHECK_INTERVAL}s)")
    log.info(f"Internal secret rotation check loop started (interval={ROTATION_CHECK_INTERVAL}s)")
    yield


from services.common.logging_utils import redact_access_log  # noqa: E402

redact_access_log()
app = FastAPI(title="Control Plane Service", lifespan=lifespan)
app.include_router(info_router)
app.include_router(network_routes.router)

# Initialize Docker client
try:
    client = docker.from_env()
    log.info("Docker client initialized successfully.")
except Exception as e:
    import traceback
    log.error(f"Failed to initialize docker client: {e}")
    log.error(traceback.format_exc())
    client = None


# Background Pull Tracking
# Tracks non-blocking image pulls so the UI can poll progress without
# holding an HTTP connection open. Keyed by compose service name.
_pull_status: dict[str, dict] = {}
_pull_lock = threading.Lock()


#: Attempts at a pull whose connection to Docker drops before it answers.
PULL_ATTEMPTS = 3
#: How a dead connection shows: requests' wrapper, or (mid-stream) urllib3's or
#: http.client's own RemoteDisconnected, which is a built-in ConnectionError.
_DROPPED_CONNECTION = (requests.exceptions.ConnectionError, urllib3.exceptions.ProtocolError, ConnectionError)


def _pull_auth_config(image_tag: str) -> dict | None:
    """Return Docker auth_config for private GHCR pulls when a GitHub token is configured."""
    reg, _, _ = registry.parse_ref(image_tag)
    if reg != "ghcr.io":
        return None
    token = _github_token()
    if not token:
        return None
    return {"username": "token", "password": token}


def _pull_streaming(image_tag: str, on_line=None) -> None:
    """Pull an image, starting again on a fresh connection if the old one was dead.

    The Docker client keeps its connection to the socket between requests, and
    dockerd closes one that sat idle. The next pull then fails at once with
    "Remote end closed connection without response" although Docker and the
    registry are fine, which is how an Update button in Admin failed on
    2026-11-16 while the same pull from the host worked. A dropped connection is
    retried on a new one; anything Docker or the registry actually answered (a
    missing image, a refused login) is raised as it is.

    For GHCR images, attaches the GitHub token when configured and falls back to
    an anonymous pull if a stale/expired token is rejected for a public repo.
    """
    auth_config = _pull_auth_config(image_tag)
    for attempt in range(1, PULL_ATTEMPTS + 1):
        try:
            kwargs: dict = {"stream": True, "decode": True}
            if auth_config is not None:
                kwargs["auth_config"] = auth_config
            try:
                stream_iter = client.api.pull(image_tag, **kwargs)
            except TypeError:
                if "auth_config" not in kwargs:
                    raise
                kwargs.pop("auth_config", None)
                auth_config = None
                stream_iter = client.api.pull(image_tag, **kwargs)
            for line in stream_iter:
                if isinstance(line, dict) and line.get("error"):
                    err_msg = str(line.get("error"))
                    if auth_config is not None and any(
                        tok in err_msg.lower() for tok in ("unauthorized", "denied", "authentication")
                    ):
                        log.warning(f"[pull] GHCR token rejected for {image_tag}; retrying anonymously")
                        auth_config = None
                        break
                    raise RuntimeError(err_msg)
                if on_line:
                    on_line(line)
            else:
                return
            for line in client.api.pull(image_tag, stream=True, decode=True):
                if isinstance(line, dict) and line.get("error"):
                    raise RuntimeError(str(line.get("error")))
                if on_line:
                    on_line(line)
            return
        except APIError as e:
            if auth_config is not None and any(
                tok in str(e).lower() for tok in ("unauthorized", "denied", "authentication", "401")
            ):
                log.warning(f"[pull] GHCR auth error for {image_tag} ({e}); retrying anonymously")
                auth_config = None
                continue
            raise
        except _DROPPED_CONNECTION as e:
            if attempt == PULL_ATTEMPTS:
                raise
            log.warning(f"[pull] connection to Docker dropped pulling {image_tag} ({e}); retrying on a new one")
            # Closing the session drops its pooled connections; the next request opens a fresh one.
            with suppress(Exception):
                client.api.close()
            time.sleep(attempt)


def _pull_image_background(service_name: str, image_tag: str, current_image_id: str):
    """Pull an image in a background thread, recording status for polling."""
    with _pull_lock:
        _pull_status[service_name] = {
            "status": "pulling",
            "progress": "Starting pull...",
            "image": image_tag,
            "current_image_id": current_image_id,
            "started_at": time.time(),
            "completed_at": None,
            "new_image_id": None,
            "error": None,
        }

    try:
        log.info(f"[pull] Background pull started for {service_name}: {image_tag}")
        # Stream pull output to capture layer progress
        def _record(line: dict) -> None:
            status = line.get("status", "")
            progress = line.get("progress", "")
            if progress:
                display = f"{status}: {progress}"
            elif status:
                display = status
            else:
                display = str(line)
            with _pull_lock:
                _pull_status[service_name]["progress"] = display
                _pull_status[service_name]["last_update"] = time.time()

        _pull_streaming(image_tag, _record)
        new_image_id = client.images.get(image_tag).id
        updated = new_image_id != current_image_id
        with _pull_lock:
            _pull_status[service_name]["status"] = "completed"
            _pull_status[service_name]["progress"] = "Pull completed"
            _pull_status[service_name]["completed_at"] = time.time()
            _pull_status[service_name]["new_image_id"] = new_image_id
            _pull_status[service_name]["updated"] = updated
        log.info(f"[pull] Background pull completed for {service_name}: updated={updated}")
    except Exception as e:
        log.error(f"[pull] Background pull failed for {service_name}: {e}")
        with _pull_lock:
            _pull_status[service_name]["status"] = "failed"
            _pull_status[service_name]["progress"] = str(e)
            _pull_status[service_name]["completed_at"] = time.time()
            _pull_status[service_name]["error"] = str(e)


def _fix_volume_permissions(container) -> list[str]:
    """Fix volume permissions to avoid permission denied errors on recreate.

    Mirrors the deploy.sh volume permission guard: ensures named volumes
    are owned by the current process UID/GID so the recreated container
    (running as PUID:PGID) can read/write its data.
    """
    import os

    puid = os.getuid()
    pgid = os.getgid()
    fixed = []
    try:
        mounts = container.attrs.get("Mounts", [])
        for mount in mounts:
            if mount.get("Type") == "volume":
                vol_name = mount.get("Name", "")
                if not vol_name:
                    continue
                try:
                    log.info(f"[permissions] Fixing volume {vol_name} -> {puid}:{pgid}")
                    client.containers.run(
                        "busybox",
                        command=f"sh -c 'chown -R {puid}:{pgid} /data && chmod -R 775 /data'",
                        volumes={vol_name: {"bind": "/data", "mode": "rw"}},
                        remove=True,
                    )
                    fixed.append(vol_name)
                except Exception as ve:
                    log.warning(f"[permissions] Failed to fix volume {vol_name}: {ve}")
    except Exception as e:
        log.warning(f"[permissions] Error checking volumes for {container.name}: {e}")
    return fixed


# Auth Dependency

def verify_internal_secret(x_internal_secret: str = Header(..., alias="X-Internal-Secret")):
    if not secret_matches(x_internal_secret, INTERNAL_SECRET):
        raise HTTPException(status_code=401, detail="Invalid internal secret")
    return True


# Health


START_TIME = time.time()

@app.get("/health")
def health():
    return {
        "status": "ok",
        "service": "control_plane",
        "git_sha": os.getenv("GIT_SHA", "unknown"),
        "start_time": START_TIME
    }

@app.get("/control_plane/health")
def health_prefixed():
    return health()


# Container Management

def _format_uptime(uptime_seconds: float) -> str:
    """Format uptime seconds into a human-readable duration."""
    delta = int(uptime_seconds)
    days, remainder = divmod(delta, 86400)
    hours, remainder = divmod(remainder, 3600)
    minutes = remainder // 60
    parts = []
    if days:
        parts.append(f"{days}d")
    if hours:
        parts.append(f"{hours}h")
    if minutes:
        parts.append(f"{minutes}m")
    if not parts:
        return "<1m"
    return " ".join(parts)


def _get_image_pull_time(container) -> str | None:
    """Extract the image pull time from container inspect data."""
    try:
        inspect = container.attrs
        created = inspect.get("Created") or inspect.get("CreatedTime")
        if created:
            return created
    except Exception:
        pass
    return None


def _get_container_info(container):
    """Extract the details of a container."""
    inspect = container.attrs
    state = inspect.get("State", {})
    health = state.get("Health") or {}
    started_at = state.get("StartedAt")
    finished_at = state.get("FinishedAt")
    exit_code = state.get("ExitCode", -1)

    # Calculate uptime seconds
    uptime_seconds = None
    if started_at:
        try:
            from datetime import datetime
            started_at_clean = started_at[:-1] + "+00:00" if started_at.endswith("Z") else started_at
            start_dt = datetime.fromisoformat(started_at_clean)
            uptime_seconds = time.time() - start_dt.timestamp()
            if uptime_seconds < 0:
                uptime_seconds = None
        except Exception:
            pass

    # Health status
    health_status = None
    if health:
        health_status = health.get("Status")

    # Get image tags
    image_tags = []
    if container.image and container.image.tags:
        image_tags = list(container.image.tags)

    display_image = registry.container_image_ref(container) or (image_tags[0] if image_tags else "unknown")

    return {
        "name": container.name,
        "status": container.status,
        "image": display_image,
        "image_id": container.image.id if container.image else None,
        "started_at": started_at,
        "finished_at": finished_at,
        "exit_code": exit_code,
        "uptime_seconds": round(uptime_seconds) if uptime_seconds is not None else None,
        "uptime": _format_uptime(uptime_seconds) if uptime_seconds is not None else None,
        "health": health_status,
        "health_status": health_status,
        "pid": state.get("Pid"),
        "restart_count": state.get("RestartCount", 0),
        "image_pull_time": _get_image_pull_time(container),
        "memory_usage": state.get("MemoryStats", {}).get("usage") if state.get("MemoryStats") else None,
    }


@app.get("/api/containers", dependencies=[Depends(verify_internal_secret)])
def list_containers():
    if not client:
        raise HTTPException(status_code=500, detail="Docker client not initialized")
    try:
        containers = client.containers.list(all=True)
        # Only expose sharedllm_ prefixed containers for security
        results = []
        for c in containers:
            if c.name and c.name.startswith("sharedllm_"):
                results.append(_get_container_info(c))
        return results
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@app.get("/api/health", dependencies=[Depends(verify_internal_secret)])
def system_health():
    """Aggregated health status of all sharedllm services."""
    if not client:
        raise HTTPException(status_code=500, detail="Docker client not initialized")
    try:
        containers = client.containers.list(all=True)
        services = []
        running = 0
        stopped = 0
        unhealthy = 0
        for c in containers:
            if c.name and c.name.startswith("sharedllm_"):
                info = _get_container_info(c)
                services.append(info)
                if c.status == "running":
                    running += 1
                else:
                    stopped += 1
                if info.get("health_status") == "unhealthy":
                    unhealthy += 1

        # Get control plane git info and uptime
        control_plane_info = {
            "status": "running",
            "git_sha": "unknown",
            "start_time": START_TIME,
            "uptime": _format_uptime(time.time() - START_TIME)
        }
        try:
            from services.shared.info_endpoint import _get_git_commit
            control_plane_info["git_sha"] = _get_git_commit()
        except Exception:
            pass

        return {
            "total_services": len(services),
            "running": running,
            "stopped": stopped,
            "unhealthy": unhealthy,
            "control_plane": control_plane_info,
            "services": services,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@app.get("/api/monitored", dependencies=[Depends(verify_internal_secret)])
def monitored_services():
    """The services the dashboard watches, from the containers' own labels (see monitored.py)."""
    if not client:
        raise HTTPException(status_code=500, detail="Docker client not initialized")
    from services.control_plane.monitored import monitored
    try:
        return {"services": monitored(client.containers.list(all=True))}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"listing containers failed: {e}") from e


@app.get("/api/status/{service_name}", dependencies=[Depends(verify_internal_secret)])
def get_service_status(service_name: str):
    if not client:
        raise HTTPException(status_code=500, detail="Docker client not initialized")
    try:
        container = client.containers.get(service_name)
        return _get_container_info(container)
    except NotFound:
        raise HTTPException(status_code=404, detail="Service not found") from None
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


def _resolve_container(service_name: str):
    """
    Finds a container matching service_name.
    Supports:
      1. Base service name (e.g. "gateway")
      2. Full container name (e.g. "sharedllm_gateway_1" or "sharedllm_gateway")
    """
    if not client:
        return None

    # Try exact match first
    try:
        return client.containers.get(service_name)
    except Exception:
        pass

    # Try finding by com.docker.compose.service label
    for c in client.containers.list(all=True):
        if c.labels.get("com.docker.compose.service") == service_name:
            return c

    # Try constructing name variations
    for name_var in [f"sharedllm_{service_name}_1", f"sharedllm_{service_name}", service_name]:
        try:
            return client.containers.get(name_var)
        except Exception:
            pass

    return None


def _verify_sharedllm_container(container) -> bool:
    """Ensure the target container belongs to the sharedllm project."""
    if not container:
        return False
    return (
        container.name.startswith("sharedllm_") or
        container.labels.get("com.docker.compose.project") == "sharedllm"
    )


def _snapshot_container_config(container) -> dict:
    """Capture Config/HostConfig/network membership while the container is still up
    (see services.control_plane.recreate.snapshot_container)."""
    return _recreate.snapshot_container(container)


def _is_self_container(container) -> bool:
    """True when this process runs inside the container being recreated."""
    hostname = os.environ.get("HOSTNAME", "")
    return bool(
        hostname
        and (
            hostname == container.name
            or hostname == container.id
            or hostname == container.id[:12]
            or hostname.startswith(container.id[:12])
        )
    )


def _recreate_self_detached(snap: dict, new_image_id: str) -> dict:
    """Recreate this container from outside it, so we can finish the HTTP response.

    Stopping ourselves in-process previously SIGKILL'd mid-recreate (exit 137)
    and left control_plane down with no new container. A child process in this
    container dies with it too (`docker stop` kills the whole container), so
    the swap runs in a short-lived helper container started from our own
    image, with the Docker socket, running the same
    services.control_plane.recreate code (checks and rollback included).
    """
    import json
    import subprocess
    import sys

    stamp = int(time.time())
    payload = json.dumps({"snap": snap, "new_image_id": new_image_id})
    code = (
        "import os,sys; from services.control_plane.recreate import run_detached_self_recreate; "
        "sys.exit(0 if run_detached_self_recreate(os.environ['RECREATE_PAYLOAD']) else 1)"
    )
    host_config = snap.get("host_config") or {}
    sock = next(
        (b.split(":")[0] for b in host_config.get("Binds") or [] if ":/var/run/docker.sock" in b),
        None,
    )
    helper = f"control_plane_updater_{stamp}"
    if client and sock:
        try:
            client.containers.run(
                snap.get("image_id") or snap["config"].get("Image") or new_image_id,
                command=["python", "-c", code],
                name=helper,
                detach=True,
                auto_remove=True,
                environment={**_env_dict(snap["config"].get("Env")), "RECREATE_PAYLOAD": payload},
                volumes={sock: {"bind": "/var/run/docker.sock", "mode": "rw"}},
                network_mode=host_config.get("NetworkMode") or None,
                user=snap["config"].get("User") or None,
                group_add=host_config.get("GroupAdd") or None,
            )
            log.warning(f"[recreate] Self-update of {snap['name']} -> {new_image_id[:19]} handed to {helper}")
            return {"recreated": True, "pending": True, "container_name": snap["name"], "helper": helper}
        except Exception as e:
            log.error(f"[recreate] Could not start updater container ({e}); falling back to a detached process")
    subprocess.Popen(
        [sys.executable, "-c", code],
        env={**os.environ, "RECREATE_PAYLOAD": payload},
        start_new_session=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL,
    )
    log.warning(f"[recreate] Scheduled detached self-recreate for {snap['name']} -> {new_image_id[:19]}")
    return {"recreated": True, "pending": True, "container_name": snap["name"]}


def _env_dict(env: list[str] | None) -> dict[str, str]:
    return dict(e.split("=", 1) for e in env or [] if "=" in e)


def _is_ingress_container(container) -> bool:
    """True when stopping this container would sever the live Admin HTTP response (gateway / caddy)."""
    name = (getattr(container, "name", None) or "").lstrip("/")
    labels = getattr(container, "labels", None) or {}
    svc = labels.get("com.docker.compose.service") or name.removeprefix("sharedllm_").removesuffix("_1")
    return svc in ("gateway", "caddy")


def _recreate_container(container, new_image_id: str, *, defer_ingress: bool = False):
    """Recreate a container on a new image, keeping its full config, networks and aliases.

    Config is snapshotted BEFORE anything changes. The replacement is created
    with its networks attached, checked against the old container and must be
    healthy before the old one is retired; otherwise the old one keeps serving
    and the admins are told (services.control_plane.recreate). Self-recreate
    (control_plane updating itself) is handed off to a detached child so the
    API process is not killed mid-flight (previously exit 137 with the stack left down).
    Ingress services (gateway/caddy) are optionally deferred by 0.5s so the Admin
    UI receives HTTP 200 instead of a mid-request 502.
    """
    if not client:
        raise ValueError("Docker client not initialized")

    snap = _snapshot_container_config(container)
    if _is_self_container(container):
        return _recreate_self_detached(snap, new_image_id)

    if defer_ingress and _is_ingress_container(container):
        def _run_deferred() -> None:
            time.sleep(0.5)
            try:
                _recreate_container(container, new_image_id, defer_ingress=False)
            except Exception as exc:
                log.error(f"[recreate] Deferred ingress recreate for {snap['name']} failed: {exc}")

        threading.Thread(target=_run_deferred, name=f"recreate-{snap['name']}", daemon=True).start()
        log.warning(f"[recreate] Scheduled deferred recreate for ingress container {snap['name']} -> {new_image_id[:19]}")
        return {"recreated": True, "pending": True, "container_name": snap["name"]}

    def _prepare():
        # Fix volume permissions before the new container starts (mirrors deploy.sh guard)
        fixed_vols = _fix_volume_permissions(container)
        if fixed_vols:
            log.warning(f"[recreate] Fixed permissions for volumes: {fixed_vols}")

    return _recreate.recreate_from_snapshot(
        client, container, snap, new_image_id, prepare=_prepare, notify=notify_admins,
    )


@app.post("/api/restart/{service_name}", dependencies=[Depends(verify_internal_secret)])
def restart_service(service_name: str, recreate: bool = False):
    if not client:
        raise HTTPException(status_code=500, detail="Docker client not initialized")

    container = _resolve_container(service_name)
    if not container:
        raise HTTPException(status_code=404, detail=f"Container for service '{service_name}' not found")

    if not _verify_sharedllm_container(container):
        raise HTTPException(status_code=400, detail=f"Container '{container.name}' is not part of the sharedllm stack")

    try:
        # Determine if recreation is needed
        image_tag = registry.container_image_ref(container, service_name)

        should_recreate = recreate
        local_latest_image_id = None
        if image_tag:
            try:
                local_latest_image = client.images.get(image_tag)
                local_latest_image_id = local_latest_image.id
                if local_latest_image_id != container.image.id:
                    should_recreate = True
                    log.info(
                        f"[restart] Container {container.name} is running image {container.image.id}, "
                        f"but latest local tag {image_tag} is {local_latest_image_id}. Recreating..."
                    )
            except Exception as ie:
                log.warning(f"[restart] Failed to compare image IDs for {container.name}: {ie}")

        if should_recreate and (local_latest_image_id or container.image):
            target_image_id = local_latest_image_id or container.image.id
            res = _recreate_container(container, target_image_id, defer_ingress=True)
            pending = bool(res.get("pending")) if isinstance(res, dict) else False
            return {
                "status": "SUCCESS",
                "recreated": True,
                "pending": pending,
                "message": (
                    f"Container {container.name} update scheduled (reconnecting shortly)"
                    if pending
                    else f"Container {container.name} recreated and updated to image {target_image_id[:12]} successfully"
                ),
            }
        else:
            if _is_ingress_container(container) or _is_self_container(container):
                def _restart_deferred() -> None:
                    time.sleep(0.5)
                    with suppress(Exception):
                        container.restart()

                threading.Thread(target=_restart_deferred, name=f"restart-{container.name}", daemon=True).start()
                return {
                    "status": "SUCCESS",
                    "pending": True,
                    "message": f"Container {container.name} restart scheduled (reconnecting shortly)",
                }
            container.restart()
            return {"status": "SUCCESS", "message": f"Container {container.name} restarted successfully"}
    except HTTPException:
        raise
    except _recreate.RecreateFailed as e:
        raise HTTPException(status_code=409, detail=f"Update rolled back, the old container is still running: {e}") from e
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@app.delete("/api/containers/{service_name}", dependencies=[Depends(verify_internal_secret)])
def delete_container(service_name: str):
    """Remove a stopped container. Only for stopped containers."""
    if not client:
        raise HTTPException(status_code=500, detail="Docker client not initialized")

    container = _resolve_container(service_name)
    if not container:
        raise HTTPException(status_code=404, detail=f"Container for service '{service_name}' not found")

    if not _verify_sharedllm_container(container):
        raise HTTPException(status_code=400, detail=f"Container '{container.name}' is not part of the sharedllm stack")

    try:
        if container.status == "running":
            raise HTTPException(
                status_code=409,
                detail=f"Cannot delete running container {container.name}. Stop it first."
            )
        container.remove()
        return {"status": "SUCCESS", "message": f"Container {container.name} removed successfully"}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


def _github_token() -> str:
    """The GitHub token: user ID 1's github_token from Identity, else the
    GHCR_TOKEN or GITHUB_TOKEN environment variable, else ""."""
    import json as _json
    import urllib.request

    token = ""
    try:
        req = urllib.request.Request(
            f"{IDENTITY_SVC_URL}/api/resolve",
            data=_json.dumps({"user_id": 1}).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-Internal-Secret": INTERNAL_SECRET},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            token = _json.loads(resp.read().decode("utf-8")).get("github_token") or ""
    except Exception as e:
        log.warning(f"[github] Failed to resolve GitHub token for user ID 1: {e}")
    return token or os.getenv("GHCR_TOKEN", "") or os.getenv("GITHUB_TOKEN", "")


#: A new image is not an "update available" until it has waited this long.
#: CI pushes the image and the host's auto-deploy pulls it a few minutes later;
#: reporting inside that window announces updates that are already landing.
UPDATE_SETTLE_SECONDS = float(os.getenv("UPDATE_SETTLE_SECONDS", "600"))
UPDATE_CHECK_TTL_SECONDS = float(os.getenv("UPDATE_CHECK_TTL_SECONDS", "90"))
UPDATE_CHECK_TIMEOUT = float(os.getenv("UPDATE_CHECK_TIMEOUT", "5"))
UPDATE_CHECK_WORKERS = int(os.getenv("UPDATE_CHECK_WORKERS", "8"))
_update_first_seen: dict[tuple[str, str], float] = {}
_update_first_seen_lock = threading.Lock()
_registry_down = {"since": None}
_updates_cache = {"at": 0.0, "result": None}
_updates_cache_lock = threading.Lock()


def settle_update(service: str, remote: str, now: float, first_seen: dict[tuple[str, str], float],
                  settle_s: float | None = None) -> tuple[bool, float]:
    """(is it reportable yet, seconds it has waited) for a newer remote image (pure)."""
    if settle_s is None:
        settle_s = UPDATE_SETTLE_SECONDS
    key = (service, remote)
    for k in [k for k in first_seen if k[0] == service and k != key]:
        first_seen.pop(k, None)  # a newer push restarts the wait
    since = first_seen.setdefault(key, now)
    waited = now - since
    return waited >= settle_s, waited


def _check_container_update(container, token: str | None, now: float, registry_down: threading.Event) -> dict:
    svc_name = container.labels.get("com.docker.compose.service") or container.name
    svc_name = svc_name.removeprefix("sharedllm_").removesuffix("_1")
    entry = {"service": svc_name, "container_name": container.name, "image": "unknown", "current_digest": None,
             "remote_digest": None, "has_update": False, "check_error": None,
             "status": container.status}
    try:
        ref = registry.container_image_ref(container, svc_name)
        if not ref:
            entry["check_error"] = "no_image_tag"
            return entry
        entry["image"] = ref
        local = registry.local_digests(container.image)
        entry["current_digest"] = next(iter(sorted(local)), None)
        if registry_down.is_set():
            entry["check_error"] = "registry_unreachable"
            return entry
        remote = registry.remote_digest(ref, token, timeout=UPDATE_CHECK_TIMEOUT)
        entry["remote_digest"] = remote
        if not local or not remote:
            entry["check_error"] = "digest_unavailable"
        elif remote not in local:
            with _update_first_seen_lock:
                ready, waited = settle_update(svc_name, remote, now, _update_first_seen)
            entry["has_update"] = ready
            entry["settling"] = not ready
            entry["waiting_s"] = round(waited)
        else:
            with _update_first_seen_lock:
                _update_first_seen.pop(next((k for k in _update_first_seen if k[0] == svc_name), ("", "")), None)
    except registry.RegistryUnreachable as e:
        if not registry_down.is_set():
            log.warning(f"[updates] registry unreachable: {e}")
            registry_down.set()
        entry["check_error"] = "registry_unreachable"
    except Exception as e:
        log.warning(f"[updates] Failed to check {container.name}: {e}")
        entry["check_error"] = str(e)
    return entry


def _compute_updates(now: float) -> dict:
    token = _github_token() or None
    try:
        containers = client.containers.list(all=True)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e

    targets = [c for c in containers if c.name and c.name.startswith("sharedllm_")]
    registry_down = threading.Event()
    updates: list[dict] = []
    workers = max(1, min(int(UPDATE_CHECK_WORKERS), 16))
    with ThreadPoolExecutor(max_workers=min(workers, max(1, len(targets)))) as pool:
        futures = [pool.submit(_check_container_update, c, token, now, registry_down) for c in targets]
        for fut in futures:
            try:
                updates.append(fut.result())
            except Exception as e:
                log.warning(f"[updates] worker failed: {e}")

    # Keep stable order for the dashboard.
    updates.sort(key=lambda u: (u.get("service") or "", u.get("container_name") or ""))

    remote_error = "registry_unreachable" if registry_down.is_set() else None
    if remote_error is None and _registry_down["since"] is not None:
        log.info("[updates] registry reachable again")
        _registry_down["since"] = None
    elif remote_error is not None and _registry_down["since"] is None:
        _registry_down["since"] = now
    return {
        "checked": len(updates),
        "updates_available": sum(1 for u in updates if u["has_update"]),
        "updates_settling": sum(1 for u in updates if u.get("settling")),
        "services": updates,
        "check_error": remote_error,
    }


@app.get("/api/admin/services/updates", dependencies=[Depends(verify_internal_secret)])
def check_all_updates():
    """Whether each sharedllm container's registry has a newer image.

    Compares the digests the running image was pulled as against the
    registry's current digest for the tag the container was created from.
    Never pulls. Public images need no token; for private ones the GitHub
    token (user 1's in Identity, else GHCR_TOKEN / GITHUB_TOKEN) is used.
    """
    if not client:
        raise HTTPException(status_code=500, detail="Docker client not initialized")

    now = time.time()
    with _updates_cache_lock:
        cached = _updates_cache["result"]
        if cached is not None and (now - _updates_cache["at"]) < UPDATE_CHECK_TTL_SECONDS:
            return cached
        result = _compute_updates(now)
        _updates_cache["result"] = result
        _updates_cache["at"] = time.time()
        return result


@app.post("/api/containers/{service_name}/pull", dependencies=[Depends(verify_internal_secret)])
def pull_image_update(service_name: str):
    """Start a non-blocking pull of the latest image for a service.

    Returns immediately with status ``pulling``. Poll
    ``GET /api/containers/{service_name}/pull/status`` for progress.
    """
    if not client:
        raise HTTPException(status_code=500, detail="Docker client not initialized")

    container = _resolve_container(service_name)
    if not container:
        raise HTTPException(status_code=404, detail=f"Container for service '{service_name}' not found")

    if not _verify_sharedllm_container(container):
        raise HTTPException(status_code=400, detail=f"Container '{container.name}' is not part of the sharedllm stack")

    try:
        current_image_id = container.image.id
        if not current_image_id:
            raise HTTPException(status_code=500, detail="Cannot determine current image ID")

        image_tag = registry.container_image_ref(container, service_name)
        if not image_tag:
            raise HTTPException(
                status_code=400,
                detail="Container has no image tag to pull. "
                       "Rebuild the image with a tag (e.g. ghcr.io/owner/repo:latest) "
                       "and recreate the container."
            )

        # If a pull is already running, return its current status
        with _pull_lock:
            existing = _pull_status.get(service_name)
            if existing and existing.get("status") == "pulling":
                return {
                    "service": service_name,
                    "image": image_tag,
                    "current_image_id": current_image_id,
                    "status": "pulling",
                    "message": "Pull already in progress",
                    "pull_status": existing,
                }

        # Start the pull in a daemon thread so the HTTP request returns immediately
        thread = threading.Thread(
            target=_pull_image_background,
            args=(service_name, image_tag, current_image_id),
            daemon=True,
        )
        thread.start()

        return {
            "service": service_name,
            "image": image_tag,
            "current_image_id": current_image_id,
            "status": "pulling",
            "message": "Pull started in background. Poll pull/status for progress.",
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@app.get("/api/containers/{service_name}/pull/status", dependencies=[Depends(verify_internal_secret)])
def get_pull_status(service_name: str):
    """Get the status of a background image pull for a service."""
    with _pull_lock:
        status = _pull_status.get(service_name)
    if not status:
        return {
            "service": service_name,
            "status": "idle",
            "message": "No pull in progress. Call POST /api/containers/{service_name}/pull to start one.",
        }
    return {"service": service_name, **status}


@app.post("/api/containers/{service_name}/pull-and-restart", dependencies=[Depends(verify_internal_secret)])
def pull_and_restart(service_name: str):
    """Pull the latest image and immediately restart the container with it.

    This is the 'phone update' flow: pull the new image (blocking for this
    combined operation), fix volume permissions, then recreate the container
    with the new image.
    """
    if not client:
        raise HTTPException(status_code=500, detail="Docker client not initialized")

    container = _resolve_container(service_name)
    if not container:
        raise HTTPException(status_code=404, detail=f"Container for service '{service_name}' not found")

    if not _verify_sharedllm_container(container):
        raise HTTPException(status_code=400, detail=f"Container '{container.name}' is not part of the sharedllm stack")

    try:
        current_image_id = container.image.id
        if not current_image_id:
            raise HTTPException(status_code=500, detail="Cannot determine current image ID")

        image_tag = registry.container_image_ref(container, service_name)
        if not image_tag:
            raise HTTPException(
                status_code=400,
                detail="Container has no image tag to pull. "
                       "Rebuild the image with a tag (e.g. ghcr.io/owner/repo:latest) "
                       "and recreate the container."
            )

        log.info(f"[pull-and-restart] Pulling latest image for {container.name}: {image_tag}")
        _pull_streaming(image_tag)

        new_image_id = client.images.get(image_tag).id
        if new_image_id == current_image_id:
            return {
                "service": service_name,
                "status": "SUCCESS",
                "message": "Image is up to date, no restart needed",
                "updated": False,
                "current_image_id": current_image_id,
                "new_image_id": new_image_id,
            }

        # Volume permissions are fixed inside _recreate_container, before the new one starts.
        result = _recreate_container(container, new_image_id, defer_ingress=True)
        pending = bool(result.get("pending")) if isinstance(result, dict) else False

        return {
            "service": service_name,
            "status": "SUCCESS",
            "message": (
                f"Container {container.name} update scheduled (reconnecting shortly)"
                if pending
                else f"Container {container.name} updated and restarted with new image"
            ),
            "updated": True,
            "current_image_id": current_image_id,
            "new_image_id": new_image_id,
            "strategy": result.get("strategy") if isinstance(result, dict) else None,
            "pending": pending,
        }
    except HTTPException:
        raise
    except _recreate.RecreateFailed as e:
        raise HTTPException(status_code=409, detail=f"Update rolled back, the old container is still running: {e}") from e
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@app.get("/api/containers/{service_name}/logs", dependencies=[Depends(verify_internal_secret)])
def get_container_logs(service_name: str, tail: int = 100):
    if not client:
        raise HTTPException(status_code=500, detail="Docker client not initialized")

    container = _resolve_container(service_name)
    if not container:
        raise HTTPException(status_code=404, detail=f"Container for service '{service_name}' not found")

    if not _verify_sharedllm_container(container):
        raise HTTPException(status_code=400, detail=f"Container '{container.name}' is not part of the sharedllm stack")

    try:
        # The Admin log viewer shows this to people: mask anything that looks like a credential
        # (a webhook token sat in plain text in a service's access log for days, 2026-11-13).
        logs = redact_secrets(container.logs(tail=tail, stdout=True, stderr=True).decode("utf-8"), KNOWN_SECRETS)
        tb_matches = TRACEBACK_RE.findall(logs)
        has_tracebacks = len(tb_matches) > 0
        log.info(f"[logs] {container.name} tail={tail} tracebacks_found={len(tb_matches)}")
        return {
            "name": service_name,
            "logs": logs,
            "has_tracebacks": has_tracebacks,
            "traceback_count": len(tb_matches),
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@app.post("/api/containers/{service_name}/exec", dependencies=[Depends(verify_internal_secret)])
def exec_in_container(service_name: str, body: dict):
    """
    Execute a shell command inside a running container.
    Body: { "command": "ping -c 1 sharedllm_control_plane" }
    """
    if not client:
        raise HTTPException(status_code=500, detail="Docker client not initialized")

    container = _resolve_container(service_name)
    if not container:
        raise HTTPException(status_code=404, detail=f"Container for service '{service_name}' not found")

    if not _verify_sharedllm_container(container):
        raise HTTPException(status_code=400, detail=f"Container '{container.name}' is not part of the sharedllm stack")

    command = body.get("command")
    if not command:
        raise HTTPException(status_code=400, detail="'command' is required in request body")

    try:
        if container.status != "running":
            raise HTTPException(
                status_code=409,
                detail=f"Container {container.name} is not running (status: {container.status})"
            )

        exit_code, output = container.exec_run(
            cmd=["sh", "-c", command],
            stdout=True,
            stderr=True,
            demux=False
        )
        if isinstance(output, bytes):
            output_str = output.decode("utf-8") if output else ""
        elif isinstance(output, tuple):
            output_str = (output[0] or b"").decode("utf-8") + (output[1] or b"").decode("utf-8")
        else:
            output_str = ""
        log.info(f"[exec] {container.name} `{command}` -> exit_code={exit_code}")
        return {
            "service": service_name,
            "command": command,
            "exit_code": exit_code,
            "output": output_str
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


# Integration: DNS Sync Webhook

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8008)
