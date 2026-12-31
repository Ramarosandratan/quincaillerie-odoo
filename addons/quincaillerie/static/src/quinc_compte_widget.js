/** @odoo-module **/

import { registry } from "@web/core/registry";
import {
    CountedQuantityWidgetField,
    countedQuantityWidgetField,
} from "@stock/widgets/counted_quantity_widget";

// Le « Compté » d'Odoo, vide tant que rien n'est compté, y compris à la saisie :
// un 0 présélectionné passerait pour un comptage.
export class QuincCompteField extends CountedQuantityWidgetField {
    get formattedValue() {
        const data = this.props.record.data;
        if (!data.inventory_quantity_set && !data[this.props.name]) {
            return "";
        }
        return super.formattedValue;
    }
}

registry.category("fields").add("quinc_compte", {
    ...countedQuantityWidgetField,
    component: QuincCompteField,
});
