"""Turn a report dict into CSV, Excel or PDF, and build the GST invoice PDF."""
import csv
import io
from decimal import Decimal

from django.conf import settings
from django.http import HttpResponse
from openpyxl import Workbook
from openpyxl.styles import Font
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


def _name(title, f, t, ext):
    safe = "".join(c if c.isalnum() else "_" for c in title).strip("_").lower()
    return f"{safe}_{f}_{t}.{ext}"


def report_csv(title, rep, f, t):
    resp = HttpResponse(content_type="text/csv")
    resp["Content-Disposition"] = f'attachment; filename="{_name(title, f, t, "csv")}"'
    w = csv.writer(resp)
    w.writerow([title, f"{f} to {t}"])
    w.writerow(rep["headers"])
    for r in rep["rows"]:
        w.writerow(r)
    if rep.get("totals"):
        w.writerow(rep["totals"])
    return resp


def report_xlsx(title, rep, f, t):
    wb = Workbook()
    ws = wb.active
    ws.title = "".join(c for c in title if c not in "\\/*?:[]")[:30]   # Excel forbids these in sheet names
    ws.append([title, f"{f} to {t}"])
    ws.append(rep["headers"])
    for c in ws[2]:
        c.font = Font(bold=True)

    def cell(v):
        return float(v) if isinstance(v, Decimal) else v   # Excel needs numbers; values are already rounded

    for r in rep["rows"]:
        ws.append([cell(v) for v in r])
    if rep.get("totals"):
        ws.append([cell(v) for v in rep["totals"]])
        for c in ws[ws.max_row]:
            c.font = Font(bold=True)
    for col in ws.columns:
        ws.column_dimensions[col[0].column_letter].width = min(40, max(10, max(len(str(c.value or "")) for c in col) + 2))
    buf = io.BytesIO()
    wb.save(buf)
    resp = HttpResponse(buf.getvalue(),
                        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = f'attachment; filename="{_name(title, f, t, "xlsx")}"'
    return resp


def report_pdf(title, rep, f, t):
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=10 * mm, rightMargin=10 * mm,
                            topMargin=10 * mm, bottomMargin=10 * mm)
    st = getSampleStyleSheet()
    parts = [Paragraph(f"{settings.FACTORY['name']} - {title}", st["Title"]),
             Paragraph(f"Period: {f} to {t}", st["Normal"]), Spacer(1, 6)]
    data = [rep["headers"]] + [[str(v) for v in r] for r in rep["rows"]]
    if rep.get("totals"):
        data.append([str(v) for v in rep["totals"]])
    tbl = Table(data, repeatRows=1)
    style = [("FONTSIZE", (0, 0), (-1, -1), 7), ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
             ("GRID", (0, 0), (-1, -1), 0.25, colors.grey), ("VALIGN", (0, 0), (-1, -1), "TOP")]
    if rep.get("totals"):
        style.append(("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"))
    tbl.setStyle(TableStyle(style))
    parts.append(tbl)
    if rep.get("note"):
        parts += [Spacer(1, 6), Paragraph(rep["note"], st["Italic"])]
    doc.build(parts)
    resp = HttpResponse(buf.getvalue(), content_type="application/pdf")
    resp["Content-Disposition"] = f'attachment; filename="{_name(title, f, t, "pdf")}"'
    return resp


# ------------------------------------------------------------ invoice PDF

ONES = ("Zero One Two Three Four Five Six Seven Eight Nine Ten Eleven Twelve Thirteen Fourteen Fifteen Sixteen "
        "Seventeen Eighteen Nineteen").split()
TENS = "Twenty Thirty Forty Fifty Sixty Seventy Eighty Ninety".split()


def _below_100(n):
    return ONES[n] if n < 20 else TENS[n // 10 - 2] + (" " + ONES[n % 10] if n % 10 else "")


def _below_1000(n):
    out = []
    if n >= 100:
        out.append(ONES[n // 100] + " Hundred")
        n %= 100
    if n:
        out.append(_below_100(n))
    return " ".join(out)


def amount_in_words(amount):
    """Indian numbering: 7875.00 -> 'Rupees Seven Thousand Eight Hundred Seventy Five Only'."""
    rupees = int(amount)
    paise = int((amount - rupees) * 100)
    parts = []
    for div, name in ((10000000, "Crore"), (100000, "Lakh"), (1000, "Thousand")):
        if rupees >= div:
            parts.append(_below_100(rupees // div) + " " + name)
            rupees %= div
    if rupees:
        parts.append(_below_1000(rupees))
    words = " ".join(parts) or "Zero"
    out = f"Rupees {words}"
    if paise:
        out += f" and {_below_100(paise)} Paise"
    return out + " Only"


def invoice_pdf(inv):
    f = settings.FACTORY
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=12 * mm, rightMargin=12 * mm, topMargin=12 * mm,
                            bottomMargin=12 * mm, title=inv.number)
    st = getSampleStyleSheet()
    parts = [Paragraph("TAX INVOICE" + ("  (CANCELLED)" if inv.status == "CANCELLED" else ""), st["Title"]),
             Paragraph(f"<b>{f['name']}</b><br/>{f['address']}, {f['state']}<br/>GSTIN: {f['gstin']}", st["Normal"]),
             Spacer(1, 8)]
    c = inv.customer
    head = Table([[Paragraph(f"<b>Invoice no:</b> {inv.number}<br/><b>Date:</b> {inv.date:%d-%m-%Y}<br/>"
                             f"<b>Place of supply:</b> {inv.place_of_supply}", st["Normal"]),
                   Paragraph(f"<b>Bill to:</b><br/>{c.name}<br/>{c.address}<br/>GSTIN: {c.gstin or 'Unregistered'}"
                             f"<br/>State: {c.state}", st["Normal"])]], colWidths=[90 * mm, 94 * mm])
    head.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.5, colors.grey), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    parts += [head, Spacer(1, 8)]

    if inv.is_igst:
        hdr = ["#", "Description", "HSN", "Qty", "Rate", "Taxable", "IGST %", "IGST", "Amount"]
    else:
        hdr = ["#", "Description", "HSN", "Qty", "Rate", "Taxable", "GST %", "CGST", "SGST", "Amount"]
    data = [hdr]
    for n, l in enumerate(inv.lines.select_related("item"), 1):
        tax = l.taxable + l.cgst + l.sgst + l.igst
        if inv.is_igst:
            data.append([n, l.item.name, l.hsn_code, l.qty, f"{l.rate:,.2f}", f"{l.taxable:,.2f}",
                         f"{l.gst_rate.normalize()}", f"{l.igst:,.2f}", f"{tax:,.2f}"])
        else:
            data.append([n, l.item.name, l.hsn_code, l.qty, f"{l.rate:,.2f}", f"{l.taxable:,.2f}",
                         f"{l.gst_rate.normalize()}", f"{l.cgst:,.2f}", f"{l.sgst:,.2f}", f"{tax:,.2f}"])
    tbl = Table(data, repeatRows=1)
    tbl.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, -1), 8), ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
                             ("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
                             ("ALIGN", (3, 1), (-1, -1), "RIGHT")]))
    parts += [tbl, Spacer(1, 8)]

    tot = [["Taxable value", f"{inv.taxable:,.2f}"]]
    if inv.is_igst:
        tot.append(["IGST", f"{inv.igst:,.2f}"])
    else:
        tot += [["CGST", f"{inv.cgst:,.2f}"], ["SGST", f"{inv.sgst:,.2f}"]]
    tot.append(["Invoice total", f"{inv.total:,.2f}"])
    t = Table(tot, colWidths=[40 * mm, 35 * mm], hAlign="RIGHT")
    t.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, -1), 9), ("ALIGN", (1, 0), (1, -1), "RIGHT"),
                           ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"), ("LINEABOVE", (0, -1), (-1, -1), 0.5, colors.black)]))
    parts += [t, Spacer(1, 8), Paragraph(f"<b>Amount in words:</b> {amount_in_words(inv.total)}", st["Normal"]),
              Spacer(1, 14), Paragraph("Goods once sold will not be taken back. This is a computer generated invoice.",
                                       st["Italic"])]
    doc.build(parts)
    resp = HttpResponse(buf.getvalue(), content_type="application/pdf")
    resp["Content-Disposition"] = f'inline; filename="{inv.number.replace("/", "-")}.pdf"'
    return resp
