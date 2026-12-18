# Copyright 2026 ACSONE SA/NV
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import logging

from odoo.upgrade import util

_logger = logging.getLogger(__name__)


def _archive_move_plans(cr):
    _logger.info("Archiving move plans into shipment_advice_legacy_move_plan")
    if util.table_exists(cr, "shipment_advice_legacy_move_plan"):
        return
    cr.execute(
        """
        CREATE TABLE shipment_advice_legacy_move_plan AS
        SELECT shipment_advice_id, id AS move_id
          FROM stock_move
         WHERE shipment_advice_id IS NOT NULL
        """
    )


def _init_planned_m2m(cr):
    # Create and fill the relation table of the new stored computed many2many
    # fields. Otherwise, the ORM creates it and marks every existing stock.move
    # (and shipment.advice) for recomputation, which takes ages on big databases.
    if util.table_exists(cr, "shipment_advice_stock_move_rel"):
        return
    _logger.info("Initializing planned many2many relation table")
    util.create_m2m(
        cr, "shipment_advice_stock_move_rel", "stock_move", "shipment_advice"
    )
    util.explode_execute(
        cr,
        """
        INSERT INTO shipment_advice_stock_move_rel (stock_move_id, shipment_advice_id)
        SELECT DISTINCT legacy.move_id, legacy.shipment_advice_id
          FROM shipment_advice_legacy_move_plan legacy
          JOIN shipment_advice sa ON sa.id = legacy.shipment_advice_id
        WHERE {parallel_filter}
        ON CONFLICT (stock_move_id, shipment_advice_id) DO NOTHING
        """,
        table="shipment_advice",
        alias="sa",
        bucket_size=100,
        logger=_logger,
    )


def migrate(cr, version):
    if not version:
        return
    if not util.column_exists(cr, "stock_move", "shipment_advice_id"):
        return
    _archive_move_plans(cr)
    _init_planned_m2m(cr)
