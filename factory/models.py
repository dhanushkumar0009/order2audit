from decimal import Decimal

from django.conf import settings
from django.db import models
from django.utils import timezone

from .units import UNITS

D = Decimal
UNIT_CHOICES = [(u, u) for u in UNITS]


class Item(models.Model):
    """Anything that has stock: raw material, packaging, or finished good."""
    RAW, PACK, FG = "RAW", "PACK", "FG"
    KINDS = [(RAW, "Raw material"), (PACK, "Packaging"), (FG, "Finished good")]

    name = models.CharField(max_length=100, unique=True)
    kind = models.CharField(max_length=5, choices=KINDS)
    unit = models.CharField(max_length=5, choices=UNIT_CHOICES)  # stock unit
    hsn_code = models.CharField(max_length=10, blank=True)
    gst_rate = models.DecimalField(max_digits=5, decimal_places=2, default=D("5"))
    selling_price = models.DecimalField(max_digits=12, decimal_places=2, default=D("0"))  # FG only
    packets_per_carton = models.PositiveIntegerField(default=20)  # FG only
    avg_cost = models.DecimalField(max_digits=14, decimal_places=4, default=D("0"))  # moving weighted average
    reorder_level = models.DecimalField(max_digits=14, decimal_places=3, default=D("0"))

    class Meta:
        ordering = ["kind", "name"]

    def __str__(self):
        return self.name


class Supplier(models.Model):
    name = models.CharField(max_length=100)
    gstin = models.CharField(max_length=15, blank=True)
    state = models.CharField(max_length=50, default="Tamil Nadu")

    def __str__(self):
        return self.name


class Customer(models.Model):
    RETAILER, DISTRIBUTOR = "RETAILER", "DISTRIBUTOR"
    name = models.CharField(max_length=100)
    kind = models.CharField(max_length=12, choices=[(RETAILER, "Retailer"), (DISTRIBUTOR, "Distributor")],
                            default=RETAILER)
    gstin = models.CharField(max_length=15, blank=True)
    state = models.CharField(max_length=50, default="Tamil Nadu")  # place of supply
    address = models.CharField(max_length=200, blank=True)
    phone = models.CharField(max_length=15, blank=True)

    def __str__(self):
        return self.name


class CustomerPrice(models.Model):
    """Optional customer-specific price. If missing, Item.selling_price is used."""
    customer = models.ForeignKey(Customer, on_delete=models.CASCADE)
    item = models.ForeignKey(Item, on_delete=models.CASCADE)
    price = models.DecimalField(max_digits=12, decimal_places=2)

    class Meta:
        unique_together = ("customer", "item")


# ---------------------------------------------------------------- BOM

class BOM(models.Model):
    """Recipe for one batch of a finished product."""
    product = models.OneToOneField(Item, on_delete=models.CASCADE, limit_choices_to={"kind": Item.FG})
    batch_yield = models.DecimalField(max_digits=10, decimal_places=0)  # packets per batch
    tolerance_pct = models.DecimalField(max_digits=5, decimal_places=2, default=D("3"))

    def __str__(self):
        return f"BOM {self.product.name}"


class BOMLine(models.Model):
    bom = models.ForeignKey(BOM, related_name="lines", on_delete=models.CASCADE)
    item = models.ForeignKey(Item, on_delete=models.PROTECT, limit_choices_to={"kind__in": [Item.RAW, Item.PACK]})
    qty = models.DecimalField(max_digits=14, decimal_places=3)
    unit = models.CharField(max_length=5, choices=UNIT_CHOICES)  # may differ from item.unit; converted when used


# ---------------------------------------------------------------- stock ledger

class StockMovement(models.Model):
    """The stock ledger. Balances are always the sum of these rows. Rows are never edited or deleted."""
    OPENING, PURCHASE, ISSUE, OUTPUT, DISPATCH, RETURN, ADJUST = (
        "OPENING", "PURCHASE", "PROD_ISSUE", "PROD_OUTPUT", "DISPATCH", "CREDIT_NOTE", "ADJUSTMENT")
    SOURCES = [(OPENING, "Opening stock"), (PURCHASE, "Purchase"), (ISSUE, "Production issue"),
               (OUTPUT, "Production output"), (DISPATCH, "Dispatch"), (RETURN, "Credit note return"),
               (ADJUST, "Adjustment")]

    item = models.ForeignKey(Item, on_delete=models.PROTECT, related_name="movements")
    date = models.DateTimeField(default=timezone.now)
    qty = models.DecimalField(max_digits=14, decimal_places=3)  # + in, - out (in the item's stock unit)
    unit_cost = models.DecimalField(max_digits=14, decimal_places=4, default=D("0"))
    source_type = models.CharField(max_length=12, choices=SOURCES)
    source_ref = models.CharField(max_length=30)  # e.g. PUR-0001, RUN-0001, INV/2026-27/0001
    note = models.CharField(max_length=200, blank=True)
    batch_no = models.CharField(max_length=30, blank=True)
    expiry = models.DateField(null=True, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)

    class Meta:
        ordering = ["date", "id"]

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValueError("Stock movements are immutable; post a reversing movement instead.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Stock movements cannot be deleted.")


# ---------------------------------------------------------------- purchases

class Purchase(models.Model):
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT)
    date = models.DateField(default=timezone.localdate)
    bill_no = models.CharField(max_length=30, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)

    @property
    def ref(self):
        return f"PUR-{self.pk:04d}"

    @property
    def taxable(self):
        return sum((l.taxable for l in self.lines.all()), D("0"))

    @property
    def gst(self):
        return sum((l.gst for l in self.lines.all()), D("0"))


class PurchaseLine(models.Model):
    purchase = models.ForeignKey(Purchase, related_name="lines", on_delete=models.CASCADE)
    item = models.ForeignKey(Item, on_delete=models.PROTECT)
    qty = models.DecimalField(max_digits=14, decimal_places=3)  # in the item's stock unit
    rate = models.DecimalField(max_digits=14, decimal_places=4)  # per stock unit, before GST
    gst_rate = models.DecimalField(max_digits=5, decimal_places=2, default=D("5"))
    batch_no = models.CharField(max_length=30, blank=True)
    expiry = models.DateField(null=True, blank=True)

    @property
    def taxable(self):
        return (self.qty * self.rate).quantize(D("0.01"))

    @property
    def gst(self):
        return (self.taxable * self.gst_rate / 100).quantize(D("0.01"))


# ---------------------------------------------------------------- production

class ProductionRun(models.Model):
    POSTED, REVERSED = "POSTED", "REVERSED"
    bom = models.ForeignKey(BOM, on_delete=models.PROTECT)
    date = models.DateField(default=timezone.localdate)
    batches = models.DecimalField(max_digits=8, decimal_places=2, default=D("1"))
    expected_output = models.DecimalField(max_digits=12, decimal_places=0)
    actual_output = models.DecimalField(max_digits=12, decimal_places=0)  # good packets
    labour = models.DecimalField(max_digits=12, decimal_places=2, default=D("0"))
    power_gas = models.DecimalField(max_digits=12, decimal_places=2, default=D("0"))
    other_overhead = models.DecimalField(max_digits=12, decimal_places=2, default=D("0"))
    yield_variance_pct = models.DecimalField(max_digits=8, decimal_places=2, default=D("0"))
    yield_flagged = models.BooleanField(default=False)
    status = models.CharField(max_length=10, default=POSTED)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(default=timezone.now)

    @property
    def ref(self):
        return f"RUN-{self.pk:04d}"

    @property
    def material_cost(self):
        return sum((l.cost for l in self.lines.all()), D("0"))

    @property
    def overhead_cost(self):
        return self.labour + self.power_gas + self.other_overhead

    @property
    def total_cost(self):
        return self.material_cost + self.overhead_cost

    @property
    def cost_per_packet(self):
        if not self.actual_output:
            return D("0")
        return (self.total_cost / self.actual_output).quantize(D("0.01"))

    @property
    def margin(self):
        return self.bom.product.selling_price - self.cost_per_packet

    @property
    def margin_pct(self):
        sp = self.bom.product.selling_price
        return (self.margin / sp * 100).quantize(D("0.01")) if sp else D("0")

    @property
    def any_flag(self):
        return self.yield_flagged or any(l.flagged for l in self.lines.all())


class RunLine(models.Model):
    run = models.ForeignKey(ProductionRun, related_name="lines", on_delete=models.CASCADE)
    item = models.ForeignKey(Item, on_delete=models.PROTECT)
    planned_qty = models.DecimalField(max_digits=14, decimal_places=3)
    actual_qty = models.DecimalField(max_digits=14, decimal_places=3)  # total issued, includes wastage
    wastage_qty = models.DecimalField(max_digits=14, decimal_places=3, default=D("0"))  # damaged / scrapped part
    unit_cost = models.DecimalField(max_digits=14, decimal_places=4)  # moving average at issue time
    variance_pct = models.DecimalField(max_digits=8, decimal_places=2, default=D("0"))
    flagged = models.BooleanField(default=False)

    @property
    def difference(self):
        return self.actual_qty - self.planned_qty

    @property
    def cost(self):
        return (self.actual_qty * self.unit_cost).quantize(D("0.01"))


# ---------------------------------------------------------------- sales

class Order(models.Model):
    SUBMITTED, INVOICED, DISPATCHED, REJECTED, CANCELLED = (
        "SUBMITTED", "INVOICED", "DISPATCHED", "REJECTED", "CANCELLED")
    STATUSES = [(SUBMITTED, "Submitted"), (INVOICED, "Approved & invoiced"), (DISPATCHED, "Dispatched"),
                (REJECTED, "Rejected"), (CANCELLED, "Cancelled")]

    salesman = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="orders")
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT)
    created_at = models.DateTimeField(default=timezone.now)
    status = models.CharField(max_length=10, choices=STATUSES, default=SUBMITTED)
    note = models.CharField(max_length=200, blank=True)
    client_ref = models.CharField(max_length=40, blank=True, db_index=True)  # set by the phone; stops double-sync

    @property
    def ref(self):
        return f"ORD-{self.pk:04d}"

    @property
    def total(self):
        return sum((l.amount for l in self.lines.all()), D("0"))


class OrderLine(models.Model):
    order = models.ForeignKey(Order, related_name="lines", on_delete=models.CASCADE)
    item = models.ForeignKey(Item, on_delete=models.PROTECT)
    qty = models.DecimalField(max_digits=12, decimal_places=0)
    price = models.DecimalField(max_digits=12, decimal_places=2)

    @property
    def amount(self):
        return self.qty * self.price


class Invoice(models.Model):
    ISSUED, CANCELLED = "ISSUED", "CANCELLED"
    fy = models.CharField(max_length=7)  # e.g. 2026-27
    seq = models.PositiveIntegerField()
    order = models.OneToOneField(Order, null=True, on_delete=models.PROTECT, related_name="invoice")
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT)
    date = models.DateField(default=timezone.localdate)
    place_of_supply = models.CharField(max_length=50)
    is_igst = models.BooleanField(default=False)
    taxable = models.DecimalField(max_digits=14, decimal_places=2, default=D("0"))
    cgst = models.DecimalField(max_digits=14, decimal_places=2, default=D("0"))
    sgst = models.DecimalField(max_digits=14, decimal_places=2, default=D("0"))
    igst = models.DecimalField(max_digits=14, decimal_places=2, default=D("0"))
    total = models.DecimalField(max_digits=14, decimal_places=2, default=D("0"))
    status = models.CharField(max_length=10, default=ISSUED)
    dispatched_on = models.DateField(null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)

    class Meta:
        unique_together = ("fy", "seq")

    @property
    def number(self):
        return f"INV/{self.fy}/{self.seq:04d}"

    @property
    def paid(self):
        return sum((p.amount for p in self.payments.all()), D("0"))

    @property
    def outstanding(self):
        return D("0") if self.status == self.CANCELLED else self.total - self.paid


class InvoiceLine(models.Model):
    invoice = models.ForeignKey(Invoice, related_name="lines", on_delete=models.CASCADE)
    item = models.ForeignKey(Item, on_delete=models.PROTECT)
    hsn_code = models.CharField(max_length=10)
    qty = models.DecimalField(max_digits=12, decimal_places=0)
    rate = models.DecimalField(max_digits=12, decimal_places=2)
    taxable = models.DecimalField(max_digits=14, decimal_places=2)
    gst_rate = models.DecimalField(max_digits=5, decimal_places=2)
    cgst = models.DecimalField(max_digits=14, decimal_places=2, default=D("0"))
    sgst = models.DecimalField(max_digits=14, decimal_places=2, default=D("0"))
    igst = models.DecimalField(max_digits=14, decimal_places=2, default=D("0"))


class CreditNote(models.Model):
    """Posted invoices are never deleted. Cancelling one issues a credit note for the full amount."""
    fy = models.CharField(max_length=7)
    seq = models.PositiveIntegerField()
    invoice = models.OneToOneField(Invoice, on_delete=models.PROTECT, related_name="credit_note")
    date = models.DateField(default=timezone.localdate)
    reason = models.CharField(max_length=200)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)

    class Meta:
        unique_together = ("fy", "seq")

    @property
    def number(self):
        return f"CN/{self.fy}/{self.seq:04d}"


class Payment(models.Model):
    invoice = models.ForeignKey(Invoice, related_name="payments", on_delete=models.PROTECT)
    date = models.DateField(default=timezone.localdate)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    mode = models.CharField(max_length=20, default="Cash")
    reference = models.CharField(max_length=50, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)


# ---------------------------------------------------------------- audit

class AuditLog(models.Model):
    at = models.DateTimeField(default=timezone.now)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    action = models.CharField(max_length=30)
    ref = models.CharField(max_length=40)
    detail = models.TextField(blank=True)

    class Meta:
        ordering = ["-at", "-id"]
