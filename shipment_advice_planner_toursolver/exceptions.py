# Copyright 2026 ACSONE SA/NV
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo.exceptions import UserError


class ToursolverApiError(UserError):
    """Error returned by (or raised while calling) the TourSolver API."""


class ToursolverTemporaryError(ToursolverApiError):
    """Transient failure of the TourSolver API: the call can be retried.

    E.g. the service is throttling the calls (HTTP 429), is temporarily
    unavailable (HTTP 502/503/504) or doesn't answer in time.
    """

    def __init__(self, message, retry_after=None):
        super().__init__(message)
        # delay requested by the service before retrying, in seconds
        self.retry_after = retry_after
