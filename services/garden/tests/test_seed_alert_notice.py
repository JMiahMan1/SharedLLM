"""The seed alert opens the garden page when it is tapped."""

import asyncio

from services.common import notify
from services.garden.seed_price_checks import send_seed_alert


def test_seed_alert_links_to_the_garden(monkeypatch):
    sent = []

    async def fake_send_many(users, make, **_kw):
        sent.extend(make(user) for user in users)
        return len(sent)

    monkeypatch.setattr(notify, "send_many", fake_send_many)
    assert asyncio.run(send_seed_alert(["sam", "alex"], "Seeds are low", "Order soon")) == 2
    assert [body["data"]["link"]["route"] for body in sent] == ["garden", "garden"]
