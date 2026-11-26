from django.contrib.auth import views as auth_views
from django.urls import path

from . import views as v

urlpatterns = [
    path("", v.home, name="home"),
    path("sw.js", v.service_worker, name="sw"),
    path("login/", auth_views.LoginView.as_view(template_name="factory/login.html"), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),

    # salesman
    path("order/new/", v.order_new, name="order_new"),
    path("orders/mine/", v.my_orders, name="my_orders"),
    path("sales/mine/", v.my_sales, name="my_sales"),

    # admin desk
    path("orders/", v.order_list, name="order_list"),
    path("orders/<int:pk>/", v.order_detail, name="order_detail"),
    path("invoices/", v.invoice_list, name="invoice_list"),
    path("invoices/<int:pk>/", v.invoice_detail, name="invoice_detail"),
    path("invoices/<int:pk>/pdf/", v.invoice_pdf, name="invoice_pdf"),
    path("invoices/<int:pk>/<str:action>/", v.invoice_action, name="invoice_action"),

    # production floor
    path("purchases/", v.purchase_list, name="purchase_list"),
    path("purchases/new/", v.purchase_new, name="purchase_new"),
    path("runs/", v.run_list, name="run_list"),
    path("runs/new/", v.run_new, name="run_new"),
    path("runs/<int:pk>/", v.run_detail, name="run_detail"),
    path("stock/", v.stock, name="stock"),

    # owner / accounts
    path("dashboard/", v.dashboard, name="dashboard"),
    path("reports/", v.report_index, name="reports"),
    path("reports/<str:key>/", v.report_view, name="report"),
    path("audit/", v.audit_log, name="audit"),
]
