from decimal import Decimal

from django.test import TestCase

from . import models as m
from . import services as s
from .benchmark import run_benchmark
from .seed import load_master_data
from .units import convert, UnitError

D = Decimal


class UnitTests(TestCase):
    def test_mass_volume_and_count(self):
        self.assertEqual(convert(1200, "g", "kg"), D("1.2"))
        self.assertEqual(convert("1.2", "kg", "g"), D("1200"))
        self.assertEqual(convert(500, "ml", "L"), D("0.5"))
        self.assertEqual(convert(10, "ctn", "pkt", per_carton=20), D("200"))
        self.assertEqual(convert(200, "pkt", "ctn", per_carton=20), D("10"))

    def test_incompatible_units_raise(self):
        with self.assertRaises(UnitError):
            convert(1, "kg", "L")
        with self.assertRaises(UnitError):
            convert(1, "ctn", "pkt")  # needs per_carton


class TaxTests(TestCase):
    def test_intra_state_splits_equally(self):
        self.assertEqual(s.compute_tax(D("7500"), D("5"), False), (D("187.50"), D("187.50"), D("0")))

    def test_inter_state_is_igst(self):
        self.assertEqual(s.compute_tax(D("6000"), D("5"), True), (D("0"), D("0"), D("300.00")))

    def test_rounding_is_half_up_to_paise(self):
        # 33.33 * 5% = 1.6665 -> 1.67 igst; cgst/sgst are each 0.83325 -> 0.83
        self.assertEqual(s.compute_tax(D("33.33"), D("5"), True)[2], D("1.67"))
        self.assertEqual(s.compute_tax(D("33.33"), D("5"), False)[:2], (D("0.83"), D("0.83")))

    def test_financial_year(self):
        import datetime
        self.assertEqual(s.fy_of(datetime.date(2026, 3, 31)), "2025-26")
        self.assertEqual(s.fy_of(datetime.date(2026, 4, 1)), "2026-27")


class BenchmarkTests(TestCase):
    """Section 5 of the problem statement, end to end."""

    @classmethod
    def setUpTestData(cls):
        cls.seed = load_master_data()
        cls.checks, cls.info = run_benchmark(cls.seed)

    def test_every_benchmark_check_passes(self):
        for desc, expected, actual, ok in self.checks:
            self.assertTrue(ok, f"{desc}: expected {expected}, got {actual}")

    def test_cost_per_packet(self):
        # flour 40 x 43.125 (weighted avg) + oil 10.5 x 140 + spice 1.2 x 200 + 194 pouches x 2.5
        # + 9 cartons x 15 = 4055; plus 1200 labour + 600 power = 5855; / 188 packets = 31.14
        self.assertEqual(self.info["run"].material_cost, D("4055.00"))
        self.assertEqual(self.info["cost_per_packet"], D("31.14"))

    def test_weighted_average_flour_cost(self):
        self.assertEqual(self.seed["flour"].avg_cost, D("43.1250"))

    def test_other_variances(self):
        lines = {l.item.name: l for l in self.info["run"].lines.all()}
        self.assertFalse(lines["Flour"].flagged)
        self.assertEqual(lines["200 g pouch"].variance_pct, D("-3.00"))
        self.assertFalse(lines["200 g pouch"].flagged)  # exactly at tolerance, not beyond it
        self.assertEqual(lines["Carton (20 packets)"].variance_pct, D("-10.00"))
        self.assertTrue(lines["Carton (20 packets)"].flagged)

    def test_ledger_traces_every_movement_to_a_source(self):
        for mv in m.StockMovement.objects.all():
            self.assertTrue(mv.source_ref)
        self.assertTrue(m.StockMovement.objects.filter(source_ref="RUN-0001").count() >= 6)

    def test_balance_equals_ledger_sum_for_all_items(self):
        bal = s.balances()
        for it in m.Item.objects.all():
            self.assertEqual(bal[it.id], s.balance(it))


class RuleTests(TestCase):
    def setUp(self):
        self.seed = load_master_data()
        self.u = self.seed["users"]
        self.fg = self.seed["murukku"]

    def test_ledger_rows_cannot_be_edited_or_deleted(self):
        mv = m.StockMovement.objects.first()
        with self.assertRaises(ValueError):
            mv.save()
        with self.assertRaises(ValueError):
            mv.delete()

    def test_cannot_issue_more_raw_material_than_in_stock(self):
        with self.assertRaises(s.StockError):
            s.create_run(self.seed["bom"], actual_output=200, batches=5, user=self.u["production"])  # needs 200 kg
        self.assertEqual(m.ProductionRun.objects.count(), 0)  # nothing half-posted

    def test_unit_conversion_in_bom(self):
        bl = self.seed["bom"].lines.get(item=self.seed["spice"])
        bl.qty, bl.unit = D("1200"), "g"      # same recipe, written in grams
        bl.save()
        self.assertEqual(s.planned_qty(self.seed["bom"], bl, 1), D("1.2"))

    def test_invoice_cancel_issues_credit_note_and_returns_stock(self):
        o = s.create_order(self.u["salesman_a"], self.seed["retailer"], [(self.fg, 10)])
        inv = s.approve_order(o, self.u["admin"])
        s.dispatch_invoice(inv, self.u["admin"])
        self.assertEqual(s.balance(self.fg), D("40"))
        cn = s.cancel_invoice(inv, "Wrong customer", self.u["admin"])
        inv.refresh_from_db()
        self.assertEqual(inv.status, "CANCELLED")
        self.assertEqual(cn.amount, inv.total)
        self.assertEqual(s.balance(self.fg), D("50"))
        self.assertEqual(m.Invoice.objects.count(), 1)  # never deleted
        self.assertEqual(s.customer_outstanding(self.seed["retailer"]), D("0"))

    def test_invoice_numbers_run_per_financial_year(self):
        o1 = s.create_order(self.u["salesman_a"], self.seed["retailer"], [(self.fg, 1)])
        o2 = s.create_order(self.u["salesman_a"], self.seed["retailer"], [(self.fg, 1)])
        i1, i2 = s.approve_order(o1, self.u["admin"]), s.approve_order(o2, self.u["admin"])
        self.assertEqual(i2.seq, i1.seq + 1)
        self.assertRegex(i1.number, r"^INV/\d{4}-\d{2}/0001$")

    def test_out_of_state_customer_gets_igst(self):
        o = s.create_order(self.u["salesman_b"], self.seed["distributor"], [(self.fg, 40)])
        inv = s.approve_order(o, self.u["admin"])
        self.assertTrue(inv.is_igst)
        self.assertEqual((inv.taxable, inv.igst, inv.cgst, inv.sgst, inv.total),
                         (D("2000.00"), D("100.00"), D("0"), D("0"), D("2100.00")))

    def test_cannot_overpay(self):
        o = s.create_order(self.u["salesman_a"], self.seed["retailer"], [(self.fg, 10)])
        inv = s.approve_order(o, self.u["admin"])
        with self.assertRaises(s.RuleError):
            s.record_payment(inv, D("999999"), self.u["admin"])

    def test_cut_to_available_lets_a_short_order_through(self):
        o = s.create_order(self.u["salesman_b"], self.seed["distributor"], [(self.fg, 80)])
        s.cut_to_available(o, self.u["admin"])
        self.assertEqual(o.lines.get().qty, D("50"))
        s.approve_order(o, self.u["admin"])

    def test_edits_are_audited(self):
        o = s.create_order(self.u["salesman_a"], self.seed["retailer"], [(self.fg, 10)])
        line = o.lines.get()
        s.update_order_lines(o, {line.id: (D("12"), D("48"))}, self.u["admin"])
        self.assertTrue(m.AuditLog.objects.filter(action="ORDER_EDIT", ref=o.ref, user=self.u["admin"]).exists())


class ScreenTests(TestCase):
    """Log in as each role and open every screen. Checks access rules and that exports build."""

    @classmethod
    def setUpTestData(cls):
        cls.seed = load_master_data()
        cls.checks, cls.info = run_benchmark(cls.seed)
        cls.inv = cls.info["invoice"]

    def get(self, user, url, expect=200):
        self.client.logout()
        self.client.login(username=user, password="demo1234")
        r = self.client.get(url)
        self.assertEqual(r.status_code, expect, f"{user} {url} -> {r.status_code}")
        return r

    def test_login_required(self):
        self.client.logout()
        self.assertEqual(self.client.get("/orders/").status_code, 302)

    def test_each_role_sees_only_its_screens(self):
        allowed = {
            "salesman_a": ["/order/new/", "/orders/mine/", "/sales/mine/"],
            "admin": ["/dashboard/", "/orders/", f"/orders/{self.info['order2'].pk}/", "/invoices/",
                      f"/invoices/{self.inv.pk}/", "/stock/", "/runs/", "/purchases/", "/reports/", "/audit/"],
            "production": ["/runs/", "/runs/new/", f"/runs/{self.info['run'].pk}/", "/purchases/",
                           "/purchases/new/", "/stock/", "/reports/stock_summary/"],
            "accountant": ["/reports/", "/invoices/", f"/invoices/{self.inv.pk}/", "/audit/", "/stock/"],
            "owner": ["/dashboard/", "/orders/", "/invoices/", "/stock/", "/runs/", "/reports/", "/audit/"],
        }
        for user, urls in allowed.items():
            for url in urls:
                self.get(user, url)
        denied = [("salesman_a", "/orders/"), ("salesman_a", "/reports/"), ("salesman_a", "/stock/"),
                  ("production", "/orders/"), ("production", "/invoices/"), ("production", "/reports/sales_register/"),
                  ("accountant", "/runs/new/"), ("accountant", "/purchases/new/"), ("owner", "/runs/new/"),
                  ("admin", "/runs/new/"), ("production", "/dashboard/")]
        for user, url in denied:
            self.get(user, url, expect=403)

    def test_read_only_roles_cannot_post_actions(self):
        for user in ("accountant", "owner", "production", "salesman_a"):
            self.client.logout()
            self.client.login(username=user, password="demo1234")
            r = self.client.post(f"/invoices/{self.inv.pk}/cancel/", {"reason": "x"})
            self.assertEqual(r.status_code, 403, user)
        self.inv.refresh_from_db()
        self.assertEqual(self.inv.status, "ISSUED")

    def test_all_reports_render_and_export(self):
        from . import reports
        for key in reports.REPORTS:
            for fmt, ctype in (("", "text/html"), ("csv", "text/csv"), ("xlsx", "spreadsheetml"), ("pdf", "application/pdf")):
                r = self.get("admin", f"/reports/{key}/?from=2000-01-01&to=2100-01-01" + (f"&fmt={fmt}" if fmt else ""))
                self.assertIn(ctype, r["Content-Type"], f"{key} {fmt}")

    def test_invoice_pdf(self):
        r = self.get("admin", f"/invoices/{self.inv.pk}/pdf/")
        self.assertEqual(r["Content-Type"], "application/pdf")
        self.assertTrue(r.content.startswith(b"%PDF"))

    def test_report_numbers(self):
        from . import reports
        from datetime import date
        rep = reports.sales_register(date(2000, 1, 1), date(2100, 1, 1))
        self.assertEqual(rep["totals"][5], D("7500.00"))
        self.assertEqual(rep["totals"][9], D("7875.00"))
        out = reports.outstanding(date(2000, 1, 1), date.today())
        self.assertEqual(out["totals"][5], D("3875.00"))
        gst = reports.gst_summary(date(2000, 1, 1), date(2100, 1, 1))
        self.assertEqual(gst["rows"][0][5:8], [D("187.50"), D("187.50"), D("0.00")])

    def test_stock_summary_formula_holds_for_every_item(self):
        from . import reports
        from datetime import date
        rep = reports.stock_summary(date(2000, 1, 1), date(2100, 1, 1))
        bal = s.balances()
        for row in rep["rows"]:
            opening, receipts, issues, adj, closing = (D(str(x)) for x in row[3:8])
            self.assertEqual(opening + receipts - issues + adj, closing, row[1])
            item = m.Item.objects.get(name=row[1])
            self.assertEqual(closing, bal[item.id])

    def test_salesman_flow_through_the_web_form(self):
        self.client.login(username="salesman_a", password="demo1234")
        fg = self.seed["murukku"]
        r = self.client.post("/order/new/", {"customer": self.seed["retailer"].pk, f"qty_{fg.id}": "5"})
        self.assertEqual(r.status_code, 302)
        o = m.Order.objects.latest("id")
        self.assertEqual((o.salesman.username, o.lines.get().qty, o.status), ("salesman_a", D("5"), "SUBMITTED"))


class OfflineSyncTests(TestCase):
    def setUp(self):
        self.seed = load_master_data()
        self.u = self.seed["users"]["salesman_a"]
        self.fg = self.seed["murukku"]

    def test_same_client_ref_never_creates_a_second_order(self):
        o1 = s.create_order(self.u, self.seed["retailer"], [(self.fg, 5)], client_ref="abc-123")
        o2 = s.create_order(self.u, self.seed["retailer"], [(self.fg, 5)], client_ref="abc-123")
        self.assertEqual(o1.pk, o2.pk)
        self.assertEqual(m.Order.objects.count(), 1)

    def test_service_worker_is_served_from_root(self):
        r = self.client.get("/sw.js")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Service-Worker-Allowed"], "/")
