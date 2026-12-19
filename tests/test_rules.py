import pytest

from engine.rules import Trip, assess, great_circle_km, _eu_band


def by(findings):
    return {f.regime: f for f in findings}


def test_distance_sanity():
    # FRA-JFK is about 6,200 km; CDG-MAD about 1,060 km
    assert 6100 < great_circle_km("FRA", "JFK") < 6300
    assert 1000 < great_circle_km("CDG", "MAD") < 1100


def test_bands():
    assert _eu_band(1500, False) == 1
    assert _eu_band(1501, False) == 2
    assert _eu_band(3500, False) == 2
    assert _eu_band(3501, False) == 3
    assert _eu_band(4000, True) == 2  # intra-EU over 1,500 km stays at the middle band


def test_eu_longhaul_delay_5h():
    r = by(assess(Trip("FRA", "JFK", "LH", "delay", arrival_delay_min=300)))
    assert r["EU261"].amount == 600 and r["EU261"].currency == "EUR"
    assert r["US_DOT"].kind == "none"  # international threshold is 6 h


def test_eu_longhaul_delay_3h30_halved():
    r = by(assess(Trip("FRA", "JFK", "LH", "delay", arrival_delay_min=210)))
    assert r["EU261"].amount == 300


def test_eu_short_delay_under_3h():
    r = by(assess(Trip("CDG", "MAD", "AF", "delay", arrival_delay_min=170)))
    assert r["EU261"].amount == 0


def test_eu_short_delay_3h10():
    r = by(assess(Trip("CDG", "MAD", "AF", "delay", arrival_delay_min=190)))
    assert r["EU261"].amount == 250


def test_inbound_to_eu_needs_eu_carrier():
    assert "EU261" not in by(assess(Trip("ICN", "FRA", "KE", "delay", arrival_delay_min=300)))
    assert by(assess(Trip("ICN", "FRA", "LH", "delay", arrival_delay_min=300)))["EU261"].amount == 600


def test_uk_inbound_on_uk_carrier():
    r = by(assess(Trip("JFK", "LHR", "BA", "delay", arrival_delay_min=250)))
    assert r["UK261"].amount == 520 and r["UK261"].currency == "GBP"
    assert "EU261" not in r


def test_extraordinary_circumstances():
    r = by(assess(Trip("CDG", "MAD", "AF", "delay", arrival_delay_min=400, extraordinary=True)))
    assert r["EU261"].amount == 0


def test_cancellation_notice_14_days():
    r = by(assess(Trip("CDG", "MAD", "AF", "cancellation", notice_days=20)))
    assert r["EU261"].amount == 0


def test_cancellation_late_notice():
    r = by(assess(Trip("CDG", "MAD", "AF", "cancellation", notice_days=2)))
    assert r["EU261"].amount == 250


def test_cancellation_rerouted_close_to_schedule_exempt():
    r = by(assess(Trip("CDG", "MAD", "AF", "cancellation", notice_days=3, rerouted=True,
                       reroute_depart_early_min=30, arrival_delay_min=90)))
    assert r["EU261"].amount == 0


def test_appr_large_within_control():
    r = by(assess(Trip("YYZ", "YVR", "AC", "delay", arrival_delay_min=7 * 60, within_control=True)))
    assert r["CA_APPR"].amount == 700


def test_appr_outside_control():
    r = by(assess(Trip("YYZ", "YVR", "AC", "delay", arrival_delay_min=7 * 60, within_control=False)))
    assert r["CA_APPR"].amount == 0


def test_appr_denied_boarding():
    r = by(assess(Trip("YYZ", "YVR", "AC", "denied_boarding", arrival_delay_min=10 * 60)))
    assert r["CA_APPR"].amount == 2400


def test_dot_domestic_cancellation_refund():
    r = by(assess(Trip("LAX", "SFO", "UA", "cancellation", fare_paid=189.0)))
    assert r["US_DOT"].kind == "refund" and r["US_DOT"].amount == 189.0


def test_dot_domestic_delay_3h():
    assert by(assess(Trip("LAX", "SFO", "UA", "delay", arrival_delay_min=180)))["US_DOT"].kind == "refund"
    assert by(assess(Trip("LAX", "SFO", "UA", "delay", arrival_delay_min=179)))["US_DOT"].kind == "none"


def test_dot_accepted_alternative():
    r = by(assess(Trip("LAX", "SFO", "UA", "cancellation", accepted_alternative=True)))
    assert r["US_DOT"].kind == "none"
