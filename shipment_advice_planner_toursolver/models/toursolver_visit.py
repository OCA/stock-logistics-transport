# Copyright 2026 ACSONE SA/NV
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import logging
from datetime import datetime, timedelta, timezone

from odoo import api, fields, models

_logger = logging.getLogger(__name__)

FULFILLMENT_STATUSES = [
    ("CANDIDATE", "Candidate"),
    ("FIXED", "Fixed"),
    ("ACCEPTED", "Accepted"),
    ("REFUSED", "Refused"),
    ("REFUSED_BY_CUSTOMER", "Refused by Customer"),
    ("STARTED", "Started"),
    ("FINISHED", "Finished"),
    ("CANCELLED", "Canceled"),
    ("PAUSED", "Paused"),
    ("RESUMED", "Resumed"),
    ("UNKNOWN", "Unknown"),
    ("TO_BE_PLANNED", "To Be Planned"),
]


# Without the simulation, a visit is matched to an operational order of the
# same stop planned around the same time
FULFILLMENT_MATCHING_WINDOW = timedelta(hours=12)


def _epoch_ms_to_datetime(value):
    if not value:
        return False
    # Odoo datetimes are naive UTC and have no microseconds
    return datetime.fromtimestamp(value // 1000, tz=timezone.utc).replace(tzinfo=None)


class ToursolverVisit(models.Model):
    """A visit of a TourSolver tour (TSPlanned with stopType 0).

    A visit corresponds to an order sent to TourSolver: the pickings of a
    partner for a given operation type (delivery or pickup).
    """

    _name = "toursolver.visit"
    _description = "TourSolver Visit"
    _order = "tour_id, sequence, id"
    _rec_name = "stop_id"

    tour_id = fields.Many2one(
        comodel_name="toursolver.tour",
        required=True,
        readonly=True,
        index=True,
        ondelete="cascade",
    )
    simulation_id = fields.Many2one(
        comodel_name="toursolver.simulation",
        related="tour_id.simulation_id",
        store=True,
        index=True,
    )
    stop_id = fields.Char(
        required=True,
        readonly=True,
        help="Identifier of the order in TourSolver (stopId).",
    )
    sequence = fields.Integer(
        readonly=True, help="Rank of the visit into the tour, starting at 1."
    )
    stop_position = fields.Integer(readonly=True)
    partner_id = fields.Many2one(comodel_name="res.partner", readonly=True)
    operation_type = fields.Selection(
        selection=[("delivery", "Delivery"), ("pickup", "Pickup")],
        readonly=True,
    )
    picking_ids = fields.Many2many(
        comodel_name="stock.picking",
        relation="toursolver_visit_stock_picking_rel",
        column1="visit_id",
        column2="picking_id",
        string="Pickings",
        readonly=True,
    )
    planned_datetime = fields.Datetime(readonly=True)
    stop_duration = fields.Float(readonly=True, help="Time spent at the stop (hours)")
    stop_status = fields.Integer(
        readonly=True,
        help="Status of the stop computed by TourSolver (on time, late, ...)",
    )

    # Fulfillment (operational planning)
    fulfillment_status = fields.Selection(
        selection=FULFILLMENT_STATUSES,
        readonly=True,
        copy=False,
        help="Status of the visit in the operational planning (mobile app).",
    )
    fulfillment_operational_id = fields.Char(
        string="Mobile User",
        readonly=True,
        copy=False,
        help="Login of the mobile user executing the visit.",
    )
    fulfillment_update_date = fields.Datetime(
        readonly=True, copy=False, help="Date of the last fulfillment update."
    )
    achievement_start = fields.Datetime(readonly=True, copy=False)
    achievement_end = fields.Datetime(readonly=True, copy=False)
    achievement_comment = fields.Text(readonly=True, copy=False)

    _sql_constraints = [
        (
            "stop_uniq",
            "unique(simulation_id, stop_id)",
            "A stop can only be visited once in a simulation.",
        )
    ]

    @api.model
    def _update_fulfillment(self, backend, operational_orders):
        """Update the visits from ``OperationalOrder`` records.

        The operational orders are read from the ``fulfillment`` service or
        pushed through a webhook. Return the updated visits.
        """
        updated = self.browse()
        for operational_order in operational_orders:
            visit = self._find_visit(backend, operational_order)
            if not visit:
                _logger.debug(
                    "No visit found for operational order %s",
                    operational_order.get("id"),
                )
                continue
            vals = visit._prepare_fulfillment_vals(operational_order)
            if (
                visit.fulfillment_update_date
                and vals["fulfillment_update_date"] < visit.fulfillment_update_date
            ):
                # Webhook events and the polled fulfillment can be received
                # in any order: never go back to an older status.
                continue
            visit.write(vals)
            updated |= visit
        updated._on_fulfillment_updated()
        return updated

    @api.model
    def _find_visit(self, backend, operational_order):
        """Return the visit of an ``OperationalOrder``.

        The id of the order identifies the partner and the operation of the
        visit (see ``toursolver.task._get_order_id``), the simulation tells
        which planning it belongs to. A simulation unknown by Odoo (e.g.
        optimized again into the TourSolver UI before being exported) falls
        back on the visit of the order planned around the same time.
        """
        stop_id = (operational_order.get("order") or {}).get("id")
        if not stop_id:
            return self.browse()
        domain = [
            ("simulation_id.backend_id", "=", backend.id),
            ("stop_id", "=", stop_id),
        ]
        simulation_ref = operational_order.get("simulationId")
        if simulation_ref:
            visit = self.search(
                domain + [("simulation_id.toursolver_id", "=", simulation_ref)],
                limit=1,
            )
            if visit:
                return visit
        planned = _epoch_ms_to_datetime(operational_order.get("start"))
        if not planned:
            return self.browse()
        return self.search(
            domain
            + [
                ("planned_datetime", ">=", planned - FULFILLMENT_MATCHING_WINDOW),
                ("planned_datetime", "<=", planned + FULFILLMENT_MATCHING_WINDOW),
            ],
            order="id desc",
            limit=1,
        )

    def _prepare_fulfillment_vals(self, operational_order):
        self.ensure_one()
        status = operational_order.get("status")
        if status not in dict(FULFILLMENT_STATUSES):
            status = "UNKNOWN"
        return {
            "fulfillment_status": status,
            "fulfillment_operational_id": operational_order.get(
                "operationalResourceId"
            ),
            "fulfillment_update_date": _epoch_ms_to_datetime(
                operational_order.get("lastSynchroStatusChange")
            )
            or fields.Datetime.now(),
            "achievement_start": _epoch_ms_to_datetime(
                operational_order.get("achievementStart")
            ),
            "achievement_end": _epoch_ms_to_datetime(
                operational_order.get("achievementEnd")
            ),
            "achievement_comment": operational_order.get("achievementComment"),
        }

    def _on_fulfillment_updated(self):
        """Hook called when the fulfillment of visits has been updated.

        Nothing is done on the pickings by default: the way a finished (or
        refused) visit must be reflected on the pickings is project specific.
        """
