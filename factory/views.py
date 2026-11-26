import datetime
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from functools import wraps
from urllib.parse import quote

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import exports, reports
from . import models as m
from . import services as s
from .units import compatible_units

D = Decimal

# who may open what
ALL = ("salesman", "admin", "production", "accountant", "owner")
OFFICE = ("admin", "owner", "accountant")


def role_of(user):
    g = user.groups.first()
    return g.name if g else ""


def roles(*allowed):
    """Login + role check. Anyone outside `allowed` gets a 403 page."""
    def deco(view):
        @wraps(view)
        @login_required
        def inner(request, *a, **kw):
            if role_of(request.user) not in allowed:
                return HttpResponseForbidden(render(request, "factory/forbidden.html", status=403).content)
            return view(request, *a, **kw)
        return inner
    return deco


def num(request, name, default="0"):
    """Read a Decimal from POST/GET. Blank means default."""
    raw = (request.POST.get(name) or request.GET.get(name) or "").strip()
    try:
        return D(raw or default)
    except InvalidOperation:
        raise s.RuleError(f"'{raw}' is not a number")


def service_worker(request):
    """Service worker for the salesman pages. Served from / so it can cover the whole site."""
    from django.http import HttpResponse
    js = """
const CACHE = 'o2a-v1';
const PAGES = ['/order/new/', '/orders/mine/'];
self.addEventListener('install', e => { self.skipWaiting(); });
self.addEventListener('fetch', e => {
  const url = new URL(e.request.url);
  if (e.request.method !== 'GET') return;
  if (url.pathname.startsWith('/static/') || PAGES.includes(url.pathname)) {
    // network first, fall back to the last copy we saw (so the order form opens with no signal)
    e.respondWith(fetch(e.request).then(r => { const c = r.clone(); caches.open(CACHE).then(x => x.put(e.request, c)); return r; })
      .catch(() => caches.match(e.request)));
  }
});
"""
    resp = HttpResponse(js, content_type="application/javascript")
    resp["Service-Worker-Allowed"] = "/"
    return resp


def home(request):
    if not request.user.is_authenticated:
        return redirect("login")
    r = role_of(request.user)
    return redirect({"salesman": "order_new", "admin": "dashboard", "owner": "dashboard",
                     "production": "run_list", "accountant": "reports"}.get(r, "login"))


# ======================================================================= salesman (mobile)

@roles("salesman")
def order_new(request):
    products = m.Item.objects.filter(kind=m.Item.FG)
    customers = m.Customer.objects.order_by("name")
    if request.method == "POST":
        try:
            customer = get_object_or_404(m.Customer, pk=request.POST.get("customer"))
            lines = [(p, num(request, f"qty_{p.id}")) for p in products]
            order = s.create_order(request.user, customer, lines, note=request.POST.get("note", ""),
                                   client_ref=request.POST.get("client_ref", "")[:40])
            messages.success(request, f"Order {order.ref} submitted for {customer.name}")
            return redirect("my_orders")
        except (s.RuleError, ValueError) as e:
            messages.error(request, str(e))
    return render(request, "factory/order_new.html", {"products": products, "customers": customers})


@roles("salesman")
def my_orders(request):
    orders = m.Order.objects.filter(salesman=request.user).select_related("customer").order_by("-id")[:50]
    return render(request, "factory/my_orders.html", {"orders": orders})


@roles("salesman")
def my_sales(request):
    data = defaultdict(lambda: [0, D("0"), D("0")])
    for o in m.Order.objects.filter(salesman=request.user).exclude(status__in=["REJECTED", "CANCELLED"]):
        d = data[o.customer.name]
        d[0] += 1
        d[1] += sum((l.qty for l in o.lines.all()), D("0"))
        d[2] += o.total
    rows = sorted(([k, *v] for k, v in data.items()), key=lambda r: -r[3])
    return render(request, "factory/my_sales.html", {"rows": rows, "total": sum((r[3] for r in rows), D("0"))})


# ======================================================================= admin: orders, invoices

@roles("admin", "owner")
def order_list(request):
    status = request.GET.get("status", "SUBMITTED")
    qs = m.Order.objects.select_related("customer", "salesman").order_by("-id")
    if status != "ALL":
        qs = qs.filter(status=status)
    return render(request, "factory/order_list.html", {"orders": qs[:100], "status": status,
                                                       "statuses": m.Order.STATUSES})


@roles("admin", "owner")
def order_detail(request, pk):
    order = get_object_or_404(m.Order, pk=pk)
    can_edit = role_of(request.user) == "admin" and order.status == m.Order.SUBMITTED
    if request.method == "POST":
        if not can_edit:
            return HttpResponseForbidden("Not allowed")
        action = request.POST.get("action")
        try:
            changes = {l.id: (num(request, f"qty_{l.id}", str(l.qty)), num(request, f"price_{l.id}", str(l.price)))
                       for l in order.lines.all()}
            if action in ("save", "approve"):
                s.update_order_lines(order, changes, request.user)
            if action == "approve":
                inv = s.approve_order(order, request.user)
                messages.success(request, f"Invoice {inv.number} raised")
                return redirect("invoice_detail", pk=inv.pk)
            elif action == "cut":
                s.cut_to_available(order, request.user)
                messages.info(request, "Quantities reduced to available stock")
            elif action == "reject":
                s.reject_order(order, request.user, request.POST.get("reason", ""))
                messages.info(request, "Order rejected")
                return redirect("order_list")
            elif action == "save":
                messages.success(request, "Changes saved")
        except (s.StockError, s.RuleError) as e:
            messages.error(request, str(e))
        return redirect("order_detail", pk=pk)
    return render(request, "factory/order_detail.html", {
        "order": order, "checks": s.stock_check(order), "can_edit": can_edit,
        "out_of_state": order.customer.state.lower() != "tamil nadu"})


@roles("admin", "owner", "accountant")
def invoice_list(request):
    invs = m.Invoice.objects.select_related("customer").order_by("-date", "-seq")[:100]
    return render(request, "factory/invoice_list.html", {"invoices": invs})


@roles("admin", "owner", "accountant")
def invoice_detail(request, pk):
    inv = get_object_or_404(m.Invoice, pk=pk)
    pdf_url = request.build_absolute_uri(f"/invoices/{inv.pk}/pdf/")
    from django.conf import settings
    text = (f"Invoice {inv.number} from {settings.FACTORY['name']}, amount Rs {inv.total}. "
            f"Download: {pdf_url}")
    return render(request, "factory/invoice_detail.html", {
        "inv": inv, "can_edit": role_of(request.user) == "admin",
        "whatsapp": "https://wa.me/?text=" + quote(text),
        "mailto": f"mailto:?subject={quote('Invoice ' + inv.number)}&body={quote(text)}"})


@roles("admin", "owner", "accountant")
def invoice_pdf(request, pk):
    return exports.invoice_pdf(get_object_or_404(m.Invoice, pk=pk))


@roles("admin")
@require_POST
def invoice_action(request, pk, action):
    inv = get_object_or_404(m.Invoice, pk=pk)
    try:
        if action == "dispatch":
            s.dispatch_invoice(inv, request.user)
            messages.success(request, "Dispatched. Finished-goods stock reduced.")
        elif action == "pay":
            s.record_payment(inv, num(request, "amount"), request.user, mode=request.POST.get("mode", "Cash"),
                             reference=request.POST.get("reference", ""))
            messages.success(request, "Payment recorded")
        elif action == "cancel":
            cn = s.cancel_invoice(inv, request.POST.get("reason", ""), request.user)
            messages.success(request, f"Invoice cancelled with credit note {cn.number}")
        else:
            raise Http404
    except (s.StockError, s.RuleError) as e:
        messages.error(request, str(e))
    return redirect("invoice_detail", pk=pk)


# ======================================================================= production

@roles("production", "admin", "owner")
def purchase_list(request):
    return render(request, "factory/purchase_list.html", {
        "purchases": m.Purchase.objects.select_related("supplier").order_by("-id")[:50]})


@roles("production")
def purchase_new(request):
    items = m.Item.objects.exclude(kind=m.Item.FG)
    if request.method == "POST":
        try:
            supplier = get_object_or_404(m.Supplier, pk=request.POST.get("supplier"))
            lines = []
            for it in items:
                q = num(request, f"qty_{it.id}")
                if q > 0:
                    rate = num(request, f"rate_{it.id}")
                    if rate <= 0:
                        raise s.RuleError(f"Enter a rate for {it.name}")
                    exp = request.POST.get(f"expiry_{it.id}") or None
                    lines.append((it, q, rate, num(request, f"gst_{it.id}", "5"),
                                  request.POST.get(f"batch_{it.id}", ""),
                                  datetime.date.fromisoformat(exp) if exp else None))
            if not lines:
                raise s.RuleError("Enter a quantity for at least one item")
            p = s.record_purchase(supplier, lines, user=request.user, bill_no=request.POST.get("bill_no", ""))
            messages.success(request, f"Purchase {p.ref} recorded; stock updated")
            return redirect("purchase_list")
        except (s.RuleError, ValueError) as e:
            messages.error(request, str(e))
    return render(request, "factory/purchase_new.html", {"items": items, "suppliers": m.Supplier.objects.all()})


@roles("production", "admin", "owner", "accountant")
def run_list(request):
    return render(request, "factory/run_list.html", {
        "runs": m.ProductionRun.objects.select_related("bom__product").order_by("-id")[:50],
        "can_add": role_of(request.user) == "production"})


@roles("production")
def run_new(request):
    boms = m.BOM.objects.select_related("product")
    bom = boms.filter(pk=request.GET.get("bom") or request.POST.get("bom")).first() or boms.first()
    if not bom:
        messages.error(request, "Create a BOM first (admin > masters)")
        return redirect("run_list")
    try:
        batches = D(request.GET.get("batches") or request.POST.get("batches") or "1")
    except InvalidOperation:
        batches = D("1")
    lines = [dict(bl=bl, planned=s.planned_qty(bom, bl, batches)) for bl in bom.lines.select_related("item")]
    expected = bom.batch_yield * batches

    if request.method == "POST" and request.POST.get("action") == "post":
        try:
            actuals = {}
            for l in lines:
                it = l["bl"].item
                actual = num(request, f"actual_{it.id}", str(l["planned"]))
                unit = request.POST.get(f"unit_{it.id}", it.unit)
                actual = s.convert(actual, unit, it.unit, per_carton=bom.product.packets_per_carton) \
                    if unit != it.unit else actual
                waste = num(request, f"waste_{it.id}")
                actuals[it.id] = (actual, waste)
            output = num(request, "actual_output", str(expected))
            run = s.create_run(bom, output, actuals, batches=batches, labour=num(request, "labour"),
                               power_gas=num(request, "power_gas"), other=num(request, "other"), user=request.user)
            if run.any_flag:
                messages.warning(request, f"{run.ref} posted. Variance beyond tolerance, see flags.")
            else:
                messages.success(request, f"{run.ref} posted")
            return redirect("run_detail", pk=run.pk)
        except (s.StockError, s.RuleError, ValueError) as e:
            messages.error(request, str(e))
    bal = s.balances()
    for l in lines:
        l["stock"] = bal[l["bl"].item_id]
        l["units"] = compatible_units(l["bl"].item.unit)
    return render(request, "factory/run_new.html", {"boms": boms, "bom": bom, "batches": batches.normalize(),
                                                    "lines": lines, "expected": expected})


@roles("production", "admin", "owner", "accountant")
def run_detail(request, pk):
    run = get_object_or_404(m.ProductionRun, pk=pk)
    if request.method == "POST":
        if role_of(request.user) not in ("production", "admin"):
            return HttpResponseForbidden("Not allowed")
        try:
            s.add_overheads(run, num(request, "labour"), num(request, "power_gas"), num(request, "other"),
                            request.user)
            messages.success(request, f"Overheads added. Cost per packet is now Rs {run.cost_per_packet}")
        except s.RuleError as e:
            messages.error(request, str(e))
        return redirect("run_detail", pk=pk)
    logs = m.AuditLog.objects.filter(ref=run.ref)
    return render(request, "factory/run_detail.html", {
        "run": run, "logs": logs, "can_add": role_of(request.user) in ("production", "admin")})


@roles("production", "admin", "owner", "accountant")
def stock(request):
    bal = s.balances()
    rows = [dict(item=i, bal=bal[i.id], value=bal[i.id] * i.avg_cost,
                 low=bool(i.reorder_level) and bal[i.id] <= i.reorder_level)
            for i in m.Item.objects.all()]
    return render(request, "factory/stock.html", {"rows": rows})


# ======================================================================= dashboard, reports, audit

@roles("admin", "owner")
def dashboard(request):
    today = timezone.localdate()
    bal = s.balances()
    items = m.Item.objects.all()
    low = [(i, bal[i.id]) for i in items if i.reorder_level and bal[i.id] <= i.reorder_level]
    runs = list(m.ProductionRun.objects.select_related("bom__product").order_by("-id")[:5])
    flagged = [r for r in runs if r.any_flag]
    customers = m.Customer.objects.all()
    dues = sorted(((c, s.customer_outstanding(c)) for c in customers), key=lambda x: -x[1])
    dues = [d for d in dues if d[1] > 0]
    todays = m.Order.objects.filter(created_at__date=today)
    latest_cost = {}
    for r in m.ProductionRun.objects.select_related("bom__product").order_by("id"):
        latest_cost[r.bom.product] = r
    return render(request, "factory/dashboard.html", {
        "today_count": todays.count(), "today_value": sum((o.total for o in todays), D("0")),
        "pending": m.Order.objects.filter(status=m.Order.SUBMITTED).count(),
        "fg": [(i, bal[i.id]) for i in items if i.kind == m.Item.FG], "low": low, "flagged": flagged,
        "dues": dues, "dues_total": sum((d[1] for d in dues), D("0")), "latest_cost": latest_cost.items()})


def _dates(request):
    today = timezone.localdate()
    try:
        f = datetime.date.fromisoformat(request.GET.get("from", ""))
    except ValueError:
        f = today.replace(day=1)
    try:
        t = datetime.date.fromisoformat(request.GET.get("to", ""))
    except ValueError:
        t = today
    return f, t


@roles("admin", "owner", "accountant", "production")
def report_index(request):
    groups = defaultdict(list)
    for key, (title, _fn, group) in reports.REPORTS.items():
        groups[group].append((key, title))
    return render(request, "factory/report_index.html", {"groups": dict(groups)})


@roles("admin", "owner", "accountant", "production")
def report_view(request, key):
    if key not in reports.REPORTS:
        raise Http404
    role = role_of(request.user)
    title, fn, group = reports.REPORTS[key]
    if role == "production" and group not in ("Stock", "Production"):
        return HttpResponseForbidden(render(request, "factory/forbidden.html", status=403).content)
    f, t = _dates(request)
    item = request.GET.get("item") or None
    rep = fn(f, t, item=item)
    fmt = request.GET.get("fmt")
    if fmt == "csv":
        return exports.report_csv(title, rep, f, t)
    if fmt == "xlsx":
        return exports.report_xlsx(title, rep, f, t)
    if fmt == "pdf":
        return exports.report_pdf(title, rep, f, t)
    query = f"from={f}&to={t}" + (f"&item={item}" if item else "")
    return render(request, "factory/report.html", {
        "key": key, "title": title, "rep": rep, "f": f, "t": t, "query": query, "item": item,
        "items": m.Item.objects.all() if key == "stock_ledger" else None})


@roles("admin", "owner", "accountant")
def audit_log(request):
    return render(request, "factory/audit.html", {"logs": m.AuditLog.objects.select_related("user")[:300]})
