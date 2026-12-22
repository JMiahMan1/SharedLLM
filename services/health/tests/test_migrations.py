"""An existing database gains new model columns at startup instead of crash-looping.

``create_all`` creates missing tables but never alters an existing one, so a
field added to a model (like ``FoodEntry.category``) reaches a deployed
database through the ``add_missing_columns`` step in the app's lifespan.
"""
from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from services.health import main as health_main


def test_foodentry_category_is_added_to_an_existing_database(tmp_path):
    # A database from before the category column existed: the table is there,
    # the column is not.
    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}", connect_args={"check_same_thread": False})
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE foodentry ("
                "id INTEGER PRIMARY KEY, user_id VARCHAR NOT NULL, day VARCHAR NOT NULL, "
                "meal VARCHAR NOT NULL, name VARCHAR NOT NULL)"
            )
        )
    health_main.app.state.engine = engine
    try:
        with TestClient(health_main.app) as client:
            client.headers.update({"X-Internal-Secret": health_main.INTERNAL_SECRET, "X-User-Id": "alex"})
            with engine.connect() as conn:
                columns = {row[1] for row in conn.execute(text("PRAGMA table_info(foodentry)"))}
            assert "category" in columns
            # The column is usable: logging and listing food no longer raises
            # "no such column: foodentry.category".
            logged = client.post("/food", json={"day": "2026-10-21", "name": "Apple", "calories": 95})
            assert logged.status_code == 200, logged.text
            assert logged.json()["category"] is None
            assert client.get("/food", params={"day": "2026-10-21"}).status_code == 200
    finally:
        health_main.app.state.engine = None
