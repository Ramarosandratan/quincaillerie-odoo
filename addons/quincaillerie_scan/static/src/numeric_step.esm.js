/** @odoo-module **/

import {NumericStep} from "@web_widget_numeric_step/numeric_step.esm";
import {isAllowedBarcodeModel} from "@stock_barcodes/utils/barcodes_models_utils.esm";
import {patch} from "@web/core/utils/patch";

// Toucher le champ place le curseur au milieu de « 0,00 » : taper 3 donnerait 0,30.
// L'OCA sélectionne tout, mais trop tôt : le navigateur place le curseur ensuite.
patch(NumericStep.prototype, {
    _onFocus() {
        super._onFocus(...arguments);
        if (isAllowedBarcodeModel(this.props.record?.resModel)) {
            setTimeout(() => this.inputRef.el?.select());
        }
    },
});
