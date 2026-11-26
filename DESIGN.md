# Design note

## 1. Data model

```mermaid
erDiagram
    Item ||--o{ StockMovement : "ledger rows"
    Item ||--o| BOM : "finished good has one"
    BOM ||--|{ BOMLine : "recipe per batch"
    Item ||--o{ BOMLine : "material"
    BOM ||--o{ ProductionRun : "made from"
    ProductionRun ||--|{ RunLine : "planned vs actual"
    Supplier ||--o{ Purchase : ""
    Purchase ||--|{ PurchaseLine : ""
    Customer ||--o{ Order : ""
    Order ||--|{ OrderLine : ""
    Order ||--o| Invoice : "approved becomes"
    Invoice ||--|{ InvoiceLine : ""
    Invoice ||--o| CreditNote : "cancel = credit note"
    Invoice ||--o{ Payment : ""
    StockMovement }o--|| Document : "source_ref"
```

`Document` is not a table: `StockMovement.source_type` + `source_ref` name the purchase (`PUR-0001`), run (`RUN-0001`),
invoice (`INV/2026-27/0001`), credit note or adjustment that caused the row. `AuditLog` records who did what and when.

Key tables:
- **Item**: raw material, packaging or finished good, with its stock unit, HSN, GST rate, price and moving-average cost.
- **StockMovement** (the ledger): item, signed quantity, unit cost, source type and reference, user, time, optional batch and expiry.
- **BOM / BOMLine**: units per batch (200 packets), tolerance (3%), and each material's quantity and unit.
- **ProductionRun / RunLine**: expected and actual output, overheads, and for every material the planned quantity, actual quantity, wastage, rate, variance % and flag.
- **Order → Invoice → Payment / CreditNote**: the sales loop. Invoice numbers are unique per financial year.

## 2. How stock is computed

Stock is never typed or overwritten. Every change posts one **StockMovement** row (positive = in, negative = out), and
the balance of an item is the sum of its rows. Rows cannot be edited or deleted (the model refuses), so corrections are new rows
(credit note return, adjustment). `opening + receipts − issues ± adjustments = closing` is checked by a test for every item.

| Event | Movements posted |
| --- | --- |
| Purchase | + each material at the purchase rate |
| Production run | − each material issued (at current average cost); + finished goods (good packets) |
| Dispatch | − finished goods per invoice line |
| Invoice cancelled after dispatch | + finished goods back (credit note reference) |
| Adjustment | ± quantity with a reason |

All of a run, purchase or invoice is saved in one database transaction, so a failure (for example not enough flour) leaves nothing half-posted.
A run is refused if any material would go below zero.

## 3. How BOM consumption and variance are computed

1. Planned quantity per material = BOM line quantity × number of batches, converted into the item's stock unit (for example 1200 g → 1.2 kg). Conversion is exact `Decimal` arithmetic through a base unit (g, ml, piece). Cartons convert using the product's packets-per-carton.
2. Expected output = packets per batch × batches (200).
3. The supervisor enters, per material, the **actual quantity issued** and how much of it was wasted or damaged (packaging used includes damaged pouches), plus the **actual good packets**.
4. Variance % = (actual − planned) ÷ planned × 100, rounded to 2 places. Yield variance uses output instead of material.
5. A line is flagged when |variance| is **greater than** the BOM tolerance. Flags show on the run, the dashboard and the consumption report.

## 4. Costing and valuation method

- **Materials: moving weighted-average cost.** Each receipt re-averages the item's cost: (balance × average + quantity × rate) ÷ (balance + quantity). Issues are valued at the current average. Reason: flour and oil are bought at changing prices in a small factory, the average is simple to explain to an auditor, and it avoids tracking batches for costing. Example: 100 kg @ 42 and 60 kg @ 45 gives 43.125 per kg. FIFO would give ₹30.90 per packet in the benchmark against ₹31.14 with the average.
- **Overheads (labour, power/gas, other):** recorded against the run (can be added after it is posted, logged) and charged **fully to that run's product**.
- **Cost per packet = (materials + overheads) ÷ good packets.** Dividing by good packets (not planned) means wastage and low yield raise the cost, which is the point of the measure.
- **Margin** = selling price − cost per packet.
- Not implemented: sharing one month's overheads across several products (the rule I would use is by packets produced, or by machine hours if they were recorded).

## 5. Tax and money

- GST rate comes from the item. Intra-state (customer state = Tamil Nadu): CGST and SGST are each half the GST, rounded half-up to paise per line. Inter-state: IGST.
- All money and quantities are `Decimal`. Money is rounded half-up to 2 places when a document is posted. Quantities keep 3 decimals.
- Invoices are numbered `INV/<financial year>/<sequence>` (year runs April to March).

## 6. Integrity and audit

- Invoices and ledger rows are never deleted. Cancelling an invoice issues a credit note for the full amount, returns dispatched goods to stock and cancels the order; it is refused if payments exist.
- Payments cannot exceed the outstanding amount.
- The audit log records user and time for orders created, edited, rejected; invoices raised and cancelled; dispatches; payments; purchases; production runs and overhead changes; stock adjustments.
- Roles are enforced on the server for every page and action, not only hidden in the menu.
- Offline orders carry a client-generated id, so a retried sync cannot create the same order twice.
