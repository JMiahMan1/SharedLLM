"""The fault list: what counts, what is one fault, and when admins hear about it (services/logging/faults.py)."""
import asyncio

import fakeredis.aioredis
import pytest

from services.logging import error_alerts, faults

NOW = 1_790_000_000.0
MINUTE = 60
DAY = 86400
ACCESS = 'INFO:     172.26.0.9:4120 - "GET /api/notes/{n} HTTP/1.1" {status} Whatever'
NO_HOST = "{who} failed: Cannot connect to host telemetry:8006 ssl:default [Temporary failure in name resolution]"


@pytest.fixture(autouse=True)
def zone(monkeypatch):
    monkeypatch.setenv("TZ", "America/Phoenix")


@pytest.fixture
def r():
    return fakeredis.aioredis.FakeRedis(decode_responses=True)


@pytest.fixture
def told(monkeypatch):
    notices = []

    async def notify(notice):
        notices.append(notice)
        return True

    monkeypatch.setattr(error_alerts, "notify_admins", notify)
    return notices


def entry(message, level="ERROR", service="gateway"):
    return {"service": service, "level": level, "message": message}


async def happen(r, message, *times, **kw):
    for t in times:
        await faults.on_entry(r, entry(message, **kw), t)
    await asyncio.gather(*list(faults._sending))


@pytest.mark.parametrize("message, level, counts", [
    ("Redis went away", "ERROR", True),
    (ACCESS.format(n=1, status=500), "INFO", True),
    ("RESPONSE POST /api/chat -> 503", "INFO", True),
    ("Notice to someone failed: HTTP 422", "WARNING", True),
    ("saved 512 rows", "INFO", False),
    ("a slow answer", "WARNING", False),
    (ACCESS.format(n=1, status=401), "ERROR", False),
    (ACCESS.format(n=1, status=404), "ERROR", False),
    ("RESPONSE GET /api/x -> 403", "WARNING", False),
    ("Identity not ready (attempt 2), last one failed", "WARNING", False),
])
def test_what_counts_as_a_fault(message, level, counts):
    assert faults.is_fault(entry(message, level)) is counts


async def test_one_unreachable_host_is_one_fault_whoever_it_was_for(r):
    for who in ("Notice chat to ann", "Notice chat to bob", "GET /api/usage"):
        await happen(r, NO_HOST.format(who=who), NOW, level="WARNING")
    await happen(r, NO_HOST.format(who="x"), NOW, level="WARNING", service="rag")
    assert sorted((g["service"], g["count_total"]) for g in await faults.listing(r, NOW)) == [("gateway", 3), ("rag", 1)]


async def test_a_lasting_error_is_told_once_a_day(r, told):
    await happen(r, "Boom", NOW, NOW + 20 * MINUTE, NOW + 40 * MINUTE, NOW + 50 * MINUTE, NOW + 60 * MINUTE)
    assert [n["title"] for n in told] == ["Fault: gateway"]
    assert told[0]["body"] == "Boom (3 times today)" and told[0]["data"]["link"]["href"] == "/admin/database"
    await happen(r, "Boom", *(NOW + DAY + i * 20 * MINUTE for i in range(3)))
    assert len(told) == 2


async def test_a_short_restart_and_warnings_are_listed_but_not_told(r, told):
    await happen(r, "Boom", *(NOW + i for i in range(40)))
    await happen(r, "The sync failed", *(NOW + i * 10 * MINUTE for i in range(12)), level="WARNING")
    assert told == []
    assert sorted(g["count_today"] for g in await faults.listing(r, NOW + 2 * 3600)) == [12, 40]


async def test_a_spike_that_was_already_told_is_not_told_again(r, told):
    await r.set(error_alerts.TOLD_KEY.format(fingerprint=error_alerts.fingerprint(entry("Boom"))), "1")
    await happen(r, "Boom", NOW, NOW + 20 * MINUTE, NOW + 40 * MINUTE)
    assert told == []


async def test_known_is_quiet_and_solved_speaks_up_when_it_comes_back(r, told):
    await happen(r, "Boom", NOW)
    group = (await faults.listing(r, NOW))[0]["fingerprint"]
    assert await faults.set_state(r, group, "known")
    await happen(r, "Boom", *(NOW + i * 20 * MINUTE for i in range(5)))
    assert told == [] and (await faults.listing(r, NOW))[0]["state"] == "known"
    assert await faults.set_state(r, group, "solved")
    await happen(r, "Boom", NOW + 2 * DAY)
    assert [n["title"] for n in told] == ["Fault came back: gateway"]
    assert (await faults.listing(r, NOW + 2 * DAY))[0]["state"] == "new"
    assert not await faults.set_state(r, "nothing", "known")


async def test_a_quiet_week_solves_it_and_a_rare_error_is_not_told(r, told):
    await happen(r, "Boom", NOW)
    assert (await faults.listing(r, NOW + 8 * DAY))[0]["state"] == "solved"
    await happen(r, "Boom", NOW + 8 * DAY)
    assert told == [] and (await faults.listing(r, NOW + 8 * DAY))[0]["state"] == "new"


async def test_at_most_five_an_hour_then_one_that_says_there_are_more(r, told):
    for kind in "abcdefgh":
        await faults.on_entry(r, entry(f"Boom {kind}"), NOW)
        await faults.on_entry(r, entry(f"Boom {kind}"), NOW + 31 * MINUTE)
    for kind in "abcdefgh":
        await faults.on_entry(r, entry(f"Boom {kind}"), NOW + 32 * MINUTE)
    await asyncio.gather(*list(faults._sending))
    assert [n["title"] for n in told] == ["Fault: gateway"] * 5 + ["More faults"]


async def test_faults_that_arrive_together_are_all_counted(r):
    await asyncio.gather(*(faults.on_entry(r, entry("Boom"), NOW) for _ in range(25)))
    assert (await faults.listing(r, NOW))[0]["count_total"] == 25


async def test_secrets_do_not_reach_the_list(r):
    await happen(r, "Boom: Authorization: Bearer abcdef1234567890abcdef\nTraceback ...", NOW)
    message = (await faults.listing(r, NOW))[0]["message"]
    assert "abcdef1234567890" not in message and "Traceback" not in message


async def test_the_day_is_the_households(r):
    evening = 1_790_000_000 - (1_790_000_000 % DAY) + 3600  # 1:00 UTC is 18:00 the day before in Phoenix
    await happen(r, "Boom", evening - 2 * 3600, evening)
    assert (await faults.listing(r, evening))[0]["count_today"] == 2


@pytest.mark.parametrize("message, level, detector", [
    ("Backup check cannot work inside container", "WARNING", faults._is_fault_backup_keyrotation),
    ("Key-rotation check cannot work inside container", "WARNING", faults._is_fault_backup_keyrotation),
    ("Backup check failed: cannot work inside container", "WARNING", faults._is_fault_backup_keyrotation),
    ("Notice timeout when Talk is slow", "WARNING", faults._is_fault_chat_notice_timeout),
    ("Chat notice timeout", "WARNING", faults._is_fault_chat_notice_timeout),
    ("Matter device dropped", "WARNING", faults._is_fault_matter_wiz_drop),
    ("WiZ device unreachable", "WARNING", faults._is_fault_matter_wiz_drop),
    ("Offline snapshot took 26 seconds", "WARNING", faults._is_fault_offline_snapshot),
])
def test_four_new_fault_types(message, level, detector):
    """Each of the four fault types is caught at WARNING level, by its own detector:
    the level is a warning, so is_fault cannot pass via is_error -- the detector is
    what makes the entry a fault."""
    entry_dict = {"service": "control_plane", "level": level, "message": message}
    assert not faults.is_error(entry_dict), f"{message!r} is an error, so the detectors go untested"
    assert detector(entry_dict), f"{detector.__name__} did not match {message!r}"
    assert faults.is_fault(entry_dict) is True, f"is_fault({message!r}, {level}) is not True"
