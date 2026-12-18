# Copyright 2026 ACSONE SA/NV
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
from odoo.upgrade import util


def migrate(cr, version):
    if not version or not util.table_exists(cr, "shipment_advice_legacy_move_plan"):
        return

    cr.execute(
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
        ON CONFLICT (shipment_advice_id, move_id) DO NOTHING
        """
    )
    cr.execute("DROP TABLE shipment_advice_legacy_move_plan")

    env = util.env(cr)
    plans = env["shipment.advice.plan"].search([])
    if plans:
        plans.shipment_advice_id._compute_planned_move_ids()
        moves = plans.move_id
        moves._compute_planned_shipment_advice_ids()
    env.flush_all()
