# Copyright (C) 2018 - TODAY, Open Source Integrators
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

from odoo import api, fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    # Groups

    group_tms_team = fields.Boolean(
        string="Manage Teams", implied_group="tms.group_tms_team"
    )
    group_tms_crew = fields.Boolean(
        string="Manage Crews", implied_group="tms.group_tms_crew"
    )
    group_tms_driver_license = fields.Boolean(
        string="Manage Driver License", implied_group="tms.group_tms_driver_license"
    )

    group_tms_vehicle_insurance = fields.Boolean(
        string="Manage Vehicle Insurance",
        implied_group="tms.group_tms_vehicle_insurance",
    )

    group_tms_route = fields.Boolean(
        string="Manage Routes", implied_group="tms.group_tms_route"
    )

    group_tms_route_stop = fields.Boolean(
        string="Manage Route Stops", implied_group="tms.group_tms_route_stop"
    )

    group_tms_uom = fields.Boolean(
        string="TMS Units of Measure", implied_group="uom.group_uom"
    )
    group_tms_road_user = fields.Boolean(
        string="Enable Road & Trucking Operations",
        group="base.group_user",
        implied_group="tms.group_tms_road_user",
    )
    group_tms_air_user = fields.Boolean(
        string="Enable Air Freight Operations",
        group="base.group_user",
        implied_group="tms.group_tms_air_user",
    )
    group_tms_water_user = fields.Boolean(
        string="Enable Ocean Freight Operations",
        group="base.group_user",
        implied_group="tms.group_tms_water_user",
    )
    group_tms_rail_user = fields.Boolean(
        string="Enable Rail Freight Operations",
        group="base.group_user",
        implied_group="tms.group_tms_rail_user",
    )

    # Custom Fields

    driver_license_security_days = fields.Integer(
        required=True,
        string="Driver license security days",
        config_parameter="tms.default_driver_license_security_days",
    )

    vehicle_insurance_security_days = fields.Integer(
        required=True,
        string="Vehicle Insurance security days",
        config_parameter="tms.default_vehicle_insurance_security_days",
    )

    @api.model
    def _uom_hierarchy_domain(self, xmlid):
        uom = self.env.ref(xmlid)
        return ["|", ("id", "=", uom.id), ("relative_uom_id", "child_of", uom.id)]

    @api.model
    def _length_domain(self):
        return self._uom_hierarchy_domain("uom.product_uom_meter")

    @api.model
    def _weight_domain(self):
        return self._uom_hierarchy_domain("uom.product_uom_kgm")

    @api.model
    def _speed_domain(self):
        return self._uom_hierarchy_domain("tms.uom_kmh")

    @api.model
    def _time_domain(self):
        return self._uom_hierarchy_domain("uom.product_uom_hour")

    @api.model
    def _volume_domain(self):
        return self._uom_hierarchy_domain("uom.product_uom_milliliter")

    @api.model
    def _pressure_domain(self):
        return self._uom_hierarchy_domain("tms.uom_kg_per_m2")

    @api.model
    def _configured_uom(self, parameter, fallback_xmlid):
        raw = self.env["ir.config_parameter"].sudo().get_param(parameter)
        if raw:
            uom = self.env["uom.uom"].browse(int(raw)).exists()
            if uom:
                return uom
        return self.env.ref(fallback_xmlid, raise_if_not_found=False)

    tms_length_uom = fields.Many2one(
        "uom.uom",
        domain=lambda self: self._length_domain(),
        default_model="res.config.settings",
        config_parameter="tms.default_length_uom",
        default=lambda self: self.env.ref("uom.product_uom_meter").id,
    )

    tms_distance_uom = fields.Many2one(
        "uom.uom",
        domain=lambda self: self._length_domain(),
        default_model="res.config.settings",
        config_parameter="tms.default_distance_uom",
        default=lambda self: self.env.ref("uom.product_uom_km").id,
    )

    tms_weight_uom = fields.Many2one(
        "uom.uom",
        domain=lambda self: self._weight_domain(),
        default_model="res.config.settings",
        config_parameter="tms.default_weight_uom",
        default=lambda self: self.env.ref("uom.product_uom_kgm").id,
    )

    tms_volume_uom = fields.Many2one(
        "uom.uom",
        domain=lambda self: self._volume_domain(),
        default_model="res.config.settings",
        config_parameter="tms.default_volume_uom",
        default=lambda self: self.env.ref("uom.product_uom_cubic_meter").id,
    )

    tms_speed_uom = fields.Many2one(
        "uom.uom",
        domain=lambda self: self._speed_domain(),
        default_model="res.config.settings",
        config_parameter="tms.default_speed_uom",
        default=lambda self: self.env.ref("tms.uom_kmh").id,
    )

    tms_time_uom = fields.Many2one(
        "uom.uom",
        domain=lambda self: self._time_domain(),
        default_model="res.config.settings",
        config_parameter="tms.default_time_uom",
        default=lambda self: self.env.ref("uom.product_uom_hour").id,
    )

    # Modules
    module_tms_purchase = fields.Boolean(string="Manage trip purchases")
    module_tms_sale = fields.Boolean(string="Manage trip sales")
    module_tms_account = fields.Boolean(string="Manage trip invoicing")
    module_tms_account_asset = fields.Boolean(
        string="Manage vehicle as accounting assets"
    )
    module_tms_expense = fields.Boolean(string="Manage trip expenses")
    module_tms_document = fields.Boolean(string="Manage documents")
    module_tms_map = fields.Boolean(string="Interactive map")
    module_tms_portal = fields.Boolean(string="External drivers on the portal")
    module_tms_routing = fields.Boolean(string="Compute route distance")
    module_tms_routing_ors = fields.Boolean(string="OpenRouteService")
    module_tms_telematics = fields.Boolean(string="Connect telematics")
    module_tms_telematics_geotab = fields.Boolean(string="Connect Geotab")
    module_tms_telematics_expense = fields.Boolean(
        string="Create fuel expenses from telematics"
    )
