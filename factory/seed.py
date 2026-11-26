"""Loads the section 5 master data: items, BOM, customers, supplier, opening stock and one login per role."""
from decimal import Decimal

from django.contrib.auth.models import Group, User

from . import models as m
from . import services as s

D = Decimal
PASSWORD = "demo1234"
ROLES = ["salesman", "admin", "production", "accountant", "owner"]
USERS = [
    # username, role, first name
    ("salesman_a", "salesman", "Salesman A"),
    ("salesman_b", "salesman", "Salesman B"),
    ("admin", "admin", "Factory Admin"),
    ("production", "production", "Production Supervisor"),
    ("accountant", "accountant", "Accountant"),
    ("owner", "owner", "Owner"),
]


def load_master_data():
    """Idempotent: safe to run twice. Returns a dict of the main objects."""
    for r in ROLES:
        Group.objects.get_or_create(name=r)
    users = {}
    for username, role, first in USERS:
        u, created = User.objects.get_or_create(username=username, defaults={"first_name": first})
        if created:
            u.set_password(PASSWORD)
        u.is_staff = role == "admin"          # admin can reach /admin/ to edit masters
        u.is_superuser = role == "admin"
        u.save()
        u.groups.set([Group.objects.get(name=role)])
        users[username] = u

    def item(name, kind, unit, **kw):
        obj, created = m.Item.objects.get_or_create(name=name, defaults=dict(kind=kind, unit=unit, **kw))
        return obj

    flour = item("Flour", m.Item.RAW, "kg", hsn_code="1101", reorder_level=D("50"))
    oil = item("Cooking oil", m.Item.RAW, "L", hsn_code="1512", reorder_level=D("15"))
    spice = item("Salt and spice mix", m.Item.RAW, "kg", hsn_code="0910", reorder_level=D("2"))
    pouch = item("200 g pouch", m.Item.PACK, "pcs", hsn_code="3923", reorder_level=D("200"))
    carton = item("Carton (20 packets)", m.Item.PACK, "pcs", hsn_code="4819", reorder_level=D("10"))
    murukku = item("Murukku 200 g", m.Item.FG, "pkt", hsn_code="21069099", selling_price=D("50"),
                   packets_per_carton=20, gst_rate=D("5"))

    bom, created = m.BOM.objects.get_or_create(product=murukku,
                                               defaults=dict(batch_yield=D("200"), tolerance_pct=D("3")))
    if created:
        for it, qty, unit in [(flour, "40", "kg"), (oil, "10", "L"), (spice, "1.2", "kg"),
                              (pouch, "200", "pcs"), (carton, "10", "pcs")]:
            m.BOMLine.objects.create(bom=bom, item=it, qty=D(qty), unit=unit)

    retailer = m.Customer.objects.get_or_create(
        name="Retailer A", defaults=dict(kind=m.Customer.RETAILER, state="Tamil Nadu",
                                         gstin="33AABCR1234A1Z5", address="Trichy", phone="9000000001"))[0]
    distributor = m.Customer.objects.get_or_create(
        name="Distributor B", defaults=dict(kind=m.Customer.DISTRIBUTOR, state="Karnataka",
                                            gstin="29AABCD5678B1Z2", address="Bengaluru", phone="9000000002"))[0]
    supplier = m.Supplier.objects.get_or_create(
        name="Sri Lakshmi Flour Mills", defaults=dict(state="Tamil Nadu", gstin="33AAACS1111A1Z1"))[0]

    # Opening stock (only once). Opening cost of finished murukku is not given, so we assume Rs 30 a packet.
    if not m.StockMovement.objects.filter(source_type=m.StockMovement.OPENING).exists():
        for it, qty, cost in [(flour, "100", "42"), (oil, "30", "140"), (spice, "5", "200"),
                              (pouch, "500", "2.5"), (carton, "30", "15"), (murukku, "50", "30")]:
            s.set_opening(it, D(qty), D(cost), user=users["admin"])

    return dict(users=users, flour=flour, oil=oil, spice=spice, pouch=pouch, carton=carton, murukku=murukku,
                bom=bom, retailer=retailer, distributor=distributor, supplier=supplier)
