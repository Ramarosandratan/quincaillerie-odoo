/** @odoo-module **/

import { patch } from "@web/core/utils/patch";
import { AlertDialog } from "@web/core/confirmation_dialog/confirmation_dialog";
import { PosStore } from "@point_of_sale/app/store/pos_store";
import { ProductScreen } from "@point_of_sale/app/screens/product_screen/product_screen";
import { ControlButtons } from "@point_of_sale/app/screens/product_screen/control_buttons/control_buttons";
import { ClosePosPopup } from "@point_of_sale/app/navbar/closing_popup/closing_popup";

// Le serveur contrôle chaque vente (pos_order.py) et a le dernier mot. Ici, on prévient
// avant l'encaissement : hors connexion, il ne le dirait qu'une fois le client parti.

patch(PosStore.prototype, {
    /** Remise que l'utilisateur connecté peut accorder, en %. 100 : pas de limite. */
    get quincRemiseMax() {
        return this.config._quinc_remise_max ?? 0;
    },

    quincAlerte(titre, texte) {
        this.dialog.add(AlertDialog, { title: titre, body: texte });
    },

    quincAlerteRemise(article) {
        const max = this.quincRemiseMax;
        this.quincAlerte(
            "Remise trop forte",
            max
                ? `« ${article} » : vous accordez au plus ${max} % de remise sur le tarif. ` +
                      "Au-delà, il faut le propriétaire."
                : `« ${article} » : seul un responsable accorde une remise ou change un prix.`
        );
    },

    async setDiscountFromUI(line, val) {
        const remise = typeof val === "number" ? val : parseFloat(`${val}`.replace(",", "."));
        if (remise > this.quincRemiseMax) {
            this.numberBuffer.reset();
            this.quincAlerteRemise(line.get_full_product_name());
            return;
        }
        return super.setDiscountFromUI(...arguments);
    },

    /** La première ligne vendue sous ce que permet le plafond. Un devis, un retour ou un
     *  menu composé ont leur propre prix : le serveur les contrôle. */
    quincLigneTropRemisee(order) {
        const max = this.quincRemiseMax;
        if (max >= 100) {
            return undefined;
        }
        return order.lines.find((line) => {
            if (
                line.get_quantity() <= 0 ||
                line.refunded_orderline_id ||
                line.sale_order_origin_id ||
                line.combo_parent_id ||
                line.combo_line_ids?.length
            ) {
                return false;
            }
            const tarif = line.product_id.get_price(
                order.pricelist_id,
                line.get_quantity(),
                line.get_price_extra()
            );
            const net = line.get_unit_price() * (1 - line.get_discount() / 100);
            return net < tarif * (1 - max / 100) - Math.max(0.01, tarif / 10000);
        });
    },

    /** Un retour sans son ticket, dans la même commande qu'une vente. */
    quincRetourMelange(order) {
        return this.quincRemiseMax < 100 && order.lines.some((l) => l.get_quantity() > 0)
            ? order.lines.find((l) => l.get_quantity() < 0 && !l.refunded_orderline_id)
            : undefined;
    },

    async pay() {
        const retour = this.quincRetourMelange(this.get_order());
        if (retour) {
            this.quincAlerte(
                "Retour sans ticket",
                `« ${retour.get_full_product_name()} » : un retour sans son ticket ne se ` +
                    "mélange pas à une vente. Faites-le seul, ou à partir du ticket d'origine."
            );
            return;
        }
        const ligne = this.quincLigneTropRemisee(this.get_order());
        if (ligne) {
            this.quincAlerteRemise(ligne.get_full_product_name());
            return;
        }
        return super.pay(...arguments);
    },

    /** Les ventes encaissées que le serveur n'a pas encore. */
    quincVentesEnAttente() {
        const { orderToCreate, orderToUpdate } = this.getPendingOrder();
        return [...orderToCreate, ...orderToUpdate].filter((order) => order.state === "paid");
    },

    async syncAllOrders(options = {}) {
        if (options.orders) {
            return super.syncAllOrders(...arguments);
        }
        const enAttente = this.quincVentesEnAttente();
        if (!options.throw) {
            const resultat = await super.syncAllOrders(...arguments);
            this.quincSignaleRefus(enAttente);
            return resultat;
        }
        // La vente que l'on valide : son refus s'affiche déjà, et elle revient à l'écran.
        const courante = this.get_order();
        const anciennes = enAttente.filter((order) => order !== courante);
        if (!anciennes.length) {
            return super.syncAllOrders(...arguments);
        }
        // Odoo enverrait d'abord les plus anciennes : une vente refusée empêcherait
        // d'encaisser toutes les suivantes. La vente en cours passe donc devant.
        const { orderToCreate, orderToUpdate } = this.getPendingOrder();
        const resultat = await super.syncAllOrders({
            ...options,
            orders: [...orderToCreate, ...orderToUpdate].filter(
                (order) => !anciennes.includes(order)
            ),
        });
        await super.syncAllOrders({ ...options, throw: false, orders: anciennes });
        this.quincSignaleRefus(anciennes);
        return resultat;
    },

    /** Odoo garderait le silence : la vente resterait sur cet appareil sans que personne le
     *  sache. On le dit une fois par vente et par ouverture de la page. */
    quincSignaleRefus(ventes) {
        if (this.data.network.offline) {
            return;
        }
        const attente = this.quincVentesEnAttente();
        this.quincRefusSignales ??= new Set();
        const refusees = ventes.filter(
            (order) => attente.includes(order) && !this.quincRefusSignales.has(order.uuid)
        );
        if (refusees.length) {
            refusees.forEach((order) => this.quincRefusSignales.add(order.uuid));
            this.quincAlerte("Vente encaissée mais non enregistrée", this.quincTexteRefus(refusees));
        }
    },

    quincTexteRefus(ventes) {
        const noms = ventes
            .map((o) => `${o.pos_reference} (${this.env.utils.formatCurrency(o.get_total_with_tax())})`)
            .join(", ");
        return (
            `Le serveur a refusé : ${noms}. Une remise ou un prix dépasse sans doute ce que ` +
            "vous pouvez accorder. La vente reste sur cet appareil : ne videz pas le " +
            "navigateur et ne clôturez pas la caisse. Un responsable, ou le propriétaire, " +
            "doit se connecter ici et ouvrir cette caisse : elle sera alors envoyée à son nom."
        );
    },
});

patch(ProductScreen.prototype, {
    getNumpadButtons() {
        return super.getNumpadButtons().map((bouton) =>
            bouton.value === "discount" && !this.pos.quincRemiseMax
                ? { ...bouton, disabled: true }
                : bouton
        );
    },
});

patch(ControlButtons.prototype, {
    async clickPricelist() {
        if (!this.pos.cashierHasPriceControlRights()) {
            this.pos.quincAlerte(
                "Tarif du client",
                "Le tarif suit le client choisi. Seul un responsable en choisit un autre."
            );
            return;
        }
        return super.clickPricelist(...arguments);
    },
});

patch(ClosePosPopup.prototype, {
    async closeSession() {
        // Odoo clôturerait sans la vente refusée, et la caisse ne serait pas juste.
        await this.pos.syncAllOrders();
        const refusees = this.pos.quincVentesEnAttente();
        if (refusees.length && !this.pos.data.network.offline) {
            this.pos.quincAlerte(
                "Clôture impossible pour l'instant",
                this.pos.quincTexteRefus(refusees)
            );
            return;
        }
        return super.closeSession(...arguments);
    },
});
