# Copyright 2026 ACSONE SA/NV
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import logging

from odoo.upgrade import util

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version or not util.table_exists(cr, "shipment_advice_legacy_move_plan"):
        return
    _logger.info("Migrating move plans into shipment_advice_plan")
    util.explode_execute(
        cr,
        """
        INSERT INTO shipment_advice_plan (
            shipment_advice_id,
            move_id,
            create_uid,
            create_date,
            write_uid,
            write_date
        )
        SELECT DISTINCT
            legacy.shipment_advice_id,
            legacy.move_id,
            1,
            NOW() AT TIME ZONE 'UTC',
            1,
            NOW() AT TIME ZONE 'UTC'
          FROM shipment_advice_legacy_move_plan legacy
          JOIN shipment_advice sa ON sa.id = legacy.shipment_advice_id
          JOIN stock_move sm ON sm.id = legacy.move_id
          WHERE {parallel_filter}
        ON CONFLICT (shipment_advice_id, move_id) DO NOTHING
        """,
        table="shipment_advice",
        alias="sa",
        bucket_size=100,
    )
    cr.execute("DROP TABLE shipment_advice_legacy_move_plan")
