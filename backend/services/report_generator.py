import csv
import io
from datetime import datetime
from reportlab.lib.pagesizes import letter
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib import colors

def generate_csv_report(data_rows, fieldnames, report_title="Report"):
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=fieldnames)
    writer.writeheader()
    for row in data_rows:
        # Format dict row to string safe
        clean_row = {k: ("" if row.get(k) is None else str(row.get(k))) for k in fieldnames}
        writer.writerow(clean_row)
    return output.getvalue().encode('utf-8')

def generate_pdf_report(title, summary_lines, table_data, headers):
    """
    Creates a clean PDF report with ReportLab.
    Includes explicit academic prototype and synthetic data labels.
    """
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=letter, rightMargin=36, leftMargin=36, topMargin=36, bottomMargin=36)
    styles = getSampleStyleSheet()

    # Custom styles
    title_style = ParagraphStyle(
        'DocTitle',
        parent=styles['Heading1'],
        fontSize=18,
        leading=22,
        textColor=colors.HexColor('#059669'),
        spaceAfter=10
    )
    subtitle_style = ParagraphStyle(
        'DocSub',
        parent=styles['Normal'],
        fontSize=9,
        leading=12,
        textColor=colors.HexColor('#6B7280'),
        spaceAfter=15
    )
    body_style = ParagraphStyle(
        'DocBody',
        parent=styles['Normal'],
        fontSize=10,
        leading=14,
        textColor=colors.HexColor('#1F2937'),
        spaceAfter=6
    )

    story = []
    story.append(Paragraph(f"Smart Food Connect: {title}", title_style))
    story.append(Paragraph(f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | Environment: Capstone Prototype (Synthetic Demo Data)", subtitle_style))
    story.append(Spacer(1, 10))

    # Summary section
    for line in summary_lines:
        story.append(Paragraph(f"• {line}", body_style))
    story.append(Spacer(1, 15))

    # Table section
    if table_data and headers:
        formatted_table = [[Paragraph(f"<b>{h}</b>", body_style) for h in headers]]
        for row in table_data[:50]: # limit rows for PDF readability
            formatted_table.append([Paragraph(str(item), body_style) for item in row])

        t = Table(formatted_table, repeatRows=1)
        t.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#F3F4F6')),
            ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#E5E7EB')),
            ('TOPPADDING', (0, 0), (-1, -1), 5),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
        ]))
        story.append(t)

    story.append(Spacer(1, 20))
    story.append(Paragraph("<b>Notice:</b> This academic report reflects synthetic experimental demonstration datasets and simulated platform transactions.", subtitle_style))

    doc.build(story)
    buffer.seek(0)
    return buffer.getvalue()
