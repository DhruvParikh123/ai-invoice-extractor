import csv
import datetime
import io
from typing import Dict, Any, List

import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter, landscape
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle


def export_report_csv(report_type: str, data: Any, meta: Dict[str, Any]) -> bytes:
    """Generate CSV file bytes for the requested report type."""
    output = io.StringIO()
    writer = csv.writer(output)

    company_name = meta.get("company_name", "AI Invoice Assistant")
    date_from = meta.get("date_from", "All Time")
    date_to = meta.get("date_to", "Present")

    writer.writerow([f"# {company_name} - {report_type.upper()} REPORT"])
    writer.writerow([f"# Date Range: {date_from} to {date_to} | Generated: {meta.get('generated_at', '')}"])
    writer.writerow([])

    if report_type == "invoices":
        writer.writerow([
            "Invoice #", "Vendor", "Invoice Date", "Due Date", "Status",
            "Currency", "Subtotal", "Tax Amount", "Total Amount", "AI Confidence", "Anomaly Flagged"
        ])
        for inv in data:
            writer.writerow([
                inv.invoice_number,
                inv.vendor.name if inv.vendor else "Unknown",
                inv.invoice_date.isoformat() if inv.invoice_date else "",
                inv.due_date.isoformat() if inv.due_date else "",
                inv.get_status_display(),
                inv.currency,
                f"{inv.subtotal:.2f}",
                f"{inv.tax_amount:.2f}",
                f"{inv.total_amount:.2f}",
                f"{inv.ai_confidence_score:.1f}%" if inv.ai_confidence_score is not None else "N/A",
                "YES" if inv.ai_anomaly_detected else "NO",
            ])

    elif report_type == "vendors":
        writer.writerow(["Vendor Name", "Invoice Count", "Currency", "Total Amount", "Paid Amount", "Outstanding Amount"])
        for v in data:
            writer.writerow([
                v["vendor_name"],
                v["invoice_count"],
                v["currency"],
                f"{v['total_amount']:.2f}",
                f"{v['paid_amount']:.2f}",
                f"{v['outstanding_amount']:.2f}",
            ])

    elif report_type == "payments":
        writer.writerow(["Invoice #", "Vendor", "Date", "Status", "Currency", "Total Amount", "Payment Status"])
        for inv in data:
            is_paid = inv.status == "PAID"
            writer.writerow([
                inv.invoice_number,
                inv.vendor.name if inv.vendor else "Unknown",
                inv.invoice_date.isoformat() if inv.invoice_date else "",
                inv.get_status_display(),
                inv.currency,
                f"{inv.total_amount:.2f}",
                "PAID" if is_paid else "OUTSTANDING",
            ])

    elif report_type == "overdue":
        writer.writerow(["Invoice #", "Vendor", "Invoice Date", "Due Date", "Days Overdue", "Currency", "Total Amount", "Status"])
        for o in data:
            writer.writerow([
                o["invoice_number"],
                o["vendor_name"],
                o["invoice_date"],
                o["due_date"],
                o["days_overdue"],
                o["currency"],
                f"{o['total_amount']:.2f}",
                o["status_display"],
            ])

    elif report_type == "tax":
        writer.writerow(["Tax Summary by Currency"])
        writer.writerow(["Currency", "Invoice Count", "Subtotal", "Tax Amount", "Total Amount"])
        for h in data.get("header_summary", []):
            writer.writerow([
                h["currency"],
                h["invoice_count"],
                f"{h['subtotal']:.2f}",
                f"{h['tax_amount']:.2f}",
                f"{h['total_amount']:.2f}",
            ])
        writer.writerow([])
        writer.writerow(["Item Tax Rate Breakdown"])
        writer.writerow(["Tax Rate (%)", "Currency", "Line Items Count", "Taxable Amount", "Tax Amount", "Total Price"])
        for r in data.get("rate_breakdown", []):
            writer.writerow([
                f"{r['tax_rate']:.2f}%",
                r["currency"],
                r["item_count"],
                f"{r['taxable_amount']:.2f}",
                f"{r['tax_amount']:.2f}",
                f"{r['total_amount']:.2f}",
            ])
        if data.get("component_breakdown"):
            writer.writerow([])
            writer.writerow(["Tax Components Breakdown"])
            writer.writerow(["Tax Type", "Components Count", "Taxable Base", "Tax Amount"])
            for c in data.get("component_breakdown", []):
                writer.writerow([
                    c["tax_type"],
                    c["count"],
                    f"{c['total_taxable']:.2f}",
                    f"{c['total_tax']:.2f}",
                ])

    return output.getvalue().encode("utf-8-sig")


def export_report_excel(report_type: str, data: Any, meta: Dict[str, Any]) -> bytes:
    """Generate styled Excel workbook bytes using openpyxl."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = f"{report_type.capitalize()} Report"
    ws.views.sheetView[0].showGridLines = True

    # Palette
    header_fill = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
    header_font = Font(name="Segoe UI", size=11, bold=True, color="FFFFFF")
    title_font = Font(name="Segoe UI", size=15, bold=True, color="0F172A")
    meta_font = Font(name="Segoe UI", size=9, italic=True, color="64748B")
    data_font = Font(name="Segoe UI", size=10, color="1E293B")
    alt_fill = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")
    thin_border = Border(
        left=Side(style="thin", color="E2E8F0"),
        right=Side(style="thin", color="E2E8F0"),
        top=Side(style="thin", color="E2E8F0"),
        bottom=Side(style="thin", color="E2E8F0"),
    )

    company_name = meta.get("company_name", "AI Invoice Assistant")
    date_from = meta.get("date_from", "All Time")
    date_to = meta.get("date_to", "Present")

    ws.append([f"{company_name} — {report_type.upper()} REPORT"])
    ws.cell(1, 1).font = title_font
    ws.append([f"Period: {date_from} to {date_to} | Generated: {meta.get('generated_at', '')}"])
    ws.cell(2, 1).font = meta_font
    ws.append([])  # blank row

    header_row_idx = 4

    if report_type == "invoices":
        headers = ["Invoice #", "Vendor", "Invoice Date", "Due Date", "Status", "Currency", "Subtotal", "Tax", "Total", "AI Score", "Anomaly"]
        ws.append(headers)
        for inv in data:
            ws.append([
                inv.invoice_number,
                inv.vendor.name if inv.vendor else "Unknown",
                inv.invoice_date.isoformat() if inv.invoice_date else "",
                inv.due_date.isoformat() if inv.due_date else "",
                inv.get_status_display(),
                inv.currency,
                float(inv.subtotal),
                float(inv.tax_amount),
                float(inv.total_amount),
                f"{inv.ai_confidence_score:.1f}%" if inv.ai_confidence_score is not None else "—",
                "Yes" if inv.ai_anomaly_detected else "No",
            ])

    elif report_type == "vendors":
        headers = ["Vendor Name", "Invoice Count", "Currency", "Total Amount", "Paid Amount", "Outstanding Amount"]
        ws.append(headers)
        for v in data:
            ws.append([
                v["vendor_name"],
                v["invoice_count"],
                v["currency"],
                v["total_amount"],
                v["paid_amount"],
                v["outstanding_amount"],
            ])

    elif report_type == "payments":
        headers = ["Invoice #", "Vendor", "Invoice Date", "Status", "Currency", "Total Amount", "Payment Status"]
        ws.append(headers)
        for inv in data:
            ws.append([
                inv.invoice_number,
                inv.vendor.name if inv.vendor else "Unknown",
                inv.invoice_date.isoformat() if inv.invoice_date else "",
                inv.get_status_display(),
                inv.currency,
                float(inv.total_amount),
                "PAID" if inv.status == "PAID" else "OUTSTANDING",
            ])

    elif report_type == "overdue":
        headers = ["Invoice #", "Vendor", "Invoice Date", "Due Date", "Days Overdue", "Currency", "Total Amount", "Status"]
        ws.append(headers)
        for o in data:
            ws.append([
                o["invoice_number"],
                o["vendor_name"],
                o["invoice_date"],
                o["due_date"],
                o["days_overdue"],
                o["currency"],
                o["total_amount"],
                o["status_display"],
            ])

    elif report_type == "tax":
        headers = ["Currency", "Invoice Count", "Subtotal", "Tax Amount", "Total Amount"]
        ws.append(headers)
        for h in data.get("header_summary", []):
            ws.append([
                h["currency"],
                h["invoice_count"],
                h["subtotal"],
                h["tax_amount"],
                h["total_amount"],
            ])

        # Extra table for rate breakdown
        ws.append([])
        ws.append(["Item Tax Rate Breakdown"])
        rate_hdr_idx = ws.max_row + 1
        rate_headers = ["Tax Rate (%)", "Currency", "Line Items", "Taxable Amount", "Tax Amount", "Total Price"]
        ws.append(rate_headers)
        for r in data.get("rate_breakdown", []):
            ws.append([
                f"{r['tax_rate']:.1f}%",
                r["currency"],
                r["item_count"],
                r["taxable_amount"],
                r["tax_amount"],
                r["total_amount"],
            ])

        if data.get("component_breakdown"):
            ws.append([])
            ws.append(["Tax Components Breakdown"])
            ws.append(["Tax Type", "Components Count", "Taxable Base", "Tax Amount"])
            for c in data.get("component_breakdown", []):
                ws.append([
                    c["tax_type"],
                    c["count"],
                    c["total_taxable"],
                    c["total_tax"],
                ])

    # Style Header Row
    for col_idx in range(1, ws.max_column + 1):
        cell = ws.cell(row=header_row_idx, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = thin_border
    ws.row_dimensions[header_row_idx].height = 24

    # Style Data Rows
    for row_idx in range(header_row_idx + 1, ws.max_row + 1):
        is_alt = (row_idx % 2 == 0)
        for col_idx in range(1, ws.max_column + 1):
            cell = ws.cell(row=row_idx, column=col_idx)
            cell.font = data_font
            cell.border = thin_border
            if is_alt and not cell.fill.start_color.index:
                cell.fill = alt_fill
            if isinstance(cell.value, float):
                cell.number_format = "#,##0.00"

    # Auto-fit column widths
    for col in ws.columns:
        max_len = max(len(str(cell.value or "")) for cell in col)
        col_letter = get_column_letter(col[0].column)
        ws.column_dimensions[col_letter].width = max(max_len + 4, 12)

    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def export_report_pdf(report_type: str, data: Any, meta: Dict[str, Any]) -> bytes:
    """Generate professional PDF report bytes using reportlab."""
    buffer = io.BytesIO()
    # Use landscape for wide tables
    doc = SimpleDocTemplate(
        buffer,
        pagesize=landscape(letter) if report_type in ("invoices", "overdue") else letter,
        rightMargin=36,
        leftMargin=36,
        topMargin=36,
        bottomMargin=36,
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "ReportTitle",
        parent=styles["Heading1"],
        fontName="Helvetica-Bold",
        fontSize=18,
        leading=22,
        textColor=colors.HexColor("#0f172a"),
    )
    meta_style = ParagraphStyle(
        "ReportMeta",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=9,
        leading=12,
        textColor=colors.HexColor("#64748b"),
    )
    cell_style = ParagraphStyle(
        "TableCell",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=8,
        leading=10,
        textColor=colors.HexColor("#1e293b"),
    )
    header_cell_style = ParagraphStyle(
        "TableHeaderCell",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=8.5,
        leading=11,
        textColor=colors.white,
    )

    elements = []

    company_name = meta.get("company_name", "AI Invoice Assistant")
    date_from = meta.get("date_from", "All Time")
    date_to = meta.get("date_to", "Present")

    # Header section
    elements.append(Paragraph(f"{company_name} — {report_type.upper()} REPORT", title_style))
    elements.append(Paragraph(f"Reporting Period: <b>{date_from}</b> to <b>{date_to}</b> &bull; Generated: {meta.get('generated_at', '')}", meta_style))
    elements.append(Spacer(1, 14))

    table_data = []

    if report_type == "invoices":
        headers = ["Invoice #", "Vendor", "Date", "Due Date", "Status", "Curr", "Subtotal", "Tax", "Total", "AI Score"]
        table_data.append([Paragraph(h, header_cell_style) for h in headers])
        for inv in data[:200]:  # Cap at 200 rows for clean PDF rendering
            table_data.append([
                Paragraph(inv.invoice_number, cell_style),
                Paragraph(inv.vendor.name if inv.vendor else "—", cell_style),
                Paragraph(inv.invoice_date.isoformat() if inv.invoice_date else "—", cell_style),
                Paragraph(inv.due_date.isoformat() if inv.due_date else "—", cell_style),
                Paragraph(inv.get_status_display(), cell_style),
                Paragraph(inv.currency, cell_style),
                Paragraph(f"{inv.subtotal:,.2f}", cell_style),
                Paragraph(f"{inv.tax_amount:,.2f}", cell_style),
                Paragraph(f"{inv.total_amount:,.2f}", cell_style),
                Paragraph(f"{inv.ai_confidence_score:.0f}%" if inv.ai_confidence_score is not None else "—", cell_style),
            ])

    elif report_type == "vendors":
        headers = ["Vendor Name", "Invoices", "Currency", "Total Amount", "Paid Amount", "Outstanding"]
        table_data.append([Paragraph(h, header_cell_style) for h in headers])
        for v in data:
            table_data.append([
                Paragraph(v["vendor_name"], cell_style),
                Paragraph(str(v["invoice_count"]), cell_style),
                Paragraph(v["currency"], cell_style),
                Paragraph(f"{v['total_amount']:,.2f}", cell_style),
                Paragraph(f"{v['paid_amount']:,.2f}", cell_style),
                Paragraph(f"{v['outstanding_amount']:,.2f}", cell_style),
            ])

    elif report_type == "payments":
        headers = ["Invoice #", "Vendor", "Invoice Date", "Status", "Currency", "Total Amount", "Payment State"]
        table_data.append([Paragraph(h, header_cell_style) for h in headers])
        for inv in data[:200]:
            is_paid = inv.status == "PAID"
            table_data.append([
                Paragraph(inv.invoice_number, cell_style),
                Paragraph(inv.vendor.name if inv.vendor else "—", cell_style),
                Paragraph(inv.invoice_date.isoformat() if inv.invoice_date else "—", cell_style),
                Paragraph(inv.get_status_display(), cell_style),
                Paragraph(inv.currency, cell_style),
                Paragraph(f"{inv.total_amount:,.2f}", cell_style),
                Paragraph("PAID" if is_paid else "OUTSTANDING", cell_style),
            ])

    elif report_type == "overdue":
        headers = ["Invoice #", "Vendor", "Invoice Date", "Due Date", "Days Overdue", "Currency", "Total Amount", "Status"]
        table_data.append([Paragraph(h, header_cell_style) for h in headers])
        for o in data:
            table_data.append([
                Paragraph(o["invoice_number"], cell_style),
                Paragraph(o["vendor_name"], cell_style),
                Paragraph(str(o["invoice_date"] or "—"), cell_style),
                Paragraph(str(o["due_date"] or "—"), cell_style),
                Paragraph(str(o["days_overdue"]), cell_style),
                Paragraph(o["currency"], cell_style),
                Paragraph(f"{o['total_amount']:,.2f}", cell_style),
                Paragraph(o["status_display"], cell_style),
            ])

    elif report_type == "tax":
        headers = ["Currency", "Invoices", "Subtotal", "Tax Amount", "Total Amount"]
        table_data.append([Paragraph(h, header_cell_style) for h in headers])
        for h in data.get("header_summary", []):
            table_data.append([
                Paragraph(h["currency"], cell_style),
                Paragraph(str(h["invoice_count"]), cell_style),
                Paragraph(f"{h['subtotal']:,.2f}", cell_style),
                Paragraph(f"{h['tax_amount']:,.2f}", cell_style),
                Paragraph(f"{h['total_amount']:,.2f}", cell_style),
            ])

    if len(table_data) <= 1:
        elements.append(Paragraph("<i>No invoice records found for the selected reporting period.</i>", meta_style))
    else:
        table = Table(table_data, repeatRows=1)
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1e293b")),
            ("ALIGN", (0, 0), (-1, -1), "LEFT"),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("BOTTOMPADDING", (0, 0), (-1, 0), 6),
            ("TOPPADDING", (0, 0), (-1, 0), 6),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f8fafc")]),
            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
            ("TOPPADDING", (0, 1), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 1), (-1, -1), 4),
        ]))
        elements.append(table)

    doc.build(elements)
    return buffer.getvalue()


def export_invoice_excel(invoice: Any) -> bytes:
    """
    Generate an Excel (.xlsx) sheet for the invoice in a clean, data-entry friendly flat format.
    Columns (A through R):
      A: Invoice_Number
      B: Invoice_Date (YYYY-MM-DD)
      C: Due_Date (YYYY-MM-DD)
      D: PO_Number
      E: Vendor_Name
      F: Vendor_Tax_ID
      G: Customer_Name
      H: SKU_Code
      I: Item_Description
      J: Quantity
      K: Unit
      L: Unit_Price
      M: Line_Total (Formula: =J{row}*L{row})
      N: Tax_Rate (Percentage)
      O: Invoice_Tax
      P: Freight_Charges
      Q: Grand_Total
      R: Payment_Status (Dropdown / Text)
    """
    from openpyxl.worksheet.datavalidation import DataValidation

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Invoice_Data_Entry"
    ws.views.sheetView[0].showGridLines = True

    # Styling Palette
    hdr_font = Font(name="Segoe UI", size=10, bold=True, color="FFFFFF")
    hdr_fill = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")  # Corporate Slate 800
    data_font = Font(name="Segoe UI", size=9, color="0F172A")
    alt_fill = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")
    formula_font = Font(name="Segoe UI", size=9, bold=True, color="0F766E")

    thin_border = Border(
        left=Side(style="thin", color="CBD5E1"),
        right=Side(style="thin", color="CBD5E1"),
        top=Side(style="thin", color="CBD5E1"),
        bottom=Side(style="thin", color="CBD5E1"),
    )

    headers = [
        "Invoice_Number",
        "Invoice_Date",
        "Due_Date",
        "PO_Number",
        "Vendor_Name",
        "Vendor_Tax_ID",
        "Customer_Name",
        "SKU_Code",
        "Item_Description",
        "Quantity",
        "Unit",
        "Unit_Price",
        "Line_Total",
        "Tax_Rate",
        "Invoice_Tax",
        "Freight_Charges",
        "Grand_Total",
        "Payment_Status",
    ]

    # Extract Common Header Values
    inv_num = str(invoice.invoice_number)
    inv_date = invoice.invoice_date.strftime("%Y-%m-%d") if invoice.invoice_date else ""
    due_date = invoice.due_date.strftime("%Y-%m-%d") if invoice.due_date else ""

    po_num = ""
    po_match = getattr(invoice, "po_match", None)
    if po_match and getattr(po_match, "purchase_order", None):
        po_num = po_match.purchase_order.po_number

    vendor = getattr(invoice, "vendor", None)
    vendor_name = vendor.name if vendor else ""
    vendor_tax_id = getattr(vendor, "tax_id", "") or ""

    company = getattr(invoice, "company", None)
    customer_name = getattr(company, "legal_name", None) or getattr(company, "name", "") or ""

    inv_tax = float(invoice.tax_amount or 0.0)
    freight = float(invoice.shipping_amount or 0.0)
    grand_total = float(invoice.total_amount or 0.0)

    # -------------------------------------------------------------
    # 1. Heading Block (Matching User Specification & Image)
    # -------------------------------------------------------------
    title_font = Font(name="Segoe UI", size=13, bold=True, color="00558F")
    subtitle_font = Font(name="Segoe UI", size=9.5, italic=True, color="475569")
    box_border = Border(
        left=Side(style="thin", color="CBD5E1"),
        right=Side(style="thin", color="CBD5E1"),
        top=Side(style="thin", color="CBD5E1"),
        bottom=Side(style="thin", color="CBD5E1"),
    )

    # Row 1: Title Heading with Invoice Name/Number
    ws.merge_cells("A1:R1")
    cell_title = ws["A1"]
    cell_title.value = f"INVOICE DATA ENTRY REGISTER - ({inv_num})"
    cell_title.font = title_font
    cell_title.alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws.row_dimensions[1].height = 24

    # Row 2: Subtitle
    ws.merge_cells("A2:R2")
    cell_sub = ws["A2"]
    cell_sub.value = "Comprehensive Invoice Records and Financial Transaction Details"
    cell_sub.font = subtitle_font
    cell_sub.alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws.row_dimensions[2].height = 20

    # Apply borders around heading block (A1:R2)
    for r in (1, 2):
        for c in range(1, len(headers) + 1):
            ws.cell(row=r, column=c).border = box_border

    # Row 3: Blank Spacer
    ws.row_dimensions[3].height = 10

    # -------------------------------------------------------------
    # 2. Table Header Row (Row 4)
    # -------------------------------------------------------------
    ws.row_dimensions[4].height = 26
    for col_idx, hdr_title in enumerate(headers, start=1):
        cell = ws.cell(row=4, column=col_idx, value=hdr_title)
        cell.font = hdr_font
        cell.fill = hdr_fill
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = thin_border

    # Determine Payment Status string
    if invoice.status == "PAID":
        pmt_status = "Paid"
    elif invoice.status in ("APPROVED", "DRAFT", "PENDING_APPROVAL", "CHANGES_REQUESTED", "REQUEST_CHANGES", "PROCESSING"):
        pmt_status = "Unpaid"
    else:
        pmt_status = invoice.get_status_display() if hasattr(invoice, "get_status_display") else str(invoice.status)

    # -------------------------------------------------------------
    # 3. Data Rows (Starting at Row 5)
    # -------------------------------------------------------------
    items = list(invoice.items.all())
    data_start_row = 5

    if not items:
        # Single row representing invoice totals if no line items exist
        row_num = data_start_row
        ws.row_dimensions[row_num].height = 20
        row_data = [
            inv_num,                                # A
            inv_date,                               # B
            due_date,                               # C
            po_num,                                 # D
            vendor_name,                            # E
            vendor_tax_id,                          # F
            customer_name,                          # G
            "",                                     # H: SKU_Code
            "General Invoice Charges",              # I: Item_Description
            1,                                      # J: Quantity
            "Units",                                # K: Unit
            float(invoice.subtotal or 0.0),         # L: Unit_Price
            f"=J{row_num}*L{row_num}",              # M: Line_Total Formula
            0.0,                                    # N: Tax_Rate
            inv_tax,                                # O: Invoice_Tax
            freight,                                # P: Freight_Charges
            grand_total,                            # Q: Grand_Total
            pmt_status,                             # R: Payment_Status
        ]
        for col_idx, val in enumerate(row_data, start=1):
            cell = ws.cell(row=row_num, column=col_idx, value=val)
            cell.font = data_font
            cell.border = thin_border
            if col_idx in (10, 12, 13, 15, 16, 17):
                cell.number_format = "#,##0.00"
                cell.alignment = Alignment(horizontal="right", vertical="center")
            elif col_idx == 14:
                cell.number_format = "0.00%"
                cell.alignment = Alignment(horizontal="right", vertical="center")
            elif col_idx in (2, 3, 11, 18):
                cell.alignment = Alignment(horizontal="center", vertical="center")
            else:
                cell.alignment = Alignment(horizontal="left", vertical="center")
    else:
        for idx, item in enumerate(items, start=data_start_row):
            row_num = idx
            ws.row_dimensions[row_num].height = 20
            is_alt = (row_num % 2 == 0)

            qty = float(item.quantity) if item.quantity is not None else 1.0
            price = float(item.unit_price) if item.unit_price is not None else 0.0
            tax_rate = (float(item.tax_rate) / 100.0) if item.tax_rate else 0.0

            row_data = [
                inv_num,                            # A: Invoice_Number
                inv_date,                           # B: Invoice_Date
                due_date,                           # C: Due_Date
                po_num,                             # D: PO_Number
                vendor_name,                        # E: Vendor_Name
                vendor_tax_id,                      # F: Vendor_Tax_ID
                customer_name,                      # G: Customer_Name
                item.item_code or "",               # H: SKU_Code
                item.description or "",             # I: Item_Description
                qty,                                # J: Quantity
                "Units",                            # K: Unit
                price,                              # L: Unit_Price
                f"=J{row_num}*L{row_num}",          # M: Line_Total Formula
                tax_rate,                           # N: Tax_Rate
                inv_tax,                            # O: Invoice_Tax
                freight,                            # P: Freight_Charges
                grand_total,                        # Q: Grand_Total
                pmt_status,                         # R: Payment_Status
            ]

            for col_idx, val in enumerate(row_data, start=1):
                cell = ws.cell(row=row_num, column=col_idx, value=val)
                cell.font = formula_font if col_idx == 13 else data_font
                cell.border = thin_border
                if is_alt:
                    cell.fill = alt_fill

                # Alignments & Number Formats
                if col_idx in (10, 12, 13, 15, 16, 17):
                    cell.number_format = "#,##0.00"
                    cell.alignment = Alignment(horizontal="right", vertical="center")
                elif col_idx == 14:
                    cell.number_format = "0.00%"
                    cell.alignment = Alignment(horizontal="right", vertical="center")
                elif col_idx in (2, 3, 11, 18):
                    cell.alignment = Alignment(horizontal="center", vertical="center")
                else:
                    cell.alignment = Alignment(horizontal="left", vertical="center")

    # Dropdown Data Validation for Column R (Payment_Status)
    dv = DataValidation(
        type="list",
        formula1='"Unpaid,Paid,Pending Approval,Draft,Rejected"',
        allow_blank=True,
    )
    dv.promptTitle = "Payment Status"
    dv.prompt = "Select payment tracking status"
    ws.add_data_validation(dv)
    max_data_row = max(ws.max_row, 50)
    dv.add(f"R5:R{max_data_row}")

    # Auto-adjust column widths cleanly
    for col in ws.columns:
        col_letter = get_column_letter(col[0].column)
        max_len = 0
        for cell in col:
            val_str = str(cell.value or "")
            if val_str.startswith("="):
                val_str = "1,000,000.00"  # Estimate for formula output length
            max_len = max(max_len, len(val_str))
        ws.column_dimensions[col_letter].width = max(max_len + 3, 12)

    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()

