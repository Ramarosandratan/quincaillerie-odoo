"""Mise en place d'une société : devise, magasins, journaux et caisses.

Chaque étape recherche l'existant avant de créer : la relancer ne crée rien en
double. Rien n'est supprimé.
"""
from odoo import Command, models

QUINC_SHOPS = [("Magasin 1", "MAG1"), ("Magasin 2", "MAG2")]
QUINC_CASH_METHOD = "Espèces"
# Moyens de paiement non liquides, communs aux caisses : un journal de banque et
# un moyen de paiement chacun. Pas de crédit client à la caisse.
QUINC_BANK_METHODS = ["MVola", "Orange Money", "Airtel Money", "Chèque"]


class ResCompany(models.Model):
    _inherit = "res.company"

    def _quinc_setup_shops(self):
        self.ensure_one()
        # Noms enregistrés et recherchés sans traduction, quelle que soit la
        # langue de l'utilisateur qui relance la mise en place.
        company = self.with_company(self).with_context(lang="en_US")
        # Le plan comptable d'abord : son chargement impose sa propre devise.
        company._quinc_setup_chart()
        company._quinc_setup_currency()
        warehouses = company._quinc_setup_warehouses()
        journals = company._quinc_setup_journals()
        company._quinc_setup_pos(warehouses, journals)
        company._quinc_setup_valorisation()
        company._quinc_setup_reassort()

    def _quinc_setup_chart(self):
        """Charge le plan générique d'Odoo si la société n'en a aucun.

        Ses taxes (15 %, États-Unis) sont archivées : elles s'ajouteraient aux
        prix en caisse. La TVA malgache sera paramétrée avec le PCG 2005.
        """
        if self.chart_template:
            return
        self.env["account.chart.template"].try_loading(
            "generic_coa", company=self, install_demo=False)
        self.write({"account_sale_tax_id": False, "account_purchase_tax_id": False})
        self.env["account.tax"].search([("company_id", "=", self.id)]).active = False

    def _quinc_setup_currency(self):
        """Ariary sans décimales, société établie à Madagascar."""
        currency = self.env.ref("base.MGA")
        if not currency.active or currency.rounding != 1.0:
            currency.write({"active": True, "rounding": 1.0})
        if self.currency_id != currency:
            self.currency_id = currency
        madagascar = self.env.ref("base.mg")
        if self.country_id != madagascar:
            self.country_id = madagascar
        if self.account_fiscal_country_id != madagascar:
            self.account_fiscal_country_id = madagascar

    def _quinc_setup_warehouses(self):
        """Retourne les entrepôts des magasins, dans l'ordre de QUINC_SHOPS.

        Chaque magasin est recherché par son code, puis par son nom. Seul
        l'entrepôt par défaut peut être renommé, pour le premier magasin :
        tout autre entrepôt reste intact.
        """
        Warehouse = self.env["stock.warehouse"].with_context(active_test=False)
        warehouses = Warehouse.browse()
        for index, (name, code) in enumerate(QUINC_SHOPS):
            warehouse = self._quinc_shop_warehouse(name, code)
            if not warehouse and index == 0:
                warehouse = self._quinc_default_warehouse()
                if warehouse:
                    warehouse.write({"name": name, "code": code})
                    # Odoo renumérote ses types d'opération, sauf celui de la caisse.
                    warehouse.pos_type_id.sequence_id.sudo().write(
                        warehouse._get_sequence_values(name, code)["pos_type_id"])
            if not warehouse:
                # En français s'il est installé : Odoo enregistre les noms des
                # types d'opération et des emplacements dans la langue du contexte.
                langue = self.env["res.lang"]._get_code("fr_FR") or "en_US"
                warehouse = Warehouse.with_context(lang=langue).create(
                    {"name": name, "code": code, "company_id": self.id}
                ).with_env(Warehouse.env)
            warehouses += warehouse
        return warehouses

    def _quinc_shop_warehouse(self, name, code):
        """L'entrepôt d'un magasin de la société, ou rien."""
        Warehouse = self.env["stock.warehouse"].with_context(active_test=False)
        return (
            Warehouse.search([("company_id", "=", self.id), ("code", "=", code)])
            or Warehouse.search([("company_id", "=", self.id), ("name", "=", name)]))

    def _quinc_default_warehouse(self):
        """L'entrepôt actif qu'Odoo a créé pour la société, s'il existe encore
        et n'est pas déjà un magasin.
        """
        # Société principale : identifiant externe. Autres sociétés : Odoo
        # donne à l'entrepôt le nom de la société et ses 5 premiers caractères.
        warehouse = self.env.ref("stock.warehouse0", raise_if_not_found=False)
        if not warehouse or warehouse.company_id != self:
            warehouse = self.env["stock.warehouse"].search(
                [("company_id", "=", self.id), ("name", "=", self.name),
                 ("code", "=", self.name[:5])])
        names, codes = zip(*QUINC_SHOPS)
        return warehouse.filtered(
            lambda w: w.active and w.name not in names and w.code not in codes)

    def _quinc_setup_journals(self):
        """Retourne les journaux de caisse et de banque, indexés par nom."""
        wanted = [(f"{QUINC_CASH_METHOD} {name}", "cash") for name, _code in QUINC_SHOPS]
        wanted += [(name, "bank") for name in QUINC_BANK_METHODS]
        Journal = self.env["account.journal"].with_context(active_test=False)
        journals = {}
        for name, journal_type in wanted:
            journals[name] = Journal.search(
                [("company_id", "=", self.id), ("type", "=", journal_type), ("name", "=", name)],
                limit=1,
            ) or Journal.create(
                {"name": name, "type": journal_type, "company_id": self.id})
        return journals

    def _quinc_payment_method(self, name, journal):
        Method = self.env["pos.payment.method"].with_context(active_test=False)
        return Method.search(
            [("company_id", "=", self.id), ("journal_id", "=", journal.id), ("name", "=", name)],
            limit=1,
        ) or Method.create(
            {"name": name, "journal_id": journal.id, "company_id": self.id})

    def _quinc_setup_pos(self, warehouses, journals):
        """Une caisse par magasin. Une caisse existante n'est pas modifiée."""
        bank_methods = self.env["pos.payment.method"].browse()
        for name in QUINC_BANK_METHODS:
            bank_methods += self._quinc_payment_method(name, journals[name])
        Config = self.env["pos.config"].with_context(active_test=False)
        for (shop, _code), warehouse in zip(QUINC_SHOPS, warehouses):
            name = f"Caisse {shop}"
            if Config.search_count([("company_id", "=", self.id), ("name", "=", name)], limit=1):
                continue
            # Une méthode « Espèces » par caisse : Odoo interdit de la partager.
            cash_method = self._quinc_payment_method(
                QUINC_CASH_METHOD, journals[f"{QUINC_CASH_METHOD} {shop}"])
            Config.create({
                "name": name,
                "company_id": self.id,
                "picking_type_id": warehouse.pos_type_id.id,
                "payment_method_ids": [Command.set((cash_method + bank_methods).ids)],
            })

    def _quinc_setup_valorisation(self):
        """Coût moyen sur les familles d'articles du module, factures des
        fournisseurs contrôlées sur les quantités reçues.

        La valorisation reste manuelle : pas d'écriture comptable de stock avant
        le plan comptable malgache (étape 4).
        """
        self.ensure_one()
        reglages = {
            "property_cost_method": "average",
            "property_valuation": "manual_periodic",
        }
        donnees = self.env["ir.model.data"].sudo().search(
            [("module", "=", "quincaillerie"), ("model", "=", "product.category")])
        categories = self.env["product.category"].with_company(self).browse(
            donnees.mapped("res_id")).exists()
        for categorie in categories:
            # Seulement ce qui change : Odoo revalorise le stock à chaque écriture.
            ecarts = {champ: valeur for champ, valeur in reglages.items()
                      if categorie[champ] != valeur}
            if ecarts:
                categorie.write(ecarts)
        # « Quantités reçues » est déjà le choix d'Odoo pour les marchandises tant
        # qu'aucune valeur par défaut n'est enregistrée ; en poser une d'office
        # l'imposerait aussi aux services. On ne corrige donc qu'un choix contraire.
        defaut = self.env["product.template"].default_get(["purchase_method"])
        if defaut.get("purchase_method", "receive") != "receive":
            self.env["ir.default"].set("product.template", "purchase_method", "receive")

    def _quinc_setup_reassort(self):
        """Chaque magasin peut être réapprovisionné par l'autre, par les routes
        standard d'Odoo : elles passent par l'emplacement de transit."""
        self.ensure_one()
        langue = self.env["res.lang"]._get_code("fr_FR") or "en_US"
        societe = self.with_company(self).with_context(lang=langue)
        magasins = self.env["stock.warehouse"].browse()
        for nom, code in QUINC_SHOPS:
            magasins += societe._quinc_shop_warehouse(nom, code).filtered("active")
        for magasin in magasins:
            manquants = magasins - magasin - magasin.resupply_wh_ids
            if manquants:
                magasin.write({"resupply_wh_ids": [Command.link(m.id) for m in manquants]})
        # Une expédition annulée par le magasin qui donne annule la réception
        # attendue : sinon celle-ci prendrait la marchandise d'un autre transfert.
        envois = magasins.resupply_route_ids.rule_ids.filtered(
            lambda r: r.location_dest_id.usage == "transit" and not r.propagate_cancel)
        if envois:
            envois.propagate_cancel = True
        if langue == "fr_FR":
            magasins._quinc_nomme_routes()
