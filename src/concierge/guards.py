"""Operating-hours rules for Harbor Point."""

from datetime import datetime, time

ALWAYS_OPEN = "24/7"


def _parse_hhmm(hhmm: str) -> time:
    hours, minutes = hhmm.split(":")
    return time(int(hours), int(minutes))


def is_open(hours: dict[str, str] | str, local_time: datetime) -> bool:
    """True if a place with these hours is open at local_time.

    Opening is inclusive and closing is exclusive: a 22:00 close means 22:00 is closed.
    No Harbor Point window crosses midnight, so a simple range check is enough.
    """
    if hours == ALWAYS_OPEN:
        return True
    opens = _parse_hhmm(hours["open"])
    closes = _parse_hhmm(hours["close"])
    return opens <= local_time.time() < closes


def department_open(hours: dict[str, str] | str, local_time: datetime) -> tuple[bool, str | None]:
    """(is it open?, next opening "HH:MM" if closed).

    Windows are daily, so a closed department next opens at its opening time,
    later today if before opening, or tomorrow if after closing.
    """
    if is_open(hours, local_time):
        return True, None
    return False, hours["open"]


def open_menu_id(menus: list[dict], local_time: datetime) -> str | None:
    """Id of the menu open at local_time, or None if every menu is closed."""
    for menu in menus:
        if is_open(menu["hours"], local_time):
            return menu["id"]
    return None
