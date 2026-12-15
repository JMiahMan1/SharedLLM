"""Fuel-price state fallbacks when the household Nominatim omits the state.

Its boundary data has no US states, so a reverse or postalcode answer names
only street, town, county and ZIP. The ZIP's 3-digit prefix, or a state the
caller already typed, is the only signal left to pick the AAA state page.
"""
import pytest

import services.geo.main as geo
from services.geo.zip_state import state_for_zip


@pytest.mark.parametrize("zip5, expected", [
    ("85281", "AZ"),   # Tempe
    ("87501", "NM"),   # Santa Fe
    ("84101", "UT"),   # Salt Lake City
    ("80202", "CO"),   # Denver
    ("89101", "NV"),   # Las Vegas
    ("90001", "CA"),   # Los Angeles
    ("10001", "NY"),   # Manhattan
    ("00501", "NY"),   # Holtsville, IRS
    ("05501", "MA"),   # Andover, IRS
    ("71401", "LA"),   # Alexandria
    ("20171", "VA"),   # Dulles
    ("73942", "OK"),   # Guymon, Oklahoma panhandle
    ("20001", "DC"),   # Washington
    ("00000", None),   # unassigned prefix
])
def test_state_for_zip(zip5, expected):
    assert state_for_zip(zip5) == expected


#: (location, display_name) pairs the household Nominatim really answers with:
#: no state anywhere, a street or venue in front of the town, and a county.
_OMITS_STATE = [
    ("33.43,-111.94", "South Mill Avenue, Tempe, Maricopa County, 85281, United States"),
    ("Tempe, AZ", "Whole Foods Market, 750, South Ash Avenue, Tempe, Maricopa County, 85281, United States"),
    ("85281", "85281, Tempe, Maricopa County, United States"),
]


@pytest.mark.parametrize("location, display_name", _OMITS_STATE)
@pytest.mark.asyncio
async def test_nominatim_resolve_without_a_state(monkeypatch, location, display_name):
    async def fake_nominatim(path, params, timeout_s=6.0, *, allow_public=False):
        return {"display_name": display_name}

    monkeypatch.setattr(geo, "_nominatim", fake_nominatim)
    answer = await geo._nominatim_resolve(location)

    assert answer["state_code"] == "AZ"
    assert answer["city"] == "Tempe"


def test_no_prefix_belongs_to_two_states():
    """The flattened table keeps the last state for a prefix, so an overlap
    would silently pick whichever state is listed later."""
    from services.geo.zip_state import _ZIP3_RANGES
    owner: dict[str, str] = {}
    for state, ranges in _ZIP3_RANGES.items():
        for lo, hi in ranges:
            for i in range(int(lo), int(hi) + 1):
                prefix = f"{i:03d}"
                assert prefix not in owner, f"{prefix} is both {owner[prefix]} and {state}"
                owner[prefix] = state
