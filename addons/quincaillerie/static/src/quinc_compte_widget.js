/** @odoo-module **/

import { registry } from "@web/core/registry";
import {
    CountedQuantityWidgetField,
    countedQuantityWidgetField,
} from "@stock/widgets/counted_quantity_widget";

// Le « Compté » d'Odoo, vide tant que rien n'est compté, y compris à la saisie :
// un 0 présélectionné passerait pour un comptage. Et une case vide ne compte rien :
// Odoo y lirait 0, à la touche Entrée ou Tab comme à la sortie du champ.
export class QuincCompteField extends CountedQuantityWidgetField {
    onKeydown(ev) {
        if (ev.target.value.trim()) {
            super.onKeydown(ev);
        }
    }

    onInput(ev) {
        if (ev.target.value.trim()) {
            return super.onInput(ev);
        }
        // Case vidée : les frappes d'avant ne doivent pas rester un comptage.
        const { record, name } = this.props;
        const compte =
            Boolean(record._values.inventory_quantity_set) ||
            (record.data[name] || 0) !== (record._values[name] || 0);
        if (record.data.inventory_quantity_set !== compte) {
            return record.update({ inventory_quantity_set: compte });
        }
    }

    updateValue(ev) {
        if (ev.target.value.trim()) {
            super.updateValue(ev);
        }
    }

    parse(value) {
        // Appelée par Odoo quand le champ change ou avant d'enregistrer.
        return value.trim() ? super.parse(value) : this.props.record.data[this.props.name];
    }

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
