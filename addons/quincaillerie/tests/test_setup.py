from odoo.tests import tagged

from .common import QuincCommon


@tagged("post_install", "-at_install")
class TestSetup(QuincCommon):
    def test_module_installe(self):
        module = self.env["ir.module.module"].search([("name", "=", "quincaillerie")])
        self.assertEqual(module.state, "installed")
