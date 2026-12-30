import pygeohash
import pytest

from modgtfs.mods.identification import Matcher, Record


def _match(existing, record):
    return Matcher(iter(existing)).match(record)


def _record(record_id, *names, exact=("",)):
    return Record(record_id, exact, names)


@pytest.mark.parametrize("existing, name, matches", [
    ("abcdefghijklmnopqrstu", "abcdefghijklmnopqrstu", True),
    # 1 of 21 characters differs, a similarity of more than 95%
    ("abcdefghijklmnopqrstu", "abcdefghijklmnopqrstX", True),
    # 1 of 20 characters differs, which is exactly 95% and therefore not enough
    ("abcdefghijklmnopqrst", "abcdefghijklmnopqrsX", False),
    ("abcdefghijklmnopqrstu", "", False),
])
def test_names_match_if_more_than_95_percent_similar(existing, name, matches):
    assert (_match([_record("1", existing)], _record("x", name)) == "1") is matches


def test_prefers_the_most_similar_name_and_then_the_same_id():
    existing = [
        _record("1", "central station east side entrances"), _record("2", "central station east side entrance"),
        _record("3", "central station east side entrance"),
    ]

    assert _match(existing, _record("x", "central station east side entrance")) == "2"
    assert _match(existing, _record("3", "central station east side entrance")) == "3"


def test_identifies_only_with_records_covering_all_service_days():
    existing = [Record("1", ("",), (), days=0b0111), Record("2", ("",), (), days=0b1100)]

    assert _match(existing, Record("x", ("",), (), days=0b0101)) == "1"
    assert _match(existing, Record("x", ("",), (), days=0b1000)) == "2"
    assert _match(existing, Record("x", ("",), (), days=0b1001)) is None


def test_all_criteria_need_to_match():
    existing = [_record("1", "10", "north - south", exact=("", "3"))]

    assert _match(existing, _record("x", "10", "north - south", exact=("", "3"))) == "1"
    assert _match(existing, _record("x", "10", "north - south", exact=("", "0"))) is None
    assert _match(existing, _record("x", "10", "east - west", exact=("", "3"))) is None
    assert _match(existing, _record("x", "11", "north - south", exact=("", "3"))) is None


def test_empty_names_do_not_identify_on_their_own():
    existing = [_record("1", "10", ""), _record("2", "", "")]

    # both routes without long name are equal, as their short names match
    assert _match(existing, _record("x", "10", "")) == "1"
    assert _match(existing, _record("x", "", "")) is None
    assert _match([_record("2", "", exact=("", "3"))], _record("x", "", exact=("", "3"))) == "2"


def _at(position, record_id="x"):
    return Record(record_id, ("",), (), position=position)


@pytest.mark.parametrize("latitude, matches", [
    # about 45 and 56 meters to the north
    (48.0004, True),
    (48.0005, False),
])
def test_positions_match_if_closer_than_50_meters(latitude, matches):
    assert (_match([_at((48.0, 9.5), "1")], _at((latitude, 9.5))) == "1") is matches


def test_positions_match_across_geohash_cells():
    latitude, longitude, _, width = pygeohash.decode_exactly(pygeohash.encode(48.0, 9.5, precision=7))
    border = longitude + width
    west, east = (latitude, border - 0.0001), (latitude, border + 0.0001)

    assert pygeohash.encode(*west, precision=7) != pygeohash.encode(*east, precision=7)
    assert _match([_at(west, "1")], _at(east)) == "1"


def test_positions_take_the_closest_candidate_and_then_the_same_id():
    existing = [_at((48.0, 9.5), "1"), _at((48.0002, 9.5), "2"), _at((48.0002, 9.5), "3")]

    assert _match(existing, _at((48.00005, 9.5), "2")) == "1"
    assert _match(existing, _at((48.00015, 9.5))) == "2"
    assert _match(existing, _at((48.00015, 9.5), "3")) == "3"


def test_missing_exact_values_never_match():
    existing = [Record("1", None, ())]

    assert _match(existing, Record("1", None, ())) is None
