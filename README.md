# Order-to-Audit: small food manufacturer prototype
**Live demo:** https://order2audit.onrender.com (logins below; password `demo1234`; the free host sleeps when idle, so the first load can take about a minute)

One system that takes a snack factory from a salesman's order to the auditor's monthly reports.
Every transaction is entered once, at its source, and flows into stock, production, costing and accounts.

Built for the Winter Internship shortlisting task, Centre for Digital Infrastructure, NIT Tiruchirappalli.

## Run it

**With Docker** (one command):

```
docker compose up --build
```

**Without Docker** (needs Python 3.12+; tested on 3.13):

```
./run.sh
```

Both create the database, load the section 5 master data and start the app at <http://localhost:8000>.

> Note: I could test the non-Docker route from a fresh clone, but the Docker daemon was not available where I built this,
> so `docker compose up` is written but **not tested**. `./run.sh` is the tested route.

**Test logins** (password for all: `demo1234`)

| Username | Role | What it can do |
| --- | --- | --- |
| `salesman_a`, `salesman_b` | Salesman (use on a phone) | Place orders, see own orders and customer-wise sales |
| `admin` | Factory admin | Verify and edit orders, GST invoices, dispatch, payments, credit notes, masters at `/admin/` |
| `production` | Production supervisor | Purchases (receipts), production runs, stock |
| `accountant` | Accountant / auditor | Read-only: all reports, invoices, stock, audit trail |
| `owner` | Owner | Read-only dashboard, orders, invoices, stock, reports |

**Re-run the benchmark yourself**

```
python manage.py run_benchmark      # wipes the DB, loads master data, runs steps 1-8, prints every check
python manage.py seed_demo          # only loads the master data, so you can do the steps by hand in the UI
python manage.py test factory       # 31 tests, including the benchmark and the GST / unit maths
```

## Stack and why

Django 6 + SQLite + server-rendered Bootstrap pages (a responsive web app that also works offline for order entry).
I picked Django because login, roles, the admin screens for master data, migrations and a `Decimal` type are built in, so my time
went into the ledger, BOM and tax logic, which is what the task is about. A plain responsive web app avoids two codebases
and works on the salesman's phone and the admin's desktop. SQLite is a real SQL database with constraints and transactions
and keeps the run command to one line. Moving to PostgreSQL is a settings change.

## What I built, against the section 6 tiers

**Must have: all done**
- Login with 5 roles (salesman, admin, production, accountant, owner). Each role only sees its own screens, and the server returns 403 for others (tested).
- Product, customer, supplier, raw-material and BOM masters (Django admin for the admin role).
- Mobile-friendly order entry, then admin approval with edit of quantity and price.
- GST invoice as PDF (GSTIN, HSN, taxable value, CGST/SGST or IGST by place of supply, numbering per financial year, amount in words).
- Production run that updates raw, packaging and finished-goods stock automatically.
- Planned vs actual consumption and yield, with variance flagged beyond a tolerance.
- Stock summary and stock ledger. Sales register and stock report export to CSV, Excel and PDF.

**Should have: all done**
- Purchases and supplier records. Payments, outstanding and ageing. Cost per packet with overheads and margin.
- GST summary (HSN and rate-wise, split intra/inter-state, maps to GSTR-1 table 12 and GSTR-3B 3.1(a)).
- Variance alerts (on the run page, the dashboard and the reports). Owner dashboard.

**Also built**
- Audit trail screen: every order edit, invoice, cancellation, run, overhead change, adjustment and payment, with user and time.
- Invoices are never deleted: cancelling issues a credit note and returns dispatched goods to stock.
- Unit conversion (kg, g, litre, ml, piece, packet, carton), including cartons of packets.
- Customer-specific prices (model and pricing logic; maintained in `/admin/`).
- Reorder levels and low-stock alerts for raw and packaging materials.
- **Offline order capture:** if the phone has no signal, the order is saved on the phone and sent automatically when the
  network returns. Each order carries a unique id so a retry cannot create a duplicate. The order form also opens
  offline (service worker). Tested in a real browser with the network switched off and on.
- WhatsApp and email share links on the invoice.
- Batch number and expiry are captured on purchase receipts and stored on the ledger movement.

## Benchmark results (section 5)

All 18 checks pass. Run `python manage.py run_benchmark` to see them printed.

| Check | Expected | Mine |
| --- | --- | --- |
| Flour closing balance | 120 kg | 120 kg |
| Oil closing balance | 19.5 L | 19.5 L |
| Pouches closing balance | 306 | 306 |
| Finished goods after run | 238 | 238 |
| Finished goods after Retailer A dispatch | 88 | 88 |
| Yield variance | 188 vs 200, −6%, flagged | −6.00%, flagged |
| Oil consumption variance | +5%, flagged | +5.00%, flagged |
| Retailer A invoice | ₹7,500 + ₹187.50 + ₹187.50 = ₹7,875 | same |
| Retailer A outstanding | ₹3,875 | ₹3,875 |
| Distributor B order | shortage of 32, IGST if invoiced | order blocked, short by 32, customer is in Karnataka so IGST applies |
| **Cost per packet** | my figure | **₹31.14** (margin ₹18.86, 37.7%) |

**Cost per packet, worked out** (method: moving weighted-average cost; all run overheads charged to the run's product and spread over good packets):

| Item | Working | ₹ |
| --- | --- | --- |
| Flour | 40 kg × 43.125 (weighted average of 100 kg @ 42 and 60 kg @ 45) | 1,725.00 |
| Cooking oil | 10.5 L × 140 | 1,470.00 |
| Salt and spice mix | 1.2 kg × 200 | 240.00 |
| Pouches | 194 × 2.50 (188 good + 6 damaged) | 485.00 |
| Cartons | 9 × 15 | 135.00 |
| Labour + gas/power | 1,200 + 600 | 1,800.00 |
| **Total** | | **5,855.00** |
| **Per good packet** | 5,855 ÷ 188 | **31.14** |

If I had used FIFO, flour would cost 40 × 42 = 1,680, giving ₹5,810 in total and ₹30.90 per packet. Damaged pouches and
the shortfall in packets are a real cost, so they stay in the total and are spread over good packets only.

**Things you might notice in my output that the task table does not mention**
- **Cartons are flagged (−10%).** The run used 9 cartons against the BOM's 10. This is what the scenario says, and the
  system is right to flag it: 188 packets only need 9.4 cartons, so the BOM's 10 is the whole batch of 200.
- **Pouches show −3.00% and are not flagged.** 194 used against 200 planned is exactly at the 3% tolerance. A flag needs the
  variance to be *beyond* tolerance. The 6 damaged pouches are recorded as wastage on that line.
- **Closing carton balance is 21** (30 − 9). The task did not list it, but it follows from the scenario.

## Assumptions

- Opening cost of the 50 packets of finished murukku was not given. I assumed ₹30 a packet. It only affects the stock value
  of the old packets, not the cost per packet of the new run or any benchmark number.
- HSN 21069099 for murukku, and 5% GST as the exercise says (real rates for snacks vary by product).
- The factory's GSTIN and address on the invoice are placeholders (`FACTORY` in `config/settings.py`). Customer and supplier GSTINs in the seed data are made up.
- The factory is in Tamil Nadu: a customer in another state is billed IGST, otherwise CGST + SGST split equally.
- Stock is reduced on **dispatch**, not on invoice. The stock check at approval compares the order with current stock; it does not
  reserve stock between two pending orders.
- Invoice date is the day it is raised. Financial year runs April to March (`INV/2026-27/0001`).
- Variance tolerance is 3% per product (BOM setting). A flag means the absolute variance is strictly more than the tolerance.

## Known gaps (what I did not do, and what I would do next)

- **Docker not tested** (see above). Settings use `DEBUG=1` so Django serves the static files; a real deployment needs gunicorn, WhiteNoise and a real `SECRET_KEY`.
- **Finished-goods valuation is not revised when overheads are added after a run.** The run's cost per packet is updated (that is the costing output), but the finished packets already in stock keep the cost they had when the run was saved.
- **Production runs cannot be edited or reversed**, only topped up with overheads. A wrong run needs a stock adjustment. Orders can be edited before approval, and posted invoices only by cancel-and-reissue, all logged.
- **Cancelling an invoice is always for the full amount** (no partial dispatch, partial credit note or return of part of an order).
- **Batch and expiry are recorded but not enforced:** no first-expiry-first-out on dispatch, and production output does not create new batches.
- **Shared monthly overheads** are not allocated across products; each run's overheads go to that run's product.
- **GST report:** cancelled invoices are left out of the month's figures instead of showing the credit note in the month it was issued. For a cancellation in a later month, the GSTR-1 credit-note table would also be needed.
- Not built: Tally export, e-invoice / e-way bill, GPS visit log, production planning from pending orders, Tamil interface, password reset, per-salesman customer lists.
- Money is exact (`Decimal`, rounded half-up to paise when posted). Stock balances are summed in Python from the ledger (exact, but would need a database aggregate at large volumes).

## Tests

`python manage.py test factory` runs 31 tests: unit conversion, GST rounding and place-of-supply, financial-year rollover, the
whole section 5 scenario, invoice cancellation with credit note, duplicate-safe offline sync, ledger immutability, role access
for every role on every screen, and that every report renders and exports to CSV, Excel and PDF.

## Layout

```
config/                 Django settings and URLs
factory/models.py       Data model
factory/services.py     All business rules (ledger, BOM runs, variance, orders, GST invoices, payments, credit notes)
factory/units.py        Exact unit conversion
factory/reports.py      Auditor reports (one function each; feed the screen and all three exports)
factory/exports.py      CSV, Excel, PDF and the GST invoice PDF
factory/views.py        Role-checked screens
factory/seed.py         Section 5 master data and logins
factory/benchmark.py    The section 5 scenario as code
factory/static/         Bootstrap (bundled, no CDN) and the offline-order script
DESIGN.md               Design note: data model, stock and BOM maths, costing
```
