from datetime import timedelta

from sevak_agent import times


def test_a_time_without_an_offset_is_india_time():
    assert times.parse("2027-01-05T10:00") == times.parse("2027-01-05T04:30:00Z")


def test_people_and_the_model_get_the_weekday():
    moment = times.parse("2027-01-05T04:30:00Z")
    assert times.for_model(moment) == "Tue 2027-01-05 10:00"
    assert times.for_people(moment) == "Tue, 5 Jan, 10:00 AM"
    assert times.clock(times.parse("2027-01-05T12:05")) == "12:05 PM"


def test_start_times_are_joined_into_runs():
    first = times.parse("2027-01-05T09:00")
    starts = [first + timedelta(minutes=30 * n) for n in (0, 1, 2, 10)] + [first + timedelta(days=1)]
    assert times.start_times(starts) == {"Tue 2027-01-05": "09:00-10:00, 14:00", "Wed 2027-01-06": "09:00"}
