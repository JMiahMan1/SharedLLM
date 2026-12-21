"""OpenWrt config snapshot, diff, and safety-guard helpers.

Supports:
- deterministic/safe validation of proposed OpenWrt UCI config changes
- dry-run diff previews
- local Git revision control for pulled /etc/config snapshots per router
- rollback bundle preparation across multiple routers

No household-specific IPs, MACs, hostnames, or credentials are embedded.
"""

from __future__ import annotations

import ipaddress
import os
import re
import subprocess
import tarfile
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

CONFIG_DIR_NAME = "etc/config"
DEFAULT_MANAGEMENT_INTERFACES = ("lan",)
DEFAULT_REQUIRED_CONFIG_FILES = ("network",)


class OpenWrtConfigError(ValueError):
    """Base error for OpenWrt config operations."""


class OpenWrtGuardError(OpenWrtConfigError):
    """Raised when a proposed config change is unsafe."""


@dataclass(frozen=True)
class GuardViolation:
    rule: str
    message: str
    path: str = ""

    def to_dict(self) -> dict:
        return {"rule": self.rule, "message": self.message, "path": self.path}


@dataclass
class GuardReport:
    ok: bool
    violations: list[GuardViolation] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"ok": self.ok, "violations": [v.to_dict() for v in self.violations]}

    def raise_if_unsafe(self) -> None:
        if not self.ok:
            details = "; ".join(v.message for v in self.violations) or "unsafe config change"
            raise OpenWrtGuardError(details)


def _normalize_router_name(name: str) -> str:
    normalized = re.sub(r"[^A-Za-z0-9._-]+", "-", name.strip()).strip("-")
    if not normalized:
        raise OpenWrtConfigError("router name must not be empty")
    if normalized in {".", ".."} or "/" in normalized or "\\" in normalized:
        raise OpenWrtConfigError(f"invalid router name: {name!r}")
    return normalized


def parse_uci_sections(text: str) -> list[dict]:
    """Parse a minimal subset of UCI config format into section dicts.

    This is intentionally small and defensive; it understands:
      config <type> '<name>'
          option <key> '<value>'
          list <key> '<value>'
    """
    sections: list[dict] = []
    current: dict | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = re.match(r"^config\s+([A-Za-z0-9_-]+)(?:\s+'([^']*)'|\s+\"([^\"]*)\"|\s+([A-Za-z0-9_-]+))?$", line)
        if m:
            name = m.group(2) or m.group(3) or m.group(4) or ""
            current = {"type": m.group(1), "name": name, "options": {}, "lists": {}}
            sections.append(current)
            continue
        if current is None:
            continue
        m = re.match(r"^option\s+([A-Za-z0-9_-]+)\s+'([^']*)'$", line)
        if not m:
            m = re.match(r'^option\s+([A-Za-z0-9_-]+)\s+"([^"]*)"$', line)
        if not m:
            m = re.match(r"^option\s+([A-Za-z0-9_-]+)\s+([^\s]+)$", line)
        if m:
            current["options"][m.group(1)] = m.group(2)
            continue
        m = re.match(r"^list\s+([A-Za-z0-9_-]+)\s+'([^']*)'$", line)
        if not m:
            m = re.match(r'^list\s+([A-Za-z0-9_-]+)\s+"([^"]*)"$', line)
        if not m:
            m = re.match(r"^list\s+([A-Za-z0-9_-]+)\s+([^\s]+)$", line)
        if m:
            current["lists"].setdefault(m.group(1), []).append(m.group(2))
    return sections


def _get_interface(sections: Sequence[dict], name: str) -> dict | None:
    for s in sections:
        if s.get("type") == "interface" and s.get("name") == name:
            return s
    return None


def _is_valid_port(value: str) -> bool:
    return value.isdigit() and 1 <= int(value) <= 65535


def _is_valid_ipv4(value: str) -> bool:
    try:
        ipaddress.IPv4Address(value)
        return True
    except Exception:
        return False


def _is_valid_cidr_or_mask(value: str) -> bool:
    # Accept dotted netmask or prefix length.
    if value.isdigit():
        n = int(value)
        return 0 <= n <= 32
    return _is_valid_ipv4(value)


def validate_network_config(
    content: str,
    *,
    required_interfaces: Sequence[str] = DEFAULT_MANAGEMENT_INTERFACES,
    path: str = "network",
) -> list[GuardViolation]:
    violations: list[GuardViolation] = []
    sections = parse_uci_sections(content)
    interfaces = [s for s in sections if s.get("type") == "interface"]
    if not interfaces:
        violations.append(GuardViolation("network.interfaces", "network config has no interface sections", path))
        return violations

    for iface_name in required_interfaces:
        iface = _get_interface(sections, iface_name)
        if iface is None:
            violations.append(GuardViolation("network.required_interface", f"required interface {iface_name!r} is missing", path))
            continue
        opts = iface.get("options", {})
        proto = opts.get("proto", "static")
        if proto in {"none", "off"}:
            violations.append(GuardViolation("network.proto", f"interface {iface_name!r} has unsafe proto {proto!r}", path))
        ipaddr = opts.get("ipaddr")
        if proto == "static":
            if not ipaddr:
                violations.append(GuardViolation("network.ipaddr", f"interface {iface_name!r} is static but missing ipaddr", path))
            elif not _is_valid_ipv4(ipaddr):
                violations.append(GuardViolation("network.ipaddr", f"interface {iface_name!r} has invalid ipaddr {ipaddr!r}", path))
            netmask = opts.get("netmask")
            if netmask and not _is_valid_cidr_or_mask(netmask):
                violations.append(GuardViolation("network.netmask", f"interface {iface_name!r} has invalid netmask {netmask!r}", path))
            if ipaddr and netmask and _is_valid_ipv4(ipaddr):
                # Ensure address/netmask form a valid IPv4 interface when both present.
                try:
                    if netmask.isdigit():
                        ipaddress.IPv4Interface(f"{ipaddr}/{netmask}")
                    else:
                        ipaddress.IPv4Interface(f"{ipaddr}/{netmask}")
                except Exception:
                    violations.append(GuardViolation("network.interface", f"interface {iface_name!r} has invalid ipaddr/netmask", path))
        gateway = opts.get("gateway")
        if gateway and not _is_valid_ipv4(gateway):
            violations.append(GuardViolation("network.gateway", f"interface {iface_name!r} has invalid gateway {gateway!r}", path))
        if gateway and ipaddr and netmask and _is_valid_ipv4(ipaddr) and _is_valid_ipv4(gateway):
            try:
                iface_net = ipaddress.IPv4Interface(f"{ipaddr}/{netmask}")
                gw = ipaddress.IPv4Address(gateway)
                if gw not in iface_net.network:
                    violations.append(
                        GuardViolation(
                            "network.gateway",
                            f"interface {iface_name!r} gateway is outside its subnet",
                            path,
                        )
                    )
            except Exception:
                pass

        device = opts.get("device")
        if device == "":
            violations.append(GuardViolation("network.device", f"interface {iface_name!r} has empty device", path))

    # Global sanity: do not allow duplicate LAN-like static IPs.
    seen_addrs: dict[str, str] = {}
    for iface in interfaces:
        name = iface.get("name", "")
        ipaddr = iface.get("options", {}).get("ipaddr")
        if ipaddr:
            if ipaddr in seen_addrs:
                violations.append(GuardViolation("network.duplicate_ip", f"duplicate ipaddr {ipaddr!r} on {seen_addrs[ipaddr]!r} and {name!r}", path))
            else:
                seen_addrs[ipaddr] = name
    return violations


def validate_dropbear_config(content: str, *, path: str = "dropbear") -> list[GuardViolation]:
    violations: list[GuardViolation] = []
    sections = parse_uci_sections(content)
    drops = [s for s in sections if s.get("type") == "dropbear"]
    if not drops:
        # Missing dropbear config is not necessarily unsafe (package may differ),
        # but if the file is being managed explicitly we warn by not rejecting.
        return violations
    for idx, drop in enumerate(drops):
        opts = drop.get("options", {})
        if opts.get("enable") == "0":
            violations.append(GuardViolation("ssh.disabled", f"dropbear instance {idx} would be disabled", path))
        port = opts.get("Port") or opts.get("port")
        if port is not None and not _is_valid_port(str(port)):
            violations.append(GuardViolation("ssh.port", f"dropbear instance {idx} has invalid Port {port!r}", path))
        iface = opts.get("Interface")
        if iface == "":
            violations.append(GuardViolation("ssh.interface", f"dropbear instance {idx} has empty Interface", path))
    return violations


def validate_firewall_config(content: str, *, path: str = "firewall") -> list[GuardViolation]:
    violations: list[GuardViolation] = []
    sections = parse_uci_sections(content)
    zones = [s for s in sections if s.get("type") == "zone"]
    if zones:
        lan = None
        for z in zones:
            if z.get("name") == "lan" or z.get("options", {}).get("name") == "lan":
                lan = z
                break
        if lan is None:
            violations.append(GuardViolation("firewall.lan_zone", "firewall config is missing lan zone", path))
        else:
            inp = lan.get("options", {}).get("input")
            if inp == "REJECT" or inp == "DROP":
                violations.append(GuardViolation("firewall.lan_input", "lan zone input policy would block management traffic", path))
    return violations


def validate_config_files(
    files: Mapping[str, str],
    *,
    required_interfaces: Sequence[str] = DEFAULT_MANAGEMENT_INTERFACES,
    required_files: Sequence[str] = DEFAULT_REQUIRED_CONFIG_FILES,
) -> GuardReport:
    """Validate a set of OpenWrt /etc/config files for lockout-prone mistakes."""
    violations: list[GuardViolation] = []
    # normalize names to basenames
    normalized: dict[str, str] = {}
    for name, content in files.items():
        base = Path(name).name
        normalized[base] = content

    for req in required_files:
        if req not in normalized:
            violations.append(GuardViolation("config.missing_file", f"required config file {req!r} is missing", req))

    if "network" in normalized:
        violations.extend(validate_network_config(normalized["network"], required_interfaces=required_interfaces, path="network"))
    if "dropbear" in normalized:
        violations.extend(validate_dropbear_config(normalized["dropbear"], path="dropbear"))
    if "firewall" in normalized:
        violations.extend(validate_firewall_config(normalized["firewall"], path="firewall"))

    # Refuse obviously destructive empty network file.
    if "network" in normalized and not normalized["network"].strip():
        violations.append(GuardViolation("network.empty", "network config is empty", "network"))

    return GuardReport(ok=not violations, violations=violations)


def unified_diff_text(old: str, new: str, *, fromfile: str, tofile: str) -> str:
    import difflib

    diff = difflib.unified_diff(
        old.splitlines(keepends=True),
        new.splitlines(keepends=True),
        fromfile=fromfile,
        tofile=tofile,
    )
    return "".join(diff)


def diff_config_files(
    current: Mapping[str, str],
    proposed: Mapping[str, str],
    *,
    router_name: str = "router",
) -> str:
    """Return a unified diff preview for proposed config changes (dry-run)."""
    names = sorted(set(Path(k).name for k in current) | set(Path(k).name for k in proposed))
    chunks: list[str] = []
    for name in names:
        old = current.get(name, "")
        new = proposed.get(name, "")
        if old == new:
            continue
        chunks.append(
            unified_diff_text(
                old,
                new,
                fromfile=f"{router_name}/current/{name}",
                tofile=f"{router_name}/proposed/{name}",
            )
        )
    return "".join(chunks)


def guard_proposed_changes(
    current: Mapping[str, str],
    proposed: Mapping[str, str],
    *,
    required_interfaces: Sequence[str] = DEFAULT_MANAGEMENT_INTERFACES,
) -> GuardReport:
    """Validate proposed config and reject destructive management/LAN lockouts."""
    # Validate the resulting proposed state.
    report = validate_config_files(proposed, required_interfaces=required_interfaces)
    violations = list(report.violations)

    cur = {Path(k).name: v for k, v in current.items()}
    new = {Path(k).name: v for k, v in proposed.items()}

    # Refuse removal of required management interfaces that existed before.
    if "network" in cur and "network" in new:
        cur_sections = parse_uci_sections(cur["network"])
        new_sections = parse_uci_sections(new["network"])
        for iface in required_interfaces:
            if _get_interface(cur_sections, iface) and not _get_interface(new_sections, iface):
                violations.append(GuardViolation("network.removed_interface", f"proposed change removes required interface {iface!r}", "network"))
        # Refuse changing management IP away from a valid static config to missing.
        for iface in required_interfaces:
            before = _get_interface(cur_sections, iface)
            after = _get_interface(new_sections, iface)
            if before and after:
                bopts = before.get("options", {})
                aopts = after.get("options", {})
                if bopts.get("proto", "static") == "static" and aopts.get("proto", "static") != "static":
                    violations.append(GuardViolation("network.proto_change", f"proposed change changes {iface!r} proto away from static", "network"))

    # Refuse deletion of required files.
    for req in DEFAULT_REQUIRED_CONFIG_FILES:
        if req in cur and req not in new:
            violations.append(GuardViolation("config.removed_file", f"proposed change removes required config file {req!r}", req))

    # Refuse SSH port change to unsafe value (already covered by validate) and
    # explicit disablement/removal when previously enabled.
    if "dropbear" in cur and "dropbear" not in new:
        # Removing dropbear config file entirely is suspicious; reject.
        violations.append(GuardViolation("ssh.removed_file", "proposed change removes dropbear config file", "dropbear"))

    return GuardReport(ok=not violations, violations=violations)


def _run_git(args: Sequence[str], *, cwd: Path, check: bool = True) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        text=True,
        capture_output=True,
        check=False,
    )
    if check and proc.returncode != 0:
        msg = (proc.stderr or proc.stdout or "").strip()
        raise OpenWrtConfigError(f"git {' '.join(args)} failed: {msg}")
    return proc


def _ensure_git_repo(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    if not (root / ".git").exists():
        _run_git(["init"], cwd=root)
        _run_git(["config", "user.email", "openwrt-config@local"], cwd=root)
        _run_git(["config", "user.name", "OpenWrt Config Manager"], cwd=root)
        # Initial commit so diffs/revisions have a base.
        keep = root / ".gitkeep"
        if not keep.exists():
            keep.write_text("", encoding="utf-8")
        _run_git(["add", ".gitkeep"], cwd=root)
        _run_git(["commit", "-m", "Initialize OpenWrt config store"], cwd=root)


@dataclass(frozen=True)
class SnapshotResult:
    router: str
    commit: str
    changed_files: list[str]
    message: str

    def to_dict(self) -> dict:
        return {
            "router": self.router,
            "commit": self.commit,
            "changed_files": list(self.changed_files),
            "message": self.message,
        }


class OpenWrtConfigStore:
    """Local Git-backed store for multi-router OpenWrt /etc/config snapshots."""

    def __init__(self, root: str | Path):
        self.root = Path(root)

    def init(self) -> None:
        _ensure_git_repo(self.root)

    def router_dir(self, router_name: str) -> Path:
        return self.root / "routers" / _normalize_router_name(router_name)

    def config_dir(self, router_name: str) -> Path:
        return self.router_dir(router_name) / CONFIG_DIR_NAME

    def snapshot_router(
        self,
        router_name: str,
        config_files: Mapping[str, str],
        *,
        message: str | None = None,
        source: str = "pull",
        allow_unsafe: bool = False,
        required_interfaces: Sequence[str] = DEFAULT_MANAGEMENT_INTERFACES,
    ) -> SnapshotResult:
        """Write a router's /etc/config files and commit them to local Git.

        By default validates the snapshot for lockout-prone config before commit.
        """
        self.init()
        router = _normalize_router_name(router_name)
        normalized = {Path(name).name: content for name, content in config_files.items()}
        if not normalized:
            raise OpenWrtConfigError("config_files must not be empty")

        report = validate_config_files(normalized, required_interfaces=required_interfaces)
        if not report.ok and not allow_unsafe:
            report.raise_if_unsafe()

        cfg_dir = self.config_dir(router)
        if cfg_dir.exists():
            # Remove files that are no longer present so snapshot is exact.
            for existing in cfg_dir.iterdir():
                if existing.is_file() and existing.name not in normalized:
                    existing.unlink()
        cfg_dir.mkdir(parents=True, exist_ok=True)

        changed: list[str] = []
        for name, content in sorted(normalized.items()):
            target = cfg_dir / name
            old = target.read_text(encoding="utf-8") if target.exists() else None
            if old != content:
                target.write_text(content, encoding="utf-8")
                changed.append(name)

        rel = self.router_dir(router).relative_to(self.root)
        _run_git(["add", "--", str(rel)], cwd=self.root)

        # Commit only if there are staged changes.
        staged = _run_git(["diff", "--cached", "--name-only", "--", str(rel)], cwd=self.root)
        staged_files = [line.strip() for line in staged.stdout.splitlines() if line.strip()]
        ts = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        msg = message or f"snapshot {router} from {source} at {ts}"
        if staged_files:
            _run_git(["commit", "-m", msg, "--", str(rel)], cwd=self.root)
        commit = _run_git(["rev-parse", "HEAD"], cwd=self.root).stdout.strip()
        return SnapshotResult(router=router, commit=commit, changed_files=changed or staged_files, message=msg)

    def list_revisions(self, router_name: str, *, max_count: int = 50) -> list[dict]:
        self.init()
        router = _normalize_router_name(router_name)
        rel = str(self.router_dir(router).relative_to(self.root))
        proc = _run_git(
            ["log", f"--max-count={max(1, int(max_count))}", "--format=%H%x09%ct%x09%s", "--", rel],
            cwd=self.root,
        )
        rows: list[dict] = []
        for line in proc.stdout.splitlines():
            if not line.strip():
                continue
            commit, ts, subject = [*line.split("\t", 2), "", ""][:3]
            rows.append({"commit": commit, "timestamp": int(ts) if ts.isdigit() else ts, "subject": subject})
        return rows

    def show_diff(self, router_name: str, rev_a: str, rev_b: str = "HEAD") -> str:
        self.init()
        router = _normalize_router_name(router_name)
        rel = str(self.router_dir(router).relative_to(self.root))
        # Validate rev names are simple refs/hashes to avoid option injection.
        for rev in (rev_a, rev_b):
            if not re.fullmatch(r"[A-Za-z0-9._^~/-]+", rev):
                raise OpenWrtConfigError(f"invalid revision: {rev!r}")
        proc = _run_git(["diff", rev_a, rev_b, "--", rel], cwd=self.root)
        return proc.stdout

    def read_router_files(self, router_name: str, *, revision: str = "HEAD") -> dict[str, str]:
        """Read a router's etc/config files from the working tree or a revision."""
        self.init()
        router = _normalize_router_name(router_name)
        if not re.fullmatch(r"[A-Za-z0-9._^~/-]+", revision):
            raise OpenWrtConfigError(f"invalid revision: {revision!r}")
        if revision == "WORKTREE":
            cfg_dir = self.config_dir(router)
            if not cfg_dir.exists():
                return {}
            return {p.name: p.read_text(encoding="utf-8") for p in sorted(cfg_dir.iterdir()) if p.is_file()}

        rel = str((self.router_dir(router) / CONFIG_DIR_NAME).relative_to(self.root))
        # List files at revision.
        ls = _run_git(["ls-tree", "-r", "--name-only", revision, "--", rel], cwd=self.root)
        files: dict[str, str] = {}
        for line in ls.stdout.splitlines():
            path = line.strip()
            if not path:
                continue
            show = _run_git(["show", f"{revision}:{path}"], cwd=self.root)
            files[Path(path).name] = show.stdout
        return files

    def prepare_rollback_bundle(
        self,
        router_names: Sequence[str],
        *,
        revision: str = "HEAD",
        output_path: str | Path | None = None,
    ) -> Path:
        """Create a tar.gz rollback bundle for one or more routers at a revision.

        The bundle contains per-router etc/config files and a manifest. It is
        intended for safe, reviewable rollback (apply is a separate explicit step).
        """
        self.init()
        if not router_names:
            raise OpenWrtConfigError("router_names must not be empty")
        if not re.fullmatch(r"[A-Za-z0-9._^~/-]+", revision):
            raise OpenWrtConfigError(f"invalid revision: {revision!r}")

        routers = [_normalize_router_name(n) for n in router_names]
        if output_path is None:
            fd, tmp = tempfile.mkstemp(prefix="openwrt-rollback-", suffix=".tar.gz")
            os.close(fd)
            out = Path(tmp)
        else:
            out = Path(output_path)
            out.parent.mkdir(parents=True, exist_ok=True)

        manifest_lines = [f"revision={revision}", f"routers={','.join(routers)}"]
        with tempfile.TemporaryDirectory(prefix="openwrt-rollback-") as td:
            root = Path(td)
            for router in routers:
                files = self.read_router_files(router, revision=revision)
                if not files:
                    # include empty marker to make absence explicit
                    manifest_lines.append(f"{router}:EMPTY")
                    continue
                manifest_lines.append(f"{router}:{len(files)} files")
                dest = root / router / CONFIG_DIR_NAME
                dest.mkdir(parents=True, exist_ok=True)
                for name, content in files.items():
                    (dest / name).write_text(content, encoding="utf-8")
            (root / "MANIFEST.txt").write_text("\n".join(manifest_lines) + "\n", encoding="utf-8")
            with tarfile.open(out, "w:gz") as tar:
                for p in sorted(root.rglob("*")):
                    tar.add(p, arcname=str(p.relative_to(root)))
        return out


def snapshot_from_local_tree(
    store: OpenWrtConfigStore,
    router_name: str,
    config_dir: str | Path,
    *,
    message: str | None = None,
) -> SnapshotResult:
    """Read /etc/config-style files from a local directory and snapshot them."""
    src = Path(config_dir)
    if not src.exists() or not src.is_dir():
        raise OpenWrtConfigError(f"config_dir does not exist: {src}")
    files: dict[str, str] = {}
    for p in sorted(src.iterdir()):
        if p.is_file():
            files[p.name] = p.read_text(encoding="utf-8")
    if not files:
        raise OpenWrtConfigError(f"no config files found in {src}")
    return store.snapshot_router(router_name, files, message=message, source=f"local:{src}")


def preview_proposed_changes(
    current: Mapping[str, str],
    proposed: Mapping[str, str],
    *,
    router_name: str = "router",
    required_interfaces: Sequence[str] = DEFAULT_MANAGEMENT_INTERFACES,
) -> dict:
    """Dry-run preview: diff + safety guard result. Does not apply changes."""
    diff = diff_config_files(current, proposed, router_name=router_name)
    report = guard_proposed_changes(current, proposed, required_interfaces=required_interfaces)
    return {
        "router": router_name,
        "diff": diff,
        "ok": report.ok,
        "violations": [v.to_dict() for v in report.violations],
    }
