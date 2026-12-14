"""Per-guest run context passed to every agent tool via RunContextWrapper[GuestSession]."""

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field, field_validator

PROPERTY_TZ = ZoneInfo("America/Los_Angeles")
PROPERTY_ID = "harbor_point"
# The demo guest, shared by the CLI, try_agent and the eval runner.
DEMO_ROOM = "214"
DEMO_GUEST = "Jordan Lee"


class GuestSession(BaseModel):
    """Trusted guest state. Tools read room and local_time from here, never from model arguments."""

    property_id: str
    room: str
    guest_name: str
    local_time: datetime
    version: str
    events: list[dict[str, Any]] = Field(default_factory=list)
    # What the guest actually said this turn, set by the app before each run. Paid tools check it for a
    # yes (concierge.confirmation), so no agent can claim a confirmation the guest didn't give.
    latest_guest_message: str | None = None

    @field_validator("local_time")
    @classmethod
    def _require_property_time(cls, value: datetime) -> datetime:
        # A naive datetime would let is_open silently compare against the wrong clock.
        if value.tzinfo is None:
            raise ValueError("local_time must be timezone-aware")
        return value.astimezone(PROPERTY_TZ)
