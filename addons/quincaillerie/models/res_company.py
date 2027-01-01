"""Mise en place d'une société : devise, magasins, journaux et caisses.

Chaque étape recherche l'existant avant de créer : la relancer ne crée rien en
double. Rien n'est supprimé.
"""
from odoo import Command, api, fields, models
from odoo.exceptions import AccessError, ValidationError

QUINC_SHOPS = [("Magasin 1", "MAG1"), ("Magasin 2", "MAG2")]
QUINC_CASH_METHOD = "Espèces"
# Moyens de paiement non liquides, communs aux caisses : un journal de banque et
# un moyen de paiement chacun. Pas de crédit client à la caisse.
QUINC_BANK_METHODS = ["MVola", "Orange Money", "Airtel Money", "Chèque"]
QUINC_REGLEMENTS = "Règlements clients"


QUINC_TARIF_PUBLIC = "Public"
QUINC_TARIF_PRO = "Professionnel"
QUINC_REMISE_PRO = 5
QUINC_REMISE_MAX = 10


class ResCompany(models.Model):
    _inherit = "res.company"

    quinc_remise_max_responsable = fields.Float(
        "Remise maximum du responsable (%)", default=QUINC_REMISE_MAX, required=True,
        help="Ce qu'un responsable de magasin peut accorder seul, sur un devis ou à la "
             "caisse, par rapport au tarif du client. Au-delà, il faut le propriétaire.")

    # Retrouvés par ces liens et non par leur nom, que le propriétaire peut changer.
    quinc_tarif_public_id = fields.Many2one("product.pricelist", string="Tarif public")
    quinc_tarif_pro_id = fields.Many2one("product.pricelist", string="Tarif professionnel")

    @api.constrains("quinc_remise_max_responsable")
    def _check_quinc_remise_max(self):
        if any(not 0 <= societe.quinc_remise_max_responsable <= 100 for societe in self):
            raise ValidationError(self.env._(
                "La remise maximum est un pourcentage, entre 0 et 100."))

    def _quinc_verifie_plafond(self, avant):
        """Seul le propriétaire change le plafond, qui borne le responsable. `avant` : le
        plafond de chaque société avant l'écriture."""
        # Importé ici : product.py a besoin de ce fichier-ci.
        from .product import _decide_seul
        if _decide_seul(self.env):
            return
        if any(societe.quinc_remise_max_responsable != avant.get(societe.id, QUINC_REMISE_MAX)
               for societe in self.sudo()):
            raise AccessError(self.env._(
                "Seul le propriétaire fixe la remise maximum du responsable."))

    def _quinc_change_plafond(self, valeur):
        """Le propriétaire n'a pas de droit d'écriture sur la fiche de la société : il n'en
        change que ce champ, et dans une société où il travaille."""
        from .product import _decide_seul
        self.ensure_one()
        if not _decide_seul(self.env) or self not in self.env.user.company_ids:
            raise AccessError(self.env._(
                "Seul le propriétaire fixe la remise maximum du responsable."))
        self.sudo().quinc_remise_max_responsable = valeur

    @api.model_create_multi
    def create(self, vals_list):
        societes = super().create(vals_list)
        societes._quinc_verifie_plafond({})
        return societes

    def write(self, vals):
        if "quinc_remise_max_responsable" not in vals:
            return super().write(vals)
        avant = {societe.id: societe.quinc_remise_max_responsable for societe in self.sudo()}
        resultat = super().write(vals)
        self._quinc_verifie_plafond(avant)
        return resultat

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
        company._quinc_setup_reglements()
        company._quinc_setup_valorisation()
        company._quinc_setup_facturation()
        company._quinc_setup_sms()
        company._quinc_setup_reassort()
        company._quinc_setup_tarifs()
        company._quinc_setup_credit()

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

    def _quinc_setup_reglements(self):
        """Un journal d'espèces par magasin pour les règlements des clients, distinct de la
        caisse du comptoir. Comme pour elle, Odoo crée avec lui son compte de trésorerie ; les
        règlements y vont directement, sans passer par un compte d'attente."""
        self.ensure_one()
        societe = self.with_company(self).with_context(lang="en_US")
        Journal = societe.env["account.journal"].with_context(active_test=False)
        for nom, code in QUINC_SHOPS:
            magasin = societe._quinc_shop_warehouse(nom, code)
            if not magasin or Journal.search_count(
                    [("quinc_warehouse_id", "=", magasin.id)], limit=1):
                continue
            nom_du_journal = f"{QUINC_REGLEMENTS} – {nom}"
            journal = Journal.search([
                ("company_id", "=", self.id), ("type", "=", "cash"),
                ("name", "=", nom_du_journal)], limit=1)
            if journal:
                journal.quinc_warehouse_id = magasin
            else:
                journal = Journal.create({
                    "name": nom_du_journal, "type": "cash", "company_id": self.id,
                    "quinc_warehouse_id": magasin.id})
            modes = journal.inbound_payment_method_line_ids | (
                journal.outbound_payment_method_line_ids)
            modes.filtered(lambda mode: not mode.payment_account_id).payment_account_id = (
                journal.default_account_id)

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

    def _quinc_setup_facturation(self):
        """Les marchandises se facturent sur les quantités livrées, par défaut de
        `product.template`. Comme pour les achats, on n'en pose pas un pour tous, qui vaudrait
        aussi pour les services : on retire celui qui s'y trouve."""
        self.env["product.template"]._quinc_retire_politique_globale()

    def _quinc_setup_sms(self):
        """Aucun SMS au client à la livraison : Odoo l'activerait d'office, par son service
        payant. La question qu'il pose au premier qui livre est tenue pour réglée : ces
        SMS s'activent dans les réglages, et non par la réponse d'un magasinier."""
        self.write({"stock_move_sms_validation": False, "has_received_warning_stock_sms": True})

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

    def _quinc_setup_tarifs(self):
        """Les tarifs « Public », prix de la fiche, et « Professionnel », remise sur le prix
        de vente et jamais marge sur le coût, proposés aux clients et aux caisses."""
        self.ensure_one()
        self.env.ref("base.group_user")._apply_group(
            self.env.ref("product.group_product_pricelist"))
        societe = self.with_company(self).with_context(lang="en_US")
        # Un client sans tarif a le premier de la liste : ce doit être « Public ».
        premiere = societe.env["product.pricelist"].with_context(active_test=False).search(
            [], order="sequence", limit=1).sequence
        public = societe._quinc_tarif(
            "quinc_tarif_public_id", QUINC_TARIF_PUBLIC, {"sequence": min(premiere, 1) - 1})
        pro = societe._quinc_tarif("quinc_tarif_pro_id", QUINC_TARIF_PRO, {
            "sequence": 5,
            "item_ids": [Command.create({
                "applied_on": "3_global",
                "compute_price": "formula",
                "base": "list_price",
                "price_discount": QUINC_REMISE_PRO,
                # Au prix entier : l'ariary n'a pas de centimes.
                "price_round": 1,
            })],
        })
        tarifs = (public | pro).filtered("active")
        for nom, _code in QUINC_SHOPS:
            caisse = societe.env["pos.config"].with_context(active_test=False).search(
                [("name", "=", f"Caisse {nom}"), ("company_id", "=", self.id)], limit=1)
            if not caisse:
                continue
            valeurs = {}
            if manquants := tarifs - caisse.available_pricelist_ids:
                valeurs["available_pricelist_ids"] = [Command.link(t.id) for t in manquants]
            if not caisse.use_pricelist:
                valeurs["use_pricelist"] = True
            if not caisse.pricelist_id and public.active:
                valeurs["pricelist_id"] = public.id
            if not caisse.restrict_price_control:
                valeurs["restrict_price_control"] = True
            if valeurs:
                caisse.write(valeurs)
        societe._quinc_archive_les_tarifs_etrangers()

    def _quinc_archive_les_tarifs_etrangers(self):
        """Ceux d'une autre monnaie, comme le tarif en dollars qu'Odoo installe. Un tarif qui a
        servi à une commande confirmée reste ; aucun client ne le reçoit plus (voir
        sale_monnaie.py)."""
        monnaies = self.env["res.company"].search([]).currency_id
        for tarif in self.env["product.pricelist"].search([
                ("company_id", "in", (self.id, False)),
                ("currency_id", "!=", self.currency_id.id)]):
            # Un tarif commun peut être celui d'une autre société.
            if not tarif.company_id and tarif.currency_id in monnaies:
                continue
            if not self.env["sale.order"].search_count(
                    [("pricelist_id", "=", tarif.id), ("state", "=", "sale")], limit=1):
                tarif.active = False

    def _quinc_setup_credit(self):
        """Le plafond de crédit des clients. Sans plafond accordé par le propriétaire, il est
        de 0 : tout crédit est à valider."""
        self.ensure_one()
        if not self.account_use_credit_limit:
            self.account_use_credit_limit = True
        Defaut = self.env["ir.default"]
        if Defaut._get("res.partner", "credit_limit", company_id=self.id) is None:
            Defaut.set("res.partner", "credit_limit", 0, company_id=self.id)

    def _quinc_tarif(self, lien, nom, valeurs):
        """Le tarif déjà en place, même renommé ou archivé par le propriétaire, ou un
        nouveau."""
        if not self[lien]:
            Tarif = self.env["product.pricelist"]
            self[lien] = Tarif.with_context(active_test=False).search(
                [("name", "=", nom), ("company_id", "=", self.id)], limit=1) or Tarif.create({
                    "name": nom, "company_id": self.id, "currency_id": self.currency_id.id,
                    **valeurs})
        return self[lien]
