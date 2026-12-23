# Copyright 2021, Jarsa Sistemas, S.A. de C.V.
# License LGPL-3.0 or later (http://www.gnu.org/licenses/lgpl.html).

from odoo import api, fields, models


class StockRequest(models.Model):
    _inherit = "stock.request"

    def message_post(self, **kwargs):
        return False if self.env.context.get("skip_stock_request_message") else super().message_post(**kwargs)


class StockRequestOrder(models.Model):
    _inherit = "stock.request.order"

    picking_tons = fields.Float(compute="_compute_picking_tons")

    def _compute_picking_tons(self):
        """ Se hardcordearon los id 12 y 23 para no depender de los nombres de los campos de
        tipo de picking ya que estos pueden cambiar y afectar el calculo de toneladas.
        12 = Muestras
        23 = Devoluciones
        """
        for order in self:
            tons = {12: 0.0, 23: 0.0}
            for picking in order.picking_ids:
                picking_type_id = picking.picking_type_id.id
                if picking_type_id in tons:
                    tons[picking_type_id] += picking.tons_display
            order.picking_tons = tons[12] - tons[23]

    def _domain_way_of_shipment(self):
        category = self.env.ref("real.res_partner_category_supplier_freight", False)
        category_id = False
        if category:
            category_id = category.id
        return [("category_id", "=", category_id)]

    way_of_shipment_id = fields.Many2one(
        "res.partner",
        domain=lambda self: self._domain_way_of_shipment(),
        tracking=True,
    )
    way_shipment_type_id = fields.Many2one(related="partner_id.way_shipment_type_id")
    child_tag_ids = fields.Many2many(related="partner_id.child_tag_ids")
    partner_shipping_id = fields.Many2one(
        "res.partner",
        string="Delivery Address",
        readonly=True,
        domain=["|", ("company_id", "=", False), ("company_id", "=", "company_id")],
    )
    child_tag_required = fields.Boolean(default=True)
    x_studio_descripcin_1 = fields.Char(string="Descripción")

    @api.onchange("partner_id")
    def onchange_partner_id(self):
        """Use native method, because we need to execute first that method to
        change pricelist and then compute the price in every line.
        """
        self.way_of_shipment_id = self.partner_id.way_of_shipment_id

        if self.partner_id.child_tag_ids:
            self.child_tag_required = True

        if not self.partner_id.child_tag_ids:
            self.partner_shipping_id = False
            self.child_tag_required = False

    def action_confirm(self):
        res = super().action_confirm()
        partner_id = 0
        if self.picking_ids:
            if self.partner_shipping_id:
                partner_id = self.partner_shipping_id.id
            else:
                partner_id = self.partner_id.id

            self.picking_ids.write(
                {
                    "partner_id": partner_id,
                    "note": self.x_studio_descripcin_1 or "",
                }
            )
        return res
