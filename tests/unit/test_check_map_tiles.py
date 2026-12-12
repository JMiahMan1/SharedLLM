"""The deploy check that phones can load map tiles cross-origin."""
import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("check_map_tiles", Path(__file__).parents[2] / "scripts" / "check_map_tiles.py")
cmt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cmt)


def test_one_wildcard_or_the_app_origin_is_accepted():
    assert cmt.cors_problem(["*"]) is None
    assert cmt.cors_problem(["https://localhost"]) is None


def test_two_values_are_refused_as_browsers_do():
    # The 2026-12-11 black maps: Caddy's "*" plus Martin's echo of the origin.
    assert "2 Access-Control-Allow-Origin values" in cmt.cors_problem(["*", "https://localhost"])
    assert "2 Access-Control-Allow-Origin values" in cmt.cors_problem(["*, https://localhost"])


def test_missing_or_other_origin_is_refused():
    assert cmt.cors_problem([]) == "no Access-Control-Allow-Origin header"
    assert "not https://localhost" in cmt.cors_problem(["https://jarvis.example.com"])
