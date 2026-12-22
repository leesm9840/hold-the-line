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
    # no compensation, but a delay of 5 h+ still gives the right to a refund (Art. 6(1)(iii), Art. 8(1)(a))
    assert r["EU261"].kind == "refund" and "Art. 8(1)(a) with Art. 6(1)(iii)" in r["EU261"].sources
    r = by(assess(Trip("CDG", "MAD", "AF", "delay", arrival_delay_min=200, extraordinary=True)))
    assert r["EU261"].kind == "none"


def test_cancellation_notice_14_days():
    r = by(assess(Trip("CDG", "MAD", "AF", "cancellation", notice_days=20)))
    assert r["EU261"].kind == "refund" and not r["EU261"].amount  # no compensation, refund still owed (Art. 8)
    r = by(assess(Trip("CDG", "MAD", "AF", "cancellation", notice_days=20, rerouted=True)))
    assert r["EU261"].kind == "none"  # took the re-routing instead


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


def test_refund_ranked_above_nothing_owed():
    f = assess(Trip(origin="LAX", destination="FRA", carrier="UA", event="cancellation", notice_days=20, extraordinary=True))
    assert f[0].kind == "refund" and f[-1].kind == "none" or all(x.kind == "refund" for x in f)


def test_taking_the_rebooking_ends_dot_refund():
    f = by(assess(Trip(origin="LAX", destination="SFO", carrier="UA", event="cancellation", notice_days=10,
                       rerouted=True, arrival_delay_min=330)))
    assert f["US_DOT"].kind == "none"


def test_ranking_compares_value_across_currencies():
    # 900 CAD (APPR) is about 594 EUR: it must not outrank 600 EUR just because 900 > 600
    f = assess(Trip(origin="YUL", destination="CDG", carrier="AF", event="denied_boarding", arrival_delay_min=45))
    vals = [(x.regime, x.amount, x.currency) for x in f]
    assert vals[0] == ("EU261", 600, "EUR") and ("CA_APPR", 900, "CAD") in vals


def test_eu2026_2202_caveat_only_for_later_flights():
    base = dict(origin="FRA", destination="MAD", carrier="LH", event="delay", arrival_delay_min=200)
    before = {f.regime: f for f in assess(Trip(**base, flight_date="2027-10-21"))}["EU261"]
    after = {f.regime: f for f in assess(Trip(**base, flight_date="2027-10-23"))}["EU261"]
    assert before.amount == after.amount == 250  # FRA-MAD about 1,420 km
    assert not any("2026/2202" in c for c in before.caveats)
    assert any("2026/2202" in c for c in after.caveats)


def test_outermost_region_is_intra_eu():
    # Paris to Reunion: Reunion is EU territory (Art. 355 TFEU), so Art. 7(1)(b) gives 400, not 600.
    r = by(assess(Trip("CDG", "RUN", "AF", "delay", arrival_delay_min=300)))
    assert r["EU261"].amount == 400
