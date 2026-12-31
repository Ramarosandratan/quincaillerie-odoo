from odoo import models

# Odoo ne traduit pas ces deux emplacements, communs à toutes les sociétés.
NOMS_EMPLACEMENTS = {"supplier": "Fournisseurs", "customer": "Clients"}


class StockWarehouse(models.Model):
    _inherit = "stock.warehouse"

    def _quinc_nomme_routes(self):
        """Donne leur nom français aux routes et aux règles qu'Odoo a créées pour
        ces magasins. Le premier entrepôt date d'avant l'installation du français.
        Les routes et les règles ajoutées par le propriétaire restent intactes."""
        for magasin in self.with_context(lang="fr_FR", active_test=False):
            noms = {
                magasin.reception_route_id: magasin._format_routename(
                    route_type=magasin.reception_steps),
                magasin.delivery_route_id: magasin._format_routename(
                    route_type=magasin.delivery_steps),
                magasin.crossdock_route_id: magasin._format_routename(route_type="crossdock"),
            }
            for route in magasin.resupply_route_ids:
                noms[route] = magasin._get_inter_warehouse_route_values(
                    route.supplier_wh_id)["name"]
            regles = magasin.mto_pull_id + magasin.buy_pull_id
            # Les règles « à la commande » vers le transit.
            regles |= magasin.mto_pull_id.route_id.rule_ids.filtered(
                lambda r: r.warehouse_id == magasin and r.location_dest_id.usage == "transit")
            for route in noms:
                regles |= route.rule_ids
            for regle in regles:
                noms[regle] = regle._quinc_nom_francais()
            for enregistrement, nom in noms.items():
                for langue in ("en_US", "fr_FR"):
                    traduit = enregistrement.with_context(lang=langue)
                    if traduit and traduit.name != nom:
                        traduit.name = nom


class StockRule(models.Model):
    _inherit = "stock.rule"

    def _quinc_nom_francais(self):
        self.ensure_one()

        def nom(emplacement):
            return NOMS_EMPLACEMENTS.get(emplacement.usage, emplacement.name)

        origine = "Acheter" if self.action == "buy" else nom(self.location_src_id)
        suffixe = " (MTO)" if (
            self.route_id == self.warehouse_id.mto_pull_id.route_id) else ""
        return f"{self.warehouse_id.code}: {origine} → {nom(self.location_dest_id)}{suffixe}"
