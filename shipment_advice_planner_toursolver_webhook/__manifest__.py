# Copyright 2026 ACSONE SA/NV
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

{
    "name": "Shipment Advice Planner - Toursolver Webhook Integration",
    "summary": "Receive TourSolver results and fulfillment updates by webhook",
    "version": "16.0.1.0.0",
    "category": "Logistics",
    "license": "AGPL-3",
    "author": "ACSONE SA/NV,Odoo Community Association (OCA)",
    "website": "https://github.com/OCA/stock-logistics-transport",
    "depends": [
        "shipment_advice_planner_toursolver",
        "queue_job",
    ],
    "data": [
        "security/ir.model.access.csv",
        "data/queue_job_data.xml",
        "views/toursolver_webhook_event.xml",
        "views/toursolver_backend.xml",
    ],
    "installable": True,
    "maintainers": ["lmignon"],
}
