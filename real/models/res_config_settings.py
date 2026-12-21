from odoo import api, fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    sale_order_order_limit = fields.Boolean(config_parameter="sale_order.sale_order_order_limit")
    sale_order_import_limit = fields.Float(config_parameter="sale_order.sale_order_import_limit")
    sale_order_tons_limit = fields.Float(config_parameter="sale_order.sale_order_tons_limit")

    @api.model
    def sale_order_get_limit_values(self):
        params = self.env["ir.config_parameter"].sudo()
        if params.get_param("sale_order.sale_order_order_limit") != False:
            return {
                "import_limit": float(params.get_param("sale_order.sale_order_import_limit") or 0.0),
                "tons_limit": float(params.get_param("sale_order.sale_order_tons_limit") or 0.0),
            }
        return False