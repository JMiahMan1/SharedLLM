# services/geo/zip_state.py
"""Map a 5-digit US ZIP code to its state via USPS 3-digit prefix ranges.

The household Nominatim's data has no state boundaries, so its answers never
name the state (geo.main._nominatim_resolve has the story). The ZIP prefix is
the only state signal left for a fuel-price lookup. Ranges are the published
USPS ZIP3 assignments for the 50 states and DC; a few prefixes inside a
range are unassigned and still resolve to that state, which is the right
neighborhood for an average gas price.
"""
import re

#: USPS ZIP3 prefix ranges per state, each as (first prefix, last prefix).
_ZIP3_RANGES: dict[str, list[tuple[str, str]]] = {
    "AK": [("995", "999")],
    "AL": [("350", "369")],
    "AR": [("716", "729")],
    "AZ": [("850", "865")],
    "CA": [("900", "961")],
    "CO": [("800", "816")],
    "CT": [("060", "069")],
    # 201 is Dulles, Virginia (listed under VA), not Washington.
    "DC": [("200", "200"), ("202", "205"), ("569", "569")],
    "DE": [("197", "199")],
    "FL": [("320", "349")],
    "GA": [("300", "319"), ("398", "399")],
    "HI": [("967", "968")],
    "IA": [("500", "528")],
    "ID": [("832", "838")],
    "IL": [("600", "629")],
    "IN": [("460", "479")],
    "KS": [("660", "679")],
    "KY": [("400", "427")],
    "LA": [("700", "714")],
    "MA": [("010", "027"), ("055", "055")],
    "MD": [("206", "219")],
    "ME": [("039", "049")],
    "MI": [("480", "499")],
    "MN": [("550", "567")],
    "MO": [("630", "658")],
    "MS": [("386", "397")],
    "MT": [("590", "599")],
    "NC": [("270", "289")],
    "ND": [("580", "588")],
    "NE": [("680", "693")],
    "NH": [("030", "038")],
    "NJ": [("070", "089")],
    "NM": [("870", "884")],
    "NV": [("889", "898")],
    "NY": [("005", "005"), ("100", "149")],
    "OH": [("430", "459")],
    "OK": [("730", "731"), ("734", "749")],
    "OR": [("970", "979")],
    "PA": [("150", "196")],
    "RI": [("028", "029")],
    "SC": [("290", "299")],
    "SD": [("570", "577")],
    "TN": [("370", "385")],
    # 739 is the Oklahoma panhandle (Guymon 73942), sorted in Amarillo but in OK.
    "TX": [("733", "733"), ("750", "799"), ("885", "885")],
    "UT": [("840", "847")],
    "VA": [("201", "201"), ("220", "246")],
    "VT": [("050", "054"), ("056", "059")],
    "WA": [("980", "994")],
    "WI": [("530", "549")],
    "WV": [("247", "268")],
    "WY": [("820", "831")],
}

#: Flattened prefix -> state, so a lookup is a single dict hit.
_ZIP3_TO_STATE: dict[str, str] = {
    f"{i:03d}": state
    for state, ranges in _ZIP3_RANGES.items()
    for lo, hi in ranges
    for i in range(int(lo), int(hi) + 1)
}

#: The first run of five digits in the string, tolerating "85281-1234".
_ZIP5 = re.compile(r"\d{5}")


def state_for_zip(zip5: str) -> str | None:
    """The 2-letter state for a 5-digit US ZIP (or ZIP+4), or None when the
    prefix is unassigned or the string holds no ZIP at all."""
    match = _ZIP5.search(zip5 or "")
    if not match:
        return None
    return _ZIP3_TO_STATE.get(match.group(0)[:3])
