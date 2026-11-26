"""Auditor reports. Every report is a function (date_from, date_to, **filters) -> dict(headers, rows, totals).
The same dict feeds the HTML page and the CSV / Excel / PDF exports, so the numbers cannot differ between them."""
import datetime
from collections import defaultdict
from decimal import Decimal

from django.utils import timezone

from . import models as m
from . import services as s

D = Decimal
ZERO = D("0")


def local_date(dt):
    return timezone.localtime(dt).date()


def qty(x):
    """Quantity without trailing zeros (120.000 -> 120, 19.500 -> 19.5)."""
    x = D(x)
    return x.quantize(D("1")) if x == x.to_integral() else x.normalize()


def money(x):
    return D(x).quantize(D("0.01"))


def _totals(rows, cols):
    return [sum((r[c] for r in rows), ZERO) for c in cols]


def sales_register(f, t, **kw):
    invs = m.Invoice.objects.filter(date__range=(f, t)).select_related("customer").order_by("date", "seq")
    rows, tot = [], defaultdict(lambda: ZERO)
    for i in invs:
        status = "Cancelled (%s)" % i.credit_note.number if i.status == m.Invoice.CANCELLED else "Issued"
        rows.append([i.number, i.date.isoformat(), i.customer.name, i.customer.gstin, i.place_of_supply,
                     money(i.taxable), money(i.cgst), money(i.sgst), money(i.igst), money(i.total), status])
        if i.status == m.Invoice.ISSUED:
            for k, v in zip(("taxable", "cgst", "sgst", "igst", "total"), (i.taxable, i.cgst, i.sgst, i.igst, i.total)):
                tot[k] += v
    totals = ["Total (issued invoices)", "", "", "", "", *[money(tot[k]) for k in ("taxable", "cgst", "sgst", "igst", "total")], ""]
    return dict(headers=["Invoice", "Date", "Customer", "GSTIN", "Place of supply", "Taxable", "CGST", "SGST", "IGST",
                         "Total", "Status"], rows=rows, totals=totals, money_cols=[5, 6, 7, 8, 9])


def customer_sales(f, t, **kw):
    data = defaultdict(lambda: [0, ZERO, ZERO, ZERO])
    for i in m.Invoice.objects.filter(date__range=(f, t), status=m.Invoice.ISSUED).select_related("customer"):
        d = data[i.customer.name]
        d[0] += 1
        d[1] += i.taxable
        d[2] += i.total
        d[3] += i.paid
    rows = [[name, d[0], money(d[1]), money(d[2]), money(d[3]), money(d[2] - d[3])] for name, d in sorted(data.items())]
    totals = ["Total", sum(r[1] for r in rows), *[money(sum((r[c] for r in rows), ZERO)) for c in (2, 3, 4, 5)]]
    return dict(headers=["Customer", "Invoices", "Taxable", "Invoice total", "Paid", "Outstanding"], rows=rows,
                totals=totals, money_cols=[2, 3, 4, 5])


def product_sales(f, t, **kw):
    data = defaultdict(lambda: [ZERO, ZERO, ZERO])
    lines = m.InvoiceLine.objects.filter(invoice__date__range=(f, t), invoice__status=m.Invoice.ISSUED)
    for l in lines.select_related("item"):
        d = data[l.item.name]
        d[0] += l.qty
        d[1] += l.taxable
        d[2] += l.cgst + l.sgst + l.igst
    rows = [[n, qty(d[0]), money(d[1]), money(d[2]), money(d[1] + d[2])] for n, d in sorted(data.items())]
    totals = ["Total", "", *[money(sum((r[c] for r in rows), ZERO)) for c in (2, 3, 4)]]
    return dict(headers=["Product", "Qty sold", "Taxable", "GST", "Total"], rows=rows, totals=totals,
                money_cols=[2, 3, 4])


def gst_summary(f, t, **kw):
    """Outward supplies grouped by HSN, rate and supply type. Maps to GSTR-1 table 12 (HSN summary) and
    GSTR-3B table 3.1(a) (taxable outward supplies)."""
    data = defaultdict(lambda: [ZERO, ZERO, ZERO, ZERO, ZERO])
    lines = m.InvoiceLine.objects.filter(invoice__date__range=(f, t), invoice__status=m.Invoice.ISSUED)
    for l in lines.select_related("invoice"):
        kind = "Inter-state" if l.invoice.is_igst else "Intra-state"
        d = data[(l.hsn_code, l.gst_rate, kind)]
        d[0] += l.qty
        d[1] += l.taxable
        d[2] += l.cgst
        d[3] += l.sgst
        d[4] += l.igst
    rows = [[h, f"{r.normalize()}%", k, qty(d[0]), money(d[1]), money(d[2]), money(d[3]), money(d[4]),
             money(d[2] + d[3] + d[4])] for (h, r, k), d in sorted(data.items())]
    totals = ["Total", "", "", "", *[money(sum((r[c] for r in rows), ZERO)) for c in (4, 5, 6, 7, 8)]]
    return dict(headers=["HSN", "GST rate", "Supply", "Qty", "Taxable value", "CGST", "SGST", "IGST", "Total tax"],
                rows=rows, totals=totals, money_cols=[4, 5, 6, 7, 8],
                note="Cancelled invoices are left out (they are replaced by credit notes).")


def purchase_register(f, t, **kw):
    rows = []
    for p in m.Purchase.objects.filter(date__range=(f, t)).select_related("supplier").order_by("date", "id"):
        for l in p.lines.select_related("item"):
            rows.append([p.ref, p.date.isoformat(), p.supplier.name, p.bill_no, l.item.name, qty(l.qty),
                         l.item.unit, money(l.rate), money(l.taxable), money(l.gst), money(l.taxable + l.gst)])
    totals = ["Total", "", "", "", "", "", "", "", *[money(sum((r[c] for r in rows), ZERO)) for c in (8, 9, 10)]]
    return dict(headers=["Purchase", "Date", "Supplier", "Bill no", "Item", "Qty", "Unit", "Rate", "Taxable", "GST",
                         "Total"], rows=rows, totals=totals, money_cols=[7, 8, 9, 10])


def stock_summary(f, t, **kw):
    """opening + receipts - issues +/- adjustments = closing, per item, for the period."""
    start = timezone.make_aware(datetime.datetime.combine(f, datetime.time.min))
    end = timezone.make_aware(datetime.datetime.combine(t, datetime.time.max))
    acc = defaultdict(lambda: dict(opening=ZERO, receipts=ZERO, issues=ZERO, adj=ZERO))
    for mv in m.StockMovement.objects.filter(date__lte=end):
        a = acc[mv.item_id]
        if mv.source_type == m.StockMovement.OPENING or mv.date < start:
            a["opening"] += mv.qty
        elif mv.source_type == m.StockMovement.ADJUST:
            a["adj"] += mv.qty
        elif mv.qty > 0:
            a["receipts"] += mv.qty
        else:
            a["issues"] += -mv.qty
    rows = []
    for it in m.Item.objects.all():
        a = acc[it.id]
        closing = a["opening"] + a["receipts"] - a["issues"] + a["adj"]
        rows.append([it.get_kind_display(), it.name, it.unit, qty(a["opening"]), qty(a["receipts"]), qty(a["issues"]),
                     qty(a["adj"]), qty(closing), money(it.avg_cost), money(closing * it.avg_cost),
                     "LOW" if closing <= it.reorder_level and it.reorder_level else ""])
    totals = ["Total stock value", "", "", "", "", "", "", "", "", money(sum((r[9] for r in rows), ZERO)), ""]
    return dict(headers=["Type", "Item", "Unit", "Opening", "Receipts", "Issues", "Adjustments", "Closing",
                         "Avg cost", "Value", "Reorder"], rows=rows, totals=totals, money_cols=[8, 9])


def stock_ledger(f, t, item=None, **kw):
    """Every movement with its source document and a running balance (per item)."""
    start = timezone.make_aware(datetime.datetime.combine(f, datetime.time.min))
    end = timezone.make_aware(datetime.datetime.combine(t, datetime.time.max))
    items = m.Item.objects.filter(pk=item) if item else m.Item.objects.all()
    rows = []
    for it in items:
        run = ZERO
        for mv in it.movements.select_related("user").filter(date__lte=end):
            run += mv.qty
            if mv.date >= start:
                rows.append([local_date(mv.date).isoformat(), it.name, mv.get_source_type_display(), mv.source_ref,
                             qty(mv.qty) if mv.qty > 0 else "", qty(-mv.qty) if mv.qty < 0 else "", qty(run),
                             money(mv.unit_cost), mv.user.username if mv.user else "", mv.note])
    return dict(headers=["Date", "Item", "Source", "Document", "In", "Out", "Balance", "Unit cost", "User", "Note"],
                rows=rows, totals=None, money_cols=[7])


def production_report(f, t, **kw):
    rows = []
    for r in m.ProductionRun.objects.filter(date__range=(f, t)).select_related("bom__product").order_by("date", "id"):
        rows.append([r.ref, r.date.isoformat(), r.bom.product.name, qty(r.expected_output), qty(r.actual_output),
                     f"{r.yield_variance_pct}%", "FLAG" if r.yield_flagged else "", money(r.material_cost),
                     money(r.overhead_cost), money(r.total_cost), money(r.cost_per_packet),
                     money(r.bom.product.selling_price), money(r.margin)])
    return dict(headers=["Run", "Date", "Product", "Expected", "Actual", "Yield var", "Flag", "Material", "Overhead",
                         "Total cost", "Cost/packet", "Selling price", "Margin/packet"], rows=rows, totals=None,
                money_cols=[7, 8, 9, 10, 11, 12],
                note="Cost method: moving weighted-average for materials; all run overheads are charged to the run's "
                     "product and spread over good packets.")


def consumption_report(f, t, **kw):
    rows = []
    qs = m.RunLine.objects.filter(run__date__range=(f, t)).select_related("run__bom__product", "item")
    for l in qs.order_by("run__date", "run_id", "id"):
        rows.append([l.run.ref, l.run.date.isoformat(), l.run.bom.product.name, l.item.name, l.item.unit,
                     qty(l.planned_qty), qty(l.actual_qty), qty(l.actual_qty - l.planned_qty),
                     f"{l.variance_pct}%", "FLAG" if l.flagged else "", qty(l.wastage_qty), money(l.cost)])
    return dict(headers=["Run", "Date", "Product", "Material", "Unit", "Planned", "Actual", "Difference", "Variance",
                         "Flag", "Wastage", "Cost"], rows=rows, totals=None, money_cols=[11],
                note="Flag = variance beyond the BOM tolerance (default 3%).")


def collections(f, t, **kw):
    rows = []
    for p in m.Payment.objects.filter(date__range=(f, t)).select_related("invoice__customer").order_by("date", "id"):
        rows.append([p.date.isoformat(), p.invoice.customer.name, p.invoice.number, money(p.amount), p.mode,
                     p.reference])
    totals = ["Total collected", "", "", money(sum((r[3] for r in rows), ZERO)), "", ""]
    return dict(headers=["Date", "Customer", "Invoice", "Amount", "Mode", "Reference"], rows=rows, totals=totals,
                money_cols=[3])


def outstanding(f, t, **kw):
    """Receivables by customer, aged by invoice date as at the 'to' date."""
    data = defaultdict(lambda: [ZERO, ZERO, ZERO, ZERO])
    for i in m.Invoice.objects.filter(status=m.Invoice.ISSUED, date__lte=t).select_related("customer"):
        due = i.outstanding
        if due <= 0:
            continue
        age = (t - i.date).days
        bucket = 0 if age <= 30 else 1 if age <= 60 else 2 if age <= 90 else 3
        data[i.customer.name][bucket] += due
    rows = [[n, *[money(x) for x in d], money(sum(d, ZERO))] for n, d in sorted(data.items())]
    totals = ["Total", *[money(sum((r[c] for r in rows), ZERO)) for c in range(1, 6)]]
    return dict(headers=["Customer", "0-30 days", "31-60 days", "61-90 days", "Over 90 days", "Total due"],
                rows=rows, totals=totals, money_cols=[1, 2, 3, 4, 5],
                note="Ageing is counted from invoice date to the 'To' date.")


# key -> (title, function, group)
REPORTS = {
    "sales_register": ("Sales register", sales_register, "Sales"),
    "customer_sales": ("Customer-wise sales", customer_sales, "Sales"),
    "product_sales": ("Product-wise sales", product_sales, "Sales"),
    "gst_summary": ("GST summary (GSTR-1 / 3B)", gst_summary, "Sales"),
    "purchase_register": ("Purchase register", purchase_register, "Purchases"),
    "stock_summary": ("Stock summary", stock_summary, "Stock"),
    "stock_ledger": ("Stock ledger", stock_ledger, "Stock"),
    "production_report": ("Production: yield and cost", production_report, "Production"),
    "consumption_report": ("Production: planned vs actual consumption", consumption_report, "Production"),
    "collections": ("Payments and collections", collections, "Receivables"),
    "outstanding": ("Outstanding and ageing", outstanding, "Receivables"),
}
