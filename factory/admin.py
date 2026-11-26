"""Masters are maintained in the Django admin by the 'admin' role (items, customers, suppliers, BOM, prices)."""
from django.contrib import admin

from . import models as m


class BOMLineInline(admin.TabularInline):
    model = m.BOMLine
    extra = 1


@admin.register(m.BOM)
class BOMAdmin(admin.ModelAdmin):
    list_display = ("product", "batch_yield", "tolerance_pct")
    inlines = [BOMLineInline]


@admin.register(m.Item)
class ItemAdmin(admin.ModelAdmin):
    list_display = ("name", "kind", "unit", "hsn_code", "gst_rate", "selling_price", "avg_cost", "reorder_level")
    list_filter = ("kind",)
    readonly_fields = ("avg_cost",)   # cost is maintained by the ledger, never typed in


@admin.register(m.Customer)
class CustomerAdmin(admin.ModelAdmin):
    list_display = ("name", "kind", "state", "gstin")


admin.site.register(m.Supplier)
admin.site.register(m.CustomerPrice)
