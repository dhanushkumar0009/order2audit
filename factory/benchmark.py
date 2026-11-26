"""The section 5 benchmark scenario, run through the same service functions the web screens use."""
from decimal import Decimal

from . import models as m
from . import services as s

D = Decimal


def run_benchmark(seed):
    """Runs steps 1-8 on a freshly seeded database. Returns (checks, info) where checks is a list of
    (description, expected, actual, ok)."""
    u = seed["users"]
    flour, oil, spice, pouch, carton, fg = (seed[k] for k in ("flour", "oil", "spice", "pouch", "carton", "murukku"))
    info = {}

    # 1. purchase 60 kg flour at Rs 45
    s.record_purchase(seed["supplier"], [(flour, D("60"), D("45"), D("5"), "", None)], user=u["production"],
                      bill_no="FM-101")

    # 2-3. production run: issue as per the scenario, 188 good packets, 6 pouches damaged, 9 cartons used
    run = s.create_run(
        seed["bom"], actual_output=188, user=u["production"],
        actuals={flour.id: (D("40"), D("0")), oil.id: (D("10.5"), D("0")), spice.id: (D("1.2"), D("0")),
                 pouch.id: (D("194"), D("6")), carton.id: (D("9"), D("0"))})
    info["run"] = run
    after_run = {i.name: s.balance(i) for i in (flour, oil, pouch, fg)}

    # 4-5. Salesman A orders 150 for Retailer A, admin approves, invoices, dispatches
    o1 = s.create_order(u["salesman_a"], seed["retailer"], [(fg, 150)])
    inv = s.approve_order(o1, u["admin"])
    s.dispatch_invoice(inv, u["admin"])
    info["invoice"] = inv

    # 6. Salesman B orders 120 for Distributor B: only 88 in stock
    o2 = s.create_order(u["salesman_b"], seed["distributor"], [(fg, 120)])
    shortage = s.stock_check(o2)[0]["shortage"]
    try:
        s.approve_order(o2, u["admin"])
        blocked = False
    except s.StockError:
        blocked = True
    info["order2"] = o2
    igst_applies = seed["distributor"].state != "Tamil Nadu"

    # 7. payment of Rs 4,000 from Retailer A
    s.record_payment(inv, D("4000"), u["admin"], mode="UPI", reference="UTR-DEMO")

    # 8. labour Rs 1,200 and gas/power Rs 600 for the run
    s.add_overheads(run, labour=D("1200"), power_gas=D("600"), user=u["production"])
    run.refresh_from_db()
    info["cost_per_packet"] = run.cost_per_packet

    oil_line = run.lines.get(item=oil)
    checks = [
        ("Flour closing balance (kg)", D("120"), s.balance(flour)),
        ("Oil closing balance (L)", D("19.5"), s.balance(oil)),
        ("Pouches closing balance", D("306"), s.balance(pouch)),
        ("Cartons closing balance", D("21"), s.balance(carton)),
        ("Finished goods after run", D("238"), after_run["Murukku 200 g"]),
        ("Finished goods after Retailer A dispatch", D("88"), s.balance(fg)),
        ("Yield variance %", D("-6.00"), run.yield_variance_pct),
        ("Yield flagged", True, run.yield_flagged),
        ("Oil variance %", D("5.00"), oil_line.variance_pct),
        ("Oil flagged", True, oil_line.flagged),
        ("Invoice taxable", D("7500.00"), inv.taxable),
        ("Invoice CGST", D("187.50"), inv.cgst),
        ("Invoice SGST", D("187.50"), inv.sgst),
        ("Invoice total", D("7875.00"), inv.total),
        ("Retailer A outstanding", D("3875.00"), s.customer_outstanding(seed["retailer"])),
        ("Distributor B shortage (packets)", D("32"), shortage),
        ("Distributor B order blocked by stock check", True, blocked),
        ("Distributor B is out of state, so IGST applies", True, igst_applies),
    ]
    return [(d, e, a, e == a) for d, e, a in checks], info
