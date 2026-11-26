"""Business logic. Views, seed data, tests and the benchmark command all go through these functions,
so the rules (stock ledger, variance, GST, numbering) live in exactly one place.

Money and quantities are Decimal everywhere. Money is rounded half-up to 2 places only when it is posted.
"""
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP

from django.conf import settings
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from . import models as m
from .units import convert

D = Decimal


class StockError(Exception):
    """Raised when an action would take stock below zero or an order cannot be met."""


class RuleError(Exception):
    """Raised when a business rule is broken (wrong status, overpayment, ...)."""


def q2(x):
    return D(x).quantize(D("0.01"), rounding=ROUND_HALF_UP)


def q3(x):
    return D(x).quantize(D("0.001"), rounding=ROUND_HALF_UP)


def audit(user, action, ref, detail=""):
    m.AuditLog.objects.create(user=user, action=action, ref=ref, detail=detail)


# ======================================================================= stock ledger

def balances():
    """{item_id: balance}. Always derived from the ledger, summed in Python so Decimals stay exact."""
    totals = defaultdict(lambda: D("0"))
    for item_id, qty in m.StockMovement.objects.values_list("item_id", "qty"):
        totals[item_id] += qty
    return totals


def balance(item):
    return sum(m.StockMovement.objects.filter(item=item).values_list("qty", flat=True), D("0"))


def post_movement(item, qty, source_type, source_ref, unit_cost=None, user=None, note="", batch_no="",
                  expiry=None, date=None):
    return m.StockMovement.objects.create(
        item=item, qty=q3(qty), unit_cost=item.avg_cost if unit_cost is None else unit_cost,
        source_type=source_type, source_ref=source_ref, note=note, batch_no=batch_no, expiry=expiry,
        user=user, date=date or timezone.now())


def receive(item, qty, rate, source_type, source_ref, user=None, note="", batch_no="", expiry=None):
    """Stock in. Updates the moving weighted-average cost of the item, then posts the movement."""
    qty, rate = D(qty), D(rate)
    on_hand = balance(item)
    if on_hand + qty > 0:
        new_avg = ((max(on_hand, D("0")) * item.avg_cost) + qty * rate) / (max(on_hand, D("0")) + qty)
    else:
        new_avg = rate
    item.avg_cost = new_avg.quantize(D("0.0001"), rounding=ROUND_HALF_UP)
    item.save(update_fields=["avg_cost"])
    return post_movement(item, qty, source_type, source_ref, unit_cost=rate, user=user, note=note,
                         batch_no=batch_no, expiry=expiry)


def issue(item, qty, source_type, source_ref, user=None, note=""):
    """Stock out at the current average cost. Refuses to go below zero."""
    qty = D(qty)
    if balance(item) < qty:
        raise StockError(f"Not enough {item.name}: have {balance(item).normalize()}, need {qty.normalize()}")
    return post_movement(item, -qty, source_type, source_ref, unit_cost=item.avg_cost, user=user, note=note)


def set_opening(item, qty, cost, user=None):
    return receive(item, qty, cost, m.StockMovement.OPENING, "OPENING", user=user, note="Opening balance")


@transaction.atomic
def adjust_stock(item, qty_change, reason, user=None):
    """Manual stock adjustment (e.g. physical count difference). Always logged."""
    qty_change = D(qty_change)
    if qty_change < 0 and balance(item) + qty_change < 0:
        raise StockError("Adjustment would make stock negative")
    post_movement(item, qty_change, m.StockMovement.ADJUST, "ADJ", user=user, note=reason)
    audit(user, "STOCK_ADJUST", item.name, f"{qty_change} {item.unit}: {reason}")


# ======================================================================= purchases

@transaction.atomic
def record_purchase(supplier, lines, user=None, bill_no="", date=None):
    """lines: [(item, qty, rate, gst_rate, batch_no, expiry)]. Qty and rate are in the item's stock unit."""
    purchase = m.Purchase.objects.create(supplier=supplier, bill_no=bill_no, created_by=user,
                                         date=date or timezone.localdate())
    for item, qty, rate, gst_rate, batch_no, expiry in lines:
        m.PurchaseLine.objects.create(purchase=purchase, item=item, qty=qty, rate=rate, gst_rate=gst_rate,
                                      batch_no=batch_no, expiry=expiry)
        receive(item, qty, rate, m.StockMovement.PURCHASE, purchase.ref, user=user,
                batch_no=batch_no, expiry=expiry)
    audit(user, "PURCHASE", purchase.ref, f"{supplier.name}, {len(lines)} lines")
    return purchase


# ======================================================================= production

def planned_qty(bom, bom_line, batches):
    """BOM quantity for the given number of batches, converted into the item's stock unit."""
    per_batch = convert(bom_line.qty, bom_line.unit, bom_line.item.unit, per_carton=bom.product.packets_per_carton)
    return per_batch * D(batches)


def variance_pct(planned, actual):
    if not planned:
        return D("0")
    return ((D(actual) - D(planned)) / D(planned) * 100).quantize(D("0.01"), rounding=ROUND_HALF_UP)


@transaction.atomic
def create_run(bom, actual_output, actuals=None, batches=1, labour=0, power_gas=0, other=0, user=None, date=None):
    """Post a production run.

    actuals: {item_id: (actual_qty_issued, wastage_qty)}. Items not listed are issued exactly as per BOM.
    Raw/packaging stock goes down, finished-goods stock goes up, variances are worked out and flagged.
    """
    actuals = actuals or {}
    batches = D(batches)
    expected = bom.batch_yield * batches
    tol = bom.tolerance_pct

    plan = []
    shortages = []
    for bl in bom.lines.select_related("item"):
        planned = planned_qty(bom, bl, batches)
        actual, waste = actuals.get(bl.item_id, (planned, D("0")))
        actual, waste = D(actual), D(waste)
        if balance(bl.item) < actual:
            shortages.append(f"{bl.item.name}: need {actual.normalize()}, have {balance(bl.item).normalize()}")
        plan.append((bl, planned, actual, waste))
    if shortages:
        raise StockError("Not enough stock to issue: " + "; ".join(shortages))

    yv = variance_pct(expected, actual_output)
    run = m.ProductionRun.objects.create(
        bom=bom, batches=batches, expected_output=expected, actual_output=actual_output,
        labour=labour, power_gas=power_gas, other_overhead=other, yield_variance_pct=yv,
        yield_flagged=abs(yv) > tol, created_by=user, date=date or timezone.localdate())

    for bl, planned, actual, waste in plan:
        vp = variance_pct(planned, actual)
        mv = issue(bl.item, actual, m.StockMovement.ISSUE, run.ref, user=user,
                   note=f"Issued to {bom.product.name}")
        m.RunLine.objects.create(run=run, item=bl.item, planned_qty=planned, actual_qty=actual,
                                 wastage_qty=waste, unit_cost=mv.unit_cost, variance_pct=vp,
                                 flagged=abs(vp) > tol)

    # finished goods in, valued at material + overhead cost per good packet
    cpp = (run.total_cost / D(actual_output)) if D(actual_output) else D("0")
    receive(bom.product, actual_output, cpp, m.StockMovement.OUTPUT, run.ref, user=user,
            note=f"Produced {bom.product.name}")
    audit(user, "RUN_CREATE", run.ref,
          f"{bom.product.name}: expected {expected}, actual {actual_output}, yield var {yv}%")
    return run


@transaction.atomic
def add_overheads(run, labour=0, power_gas=0, other=0, user=None):
    """Add labour / power / other overheads to a run (they are often known after the run). Logged."""
    run.labour += D(labour)
    run.power_gas += D(power_gas)
    run.other_overhead += D(other)
    run.save(update_fields=["labour", "power_gas", "other_overhead"])
    audit(user, "RUN_OVERHEAD", run.ref, f"labour +{labour}, power/gas +{power_gas}, other +{other}; "
          f"cost/packet now {run.cost_per_packet}")
    return run


# ======================================================================= orders and invoices

def fy_of(date):
    year = date.year if date.month >= 4 else date.year - 1
    return f"{year}-{str(year + 1)[-2:]}"


def price_for(customer, item):
    cp = m.CustomerPrice.objects.filter(customer=customer, item=item).first()
    return cp.price if cp else item.selling_price


@transaction.atomic
def create_order(salesman, customer, lines, note="", client_ref=""):
    """lines: [(item, qty)]. Price comes from the customer price or the price list.
    client_ref is a unique id made on the phone: if the same order is sent twice (weak network, retry),
    the second call returns the first order instead of creating a duplicate."""
    if client_ref:
        existing = m.Order.objects.filter(salesman=salesman, client_ref=client_ref).first()
        if existing:
            return existing
    merged = defaultdict(lambda: D("0"))
    for item, qty in lines:
        if D(qty) > 0:
            merged[item] += D(qty)
    if not merged:
        raise RuleError("Add at least one product with a quantity")
    order = m.Order.objects.create(salesman=salesman, customer=customer, note=note, client_ref=client_ref)
    for item, qty in merged.items():
        m.OrderLine.objects.create(order=order, item=item, qty=qty, price=price_for(customer, item))
    audit(salesman, "ORDER_CREATE", order.ref, f"{customer.name}, {len(merged)} lines")
    return order


def stock_check(order):
    """For each line: stock available, and the shortage (0 if covered)."""
    bal = balances()
    rows = []
    for line in order.lines.select_related("item"):
        have = bal[line.item_id]
        rows.append({"line": line, "available": have, "shortage": max(line.qty - have, D("0"))})
    return rows


@transaction.atomic
def update_order_lines(order, changes, user):
    """changes: {line_id: (qty, price)}. Admin may edit quantity and price before approval."""
    if order.status != m.Order.SUBMITTED:
        raise RuleError("Only submitted orders can be edited")
    for line in order.lines.all():
        if line.id in changes:
            qty, price = changes[line.id]
            if (D(qty), D(price)) != (line.qty, line.price):
                audit(user, "ORDER_EDIT", order.ref,
                      f"{line.item.name}: qty {line.qty}->{qty}, price {line.price}->{price}")
                line.qty, line.price = D(qty), D(price)
                line.save()
    order.lines.filter(qty__lte=0).delete()


@transaction.atomic
def cut_to_available(order, user):
    """Reduce each line to what is in stock (used when stock is short)."""
    for row in stock_check(order):
        if row["shortage"] > 0:
            audit(user, "ORDER_EDIT", order.ref,
                  f"{row['line'].item.name}: qty {row['line'].qty}->{max(row['available'], D('0'))} (cut to stock)")
            row["line"].qty = max(row["available"], D("0"))
            row["line"].save()
    order.lines.filter(qty__lte=0).delete()


def compute_tax(taxable, rate, igst):
    """Returns (cgst, sgst, igst) rounded half-up to paise. Intra-state splits the GST equally."""
    if igst:
        return D("0"), D("0"), q2(D(taxable) * D(rate) / 100)
    half = q2(D(taxable) * D(rate) / 200)
    return half, half, D("0")


def _next_seq(model, fy):
    return (model.objects.filter(fy=fy).aggregate(x=Max("seq"))["x"] or 0) + 1


@transaction.atomic
def approve_order(order, user):
    """Approve = check stock, then raise the GST invoice. Stock is reduced later, on dispatch."""
    if order.status != m.Order.SUBMITTED:
        raise RuleError("Order is not waiting for approval")
    short = [r for r in stock_check(order) if r["shortage"] > 0]
    if short:
        raise StockError("Insufficient finished-goods stock: " + "; ".join(
            f"{r['line'].item.name} short by {r['shortage'].normalize()} (available {r['available'].normalize()})"
            for r in short))

    today = timezone.localdate()
    fy = fy_of(today)
    customer = order.customer
    is_igst = customer.state.strip().lower() != settings.FACTORY["state"].lower()
    inv = m.Invoice.objects.create(
        fy=fy, seq=_next_seq(m.Invoice, fy), order=order, customer=customer, date=today,
        place_of_supply=customer.state, is_igst=is_igst, created_by=user)
    t_taxable = t_cgst = t_sgst = t_igst = D("0")
    for line in order.lines.select_related("item"):
        taxable = q2(line.qty * line.price)
        cgst, sgst, igst = compute_tax(taxable, line.item.gst_rate, is_igst)
        m.InvoiceLine.objects.create(invoice=inv, item=line.item, hsn_code=line.item.hsn_code, qty=line.qty,
                                     rate=line.price, taxable=taxable, gst_rate=line.item.gst_rate,
                                     cgst=cgst, sgst=sgst, igst=igst)
        t_taxable += taxable
        t_cgst += cgst
        t_sgst += sgst
        t_igst += igst
    inv.taxable, inv.cgst, inv.sgst, inv.igst = t_taxable, t_cgst, t_sgst, t_igst
    inv.total = t_taxable + t_cgst + t_sgst + t_igst
    inv.save()
    order.status = m.Order.INVOICED
    order.save(update_fields=["status"])
    audit(user, "INVOICE_CREATE", inv.number, f"{order.ref} for {customer.name}, total {inv.total}")
    return inv


@transaction.atomic
def reject_order(order, user, reason=""):
    if order.status != m.Order.SUBMITTED:
        raise RuleError("Only submitted orders can be rejected")
    order.status = m.Order.REJECTED
    order.save(update_fields=["status"])
    audit(user, "ORDER_REJECT", order.ref, reason)


@transaction.atomic
def dispatch_invoice(invoice, user, date=None):
    """Dispatch reduces finished-goods stock."""
    if invoice.status != m.Invoice.ISSUED:
        raise RuleError("Cancelled invoices cannot be dispatched")
    if invoice.dispatched_on:
        raise RuleError("Already dispatched")
    for line in invoice.lines.select_related("item"):
        issue(line.item, line.qty, m.StockMovement.DISPATCH, invoice.number, user=user,
              note=f"Sold to {invoice.customer.name}")
    invoice.dispatched_on = date or timezone.localdate()
    invoice.save(update_fields=["dispatched_on"])
    if invoice.order:
        invoice.order.status = m.Order.DISPATCHED
        invoice.order.save(update_fields=["status"])
    audit(user, "DISPATCH", invoice.number, invoice.customer.name)


@transaction.atomic
def cancel_invoice(invoice, reason, user):
    """Cancel by issuing a credit note. The invoice row stays. If goods were dispatched they come back to stock."""
    if invoice.status == m.Invoice.CANCELLED:
        raise RuleError("Invoice is already cancelled")
    if invoice.payments.exists():
        raise RuleError("Payments exist against this invoice; refund them before cancelling")
    if not reason.strip():
        raise RuleError("A reason is required")
    today = timezone.localdate()
    fy = fy_of(today)
    cn = m.CreditNote.objects.create(fy=fy, seq=_next_seq(m.CreditNote, fy), invoice=invoice, reason=reason,
                                     amount=invoice.total, created_by=user)
    if invoice.dispatched_on:
        for line in invoice.lines.select_related("item"):
            post_movement(line.item, line.qty, m.StockMovement.RETURN, cn.number, user=user,
                          note=f"Goods returned, {invoice.number} cancelled")
    invoice.status = m.Invoice.CANCELLED
    invoice.save(update_fields=["status"])
    if invoice.order:
        invoice.order.status = m.Order.CANCELLED
        invoice.order.save(update_fields=["status"])
    audit(user, "INVOICE_CANCEL", invoice.number, f"credit note {cn.number}: {reason}")
    return cn


@transaction.atomic
def record_payment(invoice, amount, user, mode="Cash", reference="", date=None):
    amount = q2(amount)
    if invoice.status != m.Invoice.ISSUED:
        raise RuleError("Cannot take payment against a cancelled invoice")
    if amount <= 0:
        raise RuleError("Amount must be positive")
    if amount > invoice.outstanding:
        raise RuleError(f"Amount is more than the outstanding {invoice.outstanding}")
    pay = m.Payment.objects.create(invoice=invoice, amount=amount, mode=mode, reference=reference,
                                   created_by=user, date=date or timezone.localdate())
    audit(user, "PAYMENT", invoice.number, f"{amount} by {mode}")
    return pay


def customer_outstanding(customer):
    return sum((i.outstanding for i in m.Invoice.objects.filter(customer=customer, status=m.Invoice.ISSUED)),
               D("0"))
