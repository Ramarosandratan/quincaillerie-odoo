from odoo import models
from odoo.exceptions import AccessError

from .product import GROUPE_PROPRIETAIRE


class IrDefault(models.Model):
    _inherit = "ir.default"

    def _check_accessible_field_id(self):
        """Odoo laisse tout utilisateur interne enregistrer ses valeurs par défaut, sur tout
        modèle où il a le droit de créer. Elles s'appliquent aussi à ce qu'Odoo crée ensuite en
        superutilisateur en son nom, sans qu'il l'ait saisi : hors propriétaire, aucune. Aucun
        écran n'en a besoin ; Odoo ne les propose qu'en mode développeur."""
        super()._check_accessible_field_id()
        if self and not self.env.su and not self.env.user.has_group(GROUPE_PROPRIETAIRE):
            raise AccessError(self.env._(
                "Seul le propriétaire enregistre des valeurs par défaut."))
