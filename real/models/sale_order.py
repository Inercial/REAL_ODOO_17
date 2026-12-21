# Copyright 2020, Jarsa Sistemas, S.A. de C.V.
# License LGPL-3.0 or later (http://www.gnu.org/licenses/lgpl.html).


from datetime import datetime
import numpy as np
import pytz
from markupsafe import Markup, escape

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_compare

SALE_ORDER_STATE = [
    ("check", "Inquiry"),
    ("draft", "Quotation"),
    ("sent", "Quotation Sent"),
    ("sale", "Sales Order"),
    ("cancel", "Cancelled"),
]


class SaleOrder(models.Model):
    _inherit = "sale.order"

    note = fields.Html(
        string="Terms and conditions",
        compute='_compute_note',
        store=True, readonly=False, precompute=True, copy=False)
    commitment_date_real = fields.Datetime(string="Commitment Date", copy=False)
    po_name = fields.Text()
    comment_marketing = fields.Text()
    can_modify_invoice = fields.Boolean(compute="_compute_can_modify_invoice")
    can_modify_quotation_date = fields.Boolean(compute="_compute_can_modify_quotation_date")
    can_modify_pricelist = fields.Boolean(compute="_compute_can_modify_pricelist")
    child_tag_ids = fields.Many2many(related="partner_id.child_tag_ids")
    analytic_account_id = fields.Many2one(copy=True)
    order_signal = fields.Selection(
        [("on_time", "on time"), ("due_soon", "due soon"), ("overdue", "overdue")], compute="_compute_order_signal"
    )
    out_pending = fields.Selection(
        [
            ("avail", "available"),
            ("not_avail", "not available"),
        ],
        compute="_compute_out_pending",
    )

    x_studio_ciudad_de_entrega = fields.Char(related="partner_shipping_id.city", string="Ciudad de entrega")
    x_studio_zona = fields.Selection(related="partner_shipping_id.x_studio_zona", string="Zona")
    x_studio_text_field_v3Z0L = fields.Text(string="Celular fletero")
    x_studio_estatus_embarques = fields.Selection(
        [
            ("1. En espera de producto", "1. En espera de producto"),
            ("2. Programando flete", "2. Programando flete"),
            ("3. Flete programado", "3. Flete programado"),
            ("4. Ya llegó el camión", "4. Ya llegó el camión"),
        ],
        string="Estatus embarque",
    )
    x_studio_indicaciones_especiales = fields.Text(
        related="partner_shipping_id.special_info", string="Indicaciones especiales"
    )
    x_studio_related_field_zMLGz = fields.Char(related="partner_shipping_id.city", string="Ciudad Entrega")
    x_studio_zona_1 = fields.Selection(related="partner_shipping_id.x_studio_zona", string="Zona 1")
    x_studio_special_info_client = fields.Text(related="partner_shipping_id.special_info", string="Special info")

    def _domain_way_of_shipment(self):
        category = self.env.ref("real.res_partner_category_supplier_freight", False)
        category_id = False

        if category:
            category_id = category.id

        return [("category_id", "=", category_id)]

    way_of_shipment_id = fields.Many2one(
        "res.partner", domain=lambda self: self._domain_way_of_shipment(), tracking=True
    )
    way_shipment_type_id = fields.Many2one(related="partner_id.way_shipment_type_id")
    total_volume = fields.Float("Total volume", readonly=True, compute="_compute_total_volume")
    state = fields.Selection(
        string="Status",
        readonly=True,
        copy=False,
        index=True,
        tracking=3,
        selection_add=[("check", "Inquiry"), ("draft", "Quotation")],
        default="check",
        ondelete={"check": "set default"},
    )

    def action_open_reward_wizard(self):
        self.ensure_one()
        self._update_programs_and_rewards()
        if len(self._get_claimable_rewards()) >= 1:
            return self.env["ir.actions.actions"]._for_xml_id("sale_loyalty.sale_loyalty_reward_wizard_action")
        return super().action_open_reward_wizard()

    def order_limit_check(self):
        if (limits := self.env["res.config.settings"].sudo().sale_order_get_limit_values()) and\
            not self.partner_id.sale_order_limit_exeption:
            min_import = limits["import_limit"]
            min_tons = limits["tons_limit"]
            if self.amount_total < min_import or self.total_tons_display < min_tons:
                if not bool(self.env["sale.order"].search([
                    ("partner_id", "=", self.partner_id.id),
                    ("state", "=", "sale"),
                    ("id", "!=", self.id),
                    ("amount_total", ">=", min_import),
                    ("total_tons_display", ">=", min_tons),
                ], limit=1)):
                    raise UserError(
                            "This order does not satisfy the minimum requirements, and no active "
                            "previous order currently fulfills these conditions.\n"
                            f"• Minimum amount: ${min_import:,.2f}\n"
                            f"• Minimum tonnage: {min_tons:,.2f}"
                        )

    def confirm_quote(self):
        self.order_limit_check()
        self._update_programs_and_rewards()
        if len(self._get_claimable_rewards()) >= 1:
            return {
                "name": "Promociones disponibles",
                "type": "ir.actions.act_window",
                "res_model": "generic.message.wizard",
                "view_mode": "form",
                "target": "new",
                "context": {
                    "default_message": "<p>Este pedido tiene promociones disponibles.<br />¿Deseas continuar con la confirmación?</p>",
                    "default_show_continue": True,
                    "default_target_model": self._name,
                    "default_target_res_id": self.id,
                },
            }
        return self.action_continue_after_message()

    def action_continue_after_message(self):
        self.ensure_one()
        if self.state == "check":
            self.write({"state": "draft"})
        return {"type": "ir.actions.act_window_close"}

    def _prepare_invoice(self):
        """Pricelist_id is set on invoice."""
        self.ensure_one()
        val = super()._prepare_invoice()

        if self.way_of_shipment_id:
            val.update({"way_of_shipment_id": self.way_of_shipment_id.id})

        return val

    @api.depends("partner_id", "company_id", "partner_shipping_id")
    def _compute_pricelist_id(self):
        for order in self:
            if order.state != "draft":
                continue
            if not order.partner_shipping_id:
                order.pricelist_id = False
                continue
            order = order.with_company(order.company_id)
            order.pricelist_id = order.partner_shipping_id.property_product_pricelist

    @api.onchange("partner_id")
    def _real_onchange_partner_id(self):
        """Use native method, because we need to execute first that method to
        change pricelist and then compute the price in every line.
        Force user to select the desired shipping partner.
        """
        self.partner_shipping_id = False
        self.analytic_account_id = self.user_id.default_analytic_account_id

    @api.onchange("partner_shipping_id")
    def _onchange_partner_shipping_id(self):
        res = super()._onchange_partner_shipping_id()

        if self.partner_shipping_id:
            self.update(
                {
                    "pricelist_id": (self.partner_shipping_id.property_product_pricelist),
                    "way_of_shipment_id": (self.partner_shipping_id.way_of_shipment_id),
                    "user_id": self.partner_shipping_id.user_id,
                    "analytic_account_id": (self.partner_shipping_id.user_id.default_analytic_account_id),
                }
            )

        return res

    @api.constrains("pricelist_id", "partner_shipping_id")
    def _check_prices_of_pricelist(self):
        for rec in self:
            rec.action_update_prices()

    @api.model_create_multi
    def create(self, vals_list):
        if self.env.user.has_group("real.res_groups_extra_permissions_sale_order_readonly"):
            raise UserError(_("Your not allowed to create quotations"))

        res = super().create(vals_list)
        for order in res:
            order.validate_no_empty_order()
            order.validate_payment_term_edit()
            order.validate_partner_shipping_id_pricelist()

        return res

    def write(self, vals):
        for rec in self:
            rec.message_post(
                body=Markup(
                    f'{rec.x_studio_estatus_embarques} <i class="fa fa-long-arrow-right mx-1 text-600" title="Cambiado"></i> <b>{vals.get("x_studio_estatus_embarques")}</b>'
                )
            )

            if rec.create_date != rec.write_date and not self.env.user.has_group(
                "real.res_groups_can_modify_sale_order_after_creation"
            ):
                raise UserError(_("You are not allowed to edit a Sale Order."))

            # Indented the next lines to fix the expected singleton error.
            # Fixed the bug so that a seller cannot modify fields that are not allowed for his role.
            allowed_fields = ["note", "state", "message_main_attachment_id", "access_token"]
            seller_block = any(val not in allowed_fields for val in vals)

            if (
                rec.state != "check"
                and self.env.ref("real.res_users_role_seller") in self.env.user.groups_id.role_id
                and seller_block
            ):
                raise UserError(_("You cannot edit this quotation."))

        res = super().write(vals)
        self.validate_no_empty_order()
        self.validate_payment_term_edit()
        self.validate_partner_shipping_id_pricelist()

        # Update way of shipment in all pickings related to the order
        for rec in self:
            if "way_of_shipment_id" in vals and rec.delivery_count > 0:
                pickings = rec.picking_ids
                pickings.write({"way_of_shipment_id": vals["way_of_shipment_id"]})

        return res

    def validate_partner_shipping_id_pricelist(self):
        for rec in self:
            if self.env.user.has_group("real.res_groups_can_confirm_sales_with_different_pricelist"):
                continue

            if rec.pricelist_id != rec.partner_shipping_id.property_product_pricelist:
                raise UserError(_("The pricelist cannot be different from the shipping address."))

    def validate_no_empty_order(self):
        for rec in self:
            if not rec.order_line:
                raise UserError(_("You cannot save quotes without lines."))

    def _compute_can_modify_invoice(self):
        self.can_modify_invoice = self.env.user.has_group("real.res_groups_can_access_partner_invoice_id")

    def _compute_can_modify_quotation_date(self):
        self.can_modify_quotation_date = self.env.user.has_group("real.res_groups_can_access_date_order")

    def _compute_can_modify_pricelist(self):
        self.can_modify_pricelist = self.env.user.has_group("real.res_groups_can_access_pricelist_id")

    def validate_payment_term_edit(self):
        for rec in self:
            if self.env.user.has_group("real.res_groups_can_access_payment_term_id"):
                continue

            if rec.partner_id.property_payment_term_id != rec.payment_term_id:
                raise UserError(_("You are not allowed to change the payment term"))

    @api.depends("order_line.price_total")
    def _compute_total_volume(self):
        for order in self:
            total_volume = 0.0

            for line in order.order_line:
                total_volume += line.line_volume

            order.update({"total_volume": total_volume})

    @api.model
    def _compute_order_signal(self):
        tz = pytz.timezone(self.env.user.tz or "America/Mexico_City")
        now = datetime.now(tz)

        for rec in self:
            if not rec.date_order or (rec.picking_ids and not any(p.state not in ("done", "cancel") for p in rec.picking_ids)):
                rec.order_signal = False
                continue
            order_dt = rec.date_order.astimezone(tz)
            if order_dt >= now:
                rec.order_signal = "on_time"
                continue
            bus_days = np.busday_count(order_dt.date(), now.date())
            hours = (bus_days * 24.0) - (order_dt.hour + (order_dt.minute / 60.0)) + (now.hour + (now.minute / 60.0))
                              # Local                                                            # Foreign
            on_time, due_soon = (36, 52) if getattr(rec, "client_location", False) == "local" else (48, 72)
            rec.order_signal = "on_time" if hours <= on_time else ("due_soon" if hours < due_soon else "overdue")

    def _compute_out_pending(self):
        for rec in self:
            rec.out_pending = ""
            delivery = self.env["stock.picking"].search(
                [("sale_id", "=", rec.id), ("picking_type_id", "=", 2), ("state", "in", ("assigned", "waiting"))]
            )
            if delivery:
                rec.out_pending = "avail"

                for picking in delivery:
                    if any(
                        float_compare(
                            move.forecast_availability,
                            move.product_qty,
                            precision_rounding=move.product_id.uom_id.rounding,
                        )
                        == -1
                        or move.forecast_expected_date
                        for move in picking.move_ids
                    ):
                        rec.out_pending = "not_avail"
                        break

    def action_draft(self):
        self.x_studio_estatus_embarques = "1. En espera de producto"
        return super().action_draft()


class SaleOrderLine(models.Model):
    _inherit = "sale.order.line"

    can_modify_price_unit = fields.Boolean(compute="_compute_can_modify_price_unit")
    can_modify_tax_id = fields.Boolean(compute="_compute_can_modify_tax_id")
    can_modify_customer_lead = fields.Boolean(compute="_compute_can_modify_customer_lead")
    can_modify_line_description = fields.Boolean(compute="_compute_can_modify_line_description")
    line_volume = fields.Float("Volume", compute="_compute_line_volume")

    def _compute_can_modify_price_unit(self):
        self.can_modify_price_unit = self.env.user.has_group("real.res_groups_can_access_price_unit")

    def _compute_can_modify_tax_id(self):
        self.can_modify_tax_id = self.env.user.has_group("real.res_groups_can_access_tax_id")

    def _compute_can_modify_customer_lead(self):
        self.can_modify_customer_lead = self.env.user.has_group("real.res_groups_can_modify_customer_lead")

    def _compute_can_modify_line_description(self):
        self.can_modify_line_description = self.env.user.has_group("real.res_groups_can_modify_line_description")

    def _prepare_invoice_line(self, **optional_values):
        res = super()._prepare_invoice_line(**optional_values)
        res["freight_cost"] = self.order_id.partner_shipping_id.freight_cost
        return res

    @api.depends("product_uom_qty")
    def _compute_line_volume(self):
        for rec in self:
            rec.line_volume = (rec.product_uom_qty * rec.product_id.volume) / 1000

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        for order in lines.mapped("order_id"):
            relevant_lines = lines.filtered(lambda line: line.order_id == order)
            items_html = "".join(
                [
                    ("<li>Producto: <b>{}</b> - Cantidad: <b>{}</b></li>").format(
                        escape(line.product_id.display_name),
                        escape(line.product_uom_qty),
                    )
                    for line in relevant_lines
                ]
            )
            body = Markup(
                "<b>Notificación de sistema:</b> Registro de nuevos artículos en el pedido:<ul>{}</ul>"
            ).format(Markup(items_html))
            order.message_post(body=body)
        return lines

    def write(self, vals):
        if "product_uom_qty" in vals:
            previous_qty = {line.id: line.product_uom_qty for line in self}
            res = super().write(vals)
            orders_to_notify = self.mapped("order_id")
            for order in orders_to_notify:
                lines_in_order = self.filtered(lambda line: line.order_id == order)
                changes_list = []
                for line in lines_in_order:
                    old_val = previous_qty.get(line.id)
                    new_val = vals.get("product_uom_qty")
                    if old_val != new_val:
                        changes_list.append(
                            ("<li>Producto: <b>{}</b> - Anterior: <b>{}</b> | Nuevo: <b>{}</b></li>").format(
                                escape(line.product_id.display_name),
                                escape(old_val),
                                escape(new_val),
                            )
                        )
                if changes_list:
                    body = Markup(
                        "<b>Ajuste de pedido:</b> Se han modificado las cantidades en las siguientes líneas:<ul>{}</ul>"
                    ).format(Markup("".join(changes_list)))
                    order.message_post(body=body)
            return res
        return super().write(vals)

    def unlink(self):
        logs_by_order = {}
        for line in self:
            if line.order_id:
                if line.order_id not in logs_by_order:
                    logs_by_order[line.order_id] = ""
                logs_by_order[line.order_id] += ("<li>Producto: <b>{}</b> - Cantidad removida: <b>{}</b></li>").format(
                    escape(line.product_id.display_name),
                    escape(line.product_uom_qty),
                )
        for order, items_html in logs_by_order.items():
            body = Markup(
                "<b>Registro de eliminación:</b> Se han removido los siguientes artículos del pedido:<ul>{}</ul>"
            ).format(Markup(items_html))
            order.message_post(body=body)
        return super().unlink()
