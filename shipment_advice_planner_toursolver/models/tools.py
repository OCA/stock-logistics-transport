# Copyright 2023 ACSONE SA/NV
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from typing import Any, NamedTuple


def seconds_to_duration(sec):
    m, s = divmod(sec, 60)
    h, m = divmod(m, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def duration_to_hours(value):
    """Convert a TourSolver duration into a number of hours.

    TourSolver expresses durations either as a number of minutes or as a
    "hh:mm" / "hh:mm:ss" string.
    """
    if not value:
        return 0.0
    if isinstance(value, (int, float)):
        return value / 60
    parts = [int(part) for part in str(value).split(":")]
    if len(parts) == 1:
        return parts[0] / 60
    hours, minutes = parts[0], parts[1]
    seconds = parts[2] if len(parts) > 2 else 0
    return hours + minutes / 60 + seconds / 3600


class ToursolverOrder(NamedTuple):
    """An order sent to TourSolver: the pickings of a partner for an operation.

    The order id is used as stop id by TourSolver: it's the link between the
    visits of a simulation and the pickings.
    """

    id: str
    partner: Any  # res.partner
    operation_type: str  # "delivery" or "pickup"
    pickings: Any  # stock.picking
