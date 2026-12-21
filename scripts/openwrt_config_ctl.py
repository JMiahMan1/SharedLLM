#!/usr/bin/env python3
"""Manage OpenWrt config snapshots, diffs, guards, and deterministic IP plans.

Examples (run from repo root):
  python3 scripts/openwrt_config_ctl.py ip-plan --base-cidr 10.0.0.0/23
  python3 scripts/openwrt_config_ctl.py snapshot --store ./data/openwrt-configs --router router-a --config-dir /path/to/etc/config
  python3 scripts/openwrt_config_ctl.py revisions --store ./data/openwrt-configs --router router-a
  python3 scripts/openwrt_config_ctl.py diff --store ./data/openwrt-configs --router router-a --from REV --to HEAD
  python3 scripts/openwrt_config_ctl.py rollback-bundle --store ./data/openwrt-configs --router router-a --router router-b --revision HEAD --out /tmp/rollback.tar.gz
  python3 scripts/openwrt_config_ctl.py preview --router router-a --current-dir /path/current --proposed-dir /path/proposed

No household-specific values are hardcoded; all targets are passed as arguments.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from services.gateway.openwrt_config import (  # noqa: E402
    OpenWrtConfigStore,
    preview_proposed_changes,
    snapshot_from_local_tree,
)
from services.homehub.network_ip_plan import build_ip_plan, format_plan  # noqa: E402


def _read_dir(path: str) -> dict[str, str]:
    p = Path(path)
    if not p.is_dir():
        raise SystemExit(f"config dir not found: {p}")
    files = {f.name: f.read_text(encoding="utf-8") for f in sorted(p.iterdir()) if f.is_file()}
    if not files:
        raise SystemExit(f"no config files found in {p}")
    return files


def cmd_ip_plan(args: argparse.Namespace) -> int:
    kwargs = {}
    if args.role:
        kwargs["role_order"] = args.role
    plan = build_ip_plan(args.base_cidr, **kwargs)
    if args.json:
        print(json.dumps(plan.to_dict(), indent=2))
    else:
        print(format_plan(plan))
    return 0


def cmd_snapshot(args: argparse.Namespace) -> int:
    store = OpenWrtConfigStore(args.store)
    result = snapshot_from_local_tree(store, args.router, args.config_dir, message=args.message)
    print(json.dumps(result.to_dict(), indent=2))
    return 0


def cmd_revisions(args: argparse.Namespace) -> int:
    store = OpenWrtConfigStore(args.store)
    rows = store.list_revisions(args.router, max_count=args.max_count)
    print(json.dumps(rows, indent=2))
    return 0


def cmd_diff(args: argparse.Namespace) -> int:
    store = OpenWrtConfigStore(args.store)
    print(store.show_diff(args.router, args.rev_from, args.to))
    return 0


def cmd_rollback_bundle(args: argparse.Namespace) -> int:
    store = OpenWrtConfigStore(args.store)
    out = store.prepare_rollback_bundle(args.router, revision=args.revision, output_path=args.out)
    print(str(out))
    return 0


def cmd_preview(args: argparse.Namespace) -> int:
    current = _read_dir(args.current_dir) if args.current_dir else {}
    proposed = _read_dir(args.proposed_dir)
    result = preview_proposed_changes(current, proposed, router_name=args.router)
    print(json.dumps(result, indent=2))
    if args.require_safe and not result["ok"]:
        return 2
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    ip = sub.add_parser("ip-plan", help="Show deterministic IP assignment plan")
    ip.add_argument("--base-cidr", required=True, help="Base subnet, e.g. 10.0.0.0/23")
    ip.add_argument("--role", action="append", help="Role name (repeat to override order)")
    ip.add_argument("--json", action="store_true")
    ip.set_defaults(func=cmd_ip_plan)

    snap = sub.add_parser("snapshot", help="Snapshot a local OpenWrt /etc/config dir into Git")
    snap.add_argument("--store", required=True, help="Local git store path")
    snap.add_argument("--router", required=True, help="Router name/id")
    snap.add_argument("--config-dir", required=True, help="Directory containing config files")
    snap.add_argument("--message")
    snap.set_defaults(func=cmd_snapshot)

    rev = sub.add_parser("revisions", help="List snapshot revisions for a router")
    rev.add_argument("--store", required=True)
    rev.add_argument("--router", required=True)
    rev.add_argument("--max-count", type=int, default=50)
    rev.set_defaults(func=cmd_revisions)

    d = sub.add_parser("diff", help="Show diff between two revisions for a router")
    d.add_argument("--store", required=True)
    d.add_argument("--router", required=True)
    d.add_argument("--from", dest="rev_from", required=True)
    d.add_argument("--to", default="HEAD")
    d.set_defaults(func=cmd_diff)

    rb = sub.add_parser("rollback-bundle", help="Create rollback tarball for router(s)")
    rb.add_argument("--store", required=True)
    rb.add_argument("--router", action="append", required=True, help="Router name (repeatable)")
    rb.add_argument("--revision", default="HEAD")
    rb.add_argument("--out", help="Output .tar.gz path")
    rb.set_defaults(func=cmd_rollback_bundle)

    pv = sub.add_parser("preview", help="Dry-run diff + safety guard for proposed config dir")
    pv.add_argument("--router", default="router")
    pv.add_argument("--current-dir")
    pv.add_argument("--proposed-dir", required=True)
    pv.add_argument("--require-safe", action="store_true", help="Exit 2 when unsafe")
    pv.set_defaults(func=cmd_preview)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
