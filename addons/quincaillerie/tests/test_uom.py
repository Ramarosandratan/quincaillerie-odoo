from odoo.tests import tagged

from .common import QuincCommon


@tagged("post_install", "-at_install")
class TestUom(QuincCommon):
    def _convertit(self, qte, xmlid_de, xmlid_vers):
        de, vers = self.env.ref(xmlid_de), self.env.ref(xmlid_vers)
        return de._compute_quantity(qte, vers)

    def test_conversions(self):
        self.assertEqual(self._convertit(1, "quincaillerie.uom_sac_50kg", "uom.product_uom_kgm"), 50)
        self.assertEqual(self._convertit(1, "quincaillerie.uom_rouleau_100m", "uom.product_uom_meter"), 100)
        self.assertEqual(self._convertit(2, "quincaillerie.uom_barre_12m", "uom.product_uom_meter"), 24)
        self.assertEqual(self._convertit(3, "quincaillerie.uom_barre_6m", "uom.product_uom_meter"), 18)

    def test_vente_au_metre_dun_rouleau(self):
        # Review Focus 3 : acheté au rouleau, stocké et vendu au mètre
        metre = self.env.ref("uom.product_uom_meter")
        rouleau = self.env.ref("quincaillerie.uom_rouleau_100m")
        cable = self.env["product.product"].create({
            "name": "Câble test", "is_storable": True,
            "uom_id": metre.id, "uom_po_id": rouleau.id})
        mag1 = self.env["stock.warehouse"].search(
            [("code", "=", "MAG1"), ("company_id", "=", self.company.id)])
        self.env["stock.quant"]._update_available_quantity(cable, mag1.lot_stock_id, 100)
        # sortie de 3,5 m par un mouvement de stock validé vers l'emplacement client
        self._sortir(cable, mag1, 3.5, metre)
        self.assertEqual(cable.with_context(warehouse_id=mag1.id).qty_available, 96.5)

    def test_categories(self):
        racine = self.env.ref("quincaillerie.categ_quincaillerie")
        self.assertEqual(len(racine.child_id), 8)
