from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from concierge.session import PROPERTY_TZ, GuestSession


def make_guest(local_time: datetime) -> GuestSession:
    return GuestSession(
        property_id="harbor_point", room="1412", guest_name="Test Guest", local_time=local_time, version="v1"
    )


def test_naive_local_time_rejected() -> None:
    with pytest.raises(ValidationError):
        make_guest(datetime(2026, 11, 27, 21, 30))


def test_aware_local_time_converted_to_property_zone() -> None:
    guest = make_guest(datetime(2026, 11, 28, 5, 30, tzinfo=UTC))
    assert guest.local_time.tzinfo == PROPERTY_TZ
    assert guest.local_time.hour == 21
    assert guest.events == []
