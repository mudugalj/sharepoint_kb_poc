"""Generate mock project files for the KB pilot corpus.

Fictional bank: Kestrel Bay Bank (same as the MAS 610 workbench pilot data).
Figures quoted (B1/B2 values, data owners, GL ranges, rule IDs) come from the
workbench's own outputs so that answers can be cross-checked across files.

Run:  .venv/bin/python scripts/make_mock_docs.py
Output: sample_docs/ (next to mas610_doc_workbench/)
"""
from __future__ import annotations

import shutil
import struct
import zlib
from pathlib import Path

from docx import Document
from openpyxl import Workbook
from openpyxl.styles import Font
from pptx import Presentation
from pptx.util import Inches, Pt
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table

ROOT = Path(__file__).resolve().parents[1] / "sample_docs"
PROG = ROOT / "Kestrel Bay - Reg Reporting Programme"
MISC = ROOT / "Shared stuff"
FICTION = "Kestrel Bay Bank is a fictional bank. This document is mock material for a knowledge-base pilot."


# ---------------------------------------------------------------- helpers
def docx(path: Path, title: str, sections: list[tuple[str, list]], meta: str = "") -> None:
    """sections: (heading, [paragraph str | ("bullets", [..]) | ("table", [[..],..])])"""
    path.parent.mkdir(parents=True, exist_ok=True)
    d = Document()
    d.add_heading(title, 0)
    if meta:
        d.add_paragraph(meta).runs[0].italic = True
    d.add_paragraph(FICTION).runs[0].italic = True
    for heading, blocks in sections:
        level = 2 if heading[:1].isdigit() and "." in heading.split(" ")[0][:-1] else 1
        d.add_heading(heading, level)
        for b in blocks:
            if isinstance(b, str):
                d.add_paragraph(b)
            elif b[0] == "bullets":
                for item in b[1]:
                    d.add_paragraph(item, style="List Bullet")
            elif b[0] == "table":
                rows = b[1]
                t = d.add_table(rows=len(rows), cols=len(rows[0]))
                t.style = "Light Grid Accent 1"
                for i, row in enumerate(rows):
                    for j, val in enumerate(row):
                        t.cell(i, j).text = str(val)
    d.save(path)


def xlsx(path: Path, sheets: dict[str, list[list]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(name)
        for r in rows:
            ws.append(r)
        for c in ws[1]:
            c.font = Font(bold=True)
        for col in ws.columns:
            ws.column_dimensions[col[0].column_letter].width = min(
                60, max(10, max(len(str(c.value or "")) for c in col) + 2)
            )
    wb.save(path)


def pdf(path: Path, title: str, sections: list[tuple[str, list]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    st = getSampleStyleSheet()
    story = [Paragraph(title, st["Title"]), Paragraph(f"<i>{FICTION}</i>", st["Normal"]), Spacer(1, 12)]
    for i, (heading, blocks) in enumerate(sections):
        if i and i % 3 == 0:
            story.append(PageBreak())
        story.append(Paragraph(heading, st["Heading2"]))
        for b in blocks:
            if isinstance(b, str):
                story.append(Paragraph(b, st["BodyText"]))
            elif b[0] == "bullets":
                for item in b[1]:
                    story.append(Paragraph("• " + item, st["BodyText"]))
            elif b[0] == "table":
                story.append(Table(b[1], hAlign="LEFT"))
            story.append(Spacer(1, 6))
    SimpleDocTemplate(str(path), pagesize=A4).build(story)


def text(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body.strip() + "\n", encoding="utf-8")


def png(path: Path, w: int = 64, h: int = 40) -> None:
    """A small solid-colour PNG (stands in for a photo)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = b"".join(b"\x00" + bytes([40, 120, 200]) * w for _ in range(h))
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


# ---------------------------------------------------------------- shared facts
B1 = [  # cell, label, value S$'000 (Nov 2026 pilot run), GL range, owner
    ("C8", "Cash and Balances", 155800, "10100-10399", "Finance - Regulatory Reporting"),
    ("C9", "Reverse repurchase agreements", 60250, "11000-11999", "Treasury Operations"),
    ("C10", "Positive fair values for financial derivatives", 12400, "12000-12999", "Market Risk Control"),
    ("C11", "Negotiable certificates of deposit", 25000, "13000-13099", "Treasury Operations"),
    ("C12", "Debt securities", 178750, "13100-13499", "Treasury Operations"),
    ("C13", "Equity investments", 9800, "13500-13599", "Treasury Operations"),
    ("C14", "Loans and advances", 1072400, "14000-14999", "Credit Finance"),
    ("C15", "Bills discounted or purchased", 31200, "15000-15099", "Trade Finance Operations"),
    ("C16", "Intangible assets", 22400, "16000-16099", "Finance - Regulatory Reporting"),
    ("C17", "Properties and equipment", 51900, "17000-17299", "Corporate Real Estate"),
    ("C23", "Cash collateral paid on securities borrowed", 4200, "18300-18349", "Securities Finance"),
    ("C24", "Cash collateral paid on derivative contracts", 6700, "18350-18399", "Collateral Management"),
    ("C25", "Deferred tax assets", 2100, "18400-18449", "Tax"),
]
OWNERS = sorted({b[4] for b in B1} | {"Credit Risk Reporting"})


# ---------------------------------------------------------------- documents
def brd(path: Path, version: str, old: bool = False) -> None:
    scope = ["B1 (Statement of Financial Position - Assets)", "B2 (Statement of Financial Position - Liabilities)",
             "D2_I (loans and advances by counterparty sector)"]
    if old:
        scope = ["B1 (Statement of Financial Position - Assets) only"]
    reqs = [
        ["ID", "Requirement", "Priority", "Source"],
        ["REQ-001", "Produce the monthly MAS 610 returns in scope automatically from the general ledger and the risk datamart, with no manual spreadsheet step.", "Must", "Steering Committee 14 Nov 2026"],
        ["REQ-002", "Every reported cell must be traceable to its source SQL, source table and data owner (cell mapping).", "Must", "Internal Audit 2026 finding IA-03"],
        ["REQ-003", "Run all applicable MAS DCG business validation rules before submission; a failed rule blocks sign-off until it is explained or fixed.", "Must", "DCG Business Validation Rules v1.3"],
        ["REQ-004", "Generate the XML submission file and validate it against the MAS 610 XML Schema v3.0 before upload.", "Must", "MAS XML schema"],
        ["REQ-005", "Keep a change log of MAS form and schema changes and show which cells each change affects.", "Should", "Reg Reporting Lead"],
        ["REQ-006", "Preparer and approver must be different people (four-eyes) for each return.", "Must", "Regulatory Data Governance Policy v2.0"],
        ["REQ-007", "Provide a reviewer screen showing current vs prior month variance per cell, with a threshold of 10% or S$5m.", "Should", "Financial Controller"],
    ]
    if old:
        reqs = reqs[:4]
    docx(path, f"Business Requirements Document – MAS 610 Reporting Automation {version}", [
        ("1. Purpose", [
            "This BRD sets out what Kestrel Bay Bank needs from the MAS 610 reporting automation (project RegHub). "
            "Today the monthly returns are prepared in spreadsheets by the Regulatory Reporting team; the bank wants a "
            "repeatable, traceable process that starts from source data and ends with a validated XML submission file."]),
        ("2. Scope", [("bullets", scope),
                      "Out of scope for this release: the remaining MAS 610 reports (they get a functional spec but no automated values), and MAS 1003."]),
        ("3. Business requirements", [("table", reqs)]),
        ("4. Business rules", [
            "Amounts are reported in S$ thousands, rounded to the nearest thousand.",
            "B1 C8 (Cash and Balances) is the sum of GL accounts 10100 to 10399 (cash in vault, nostro balances and balances with MAS).",
            "Validation rule BU_0002: B1_2 D14 (Cash and Balances) must equal B1 C8. A breach must be explained in the submission pack.",
            "Counterparty sector for D2_I is derived from the bank counterparty type using the mapping table map_counterparty_types (e.g. RETAIL → natural person, CORP → non-financial corporation).",
        ] if not old else ["Amounts are reported in S$ thousands."]),
        ("5. Stakeholders", [("table", [["Role", "Name / team"],
                                         ["Business owner", "Financial Controller"],
                                         ["Regulatory Reporting Lead", "Finance - Regulatory Reporting"],
                                         ["Data owners", ", ".join(OWNERS)],
                                         ["Compliance", "Regulatory Compliance"],
                                         ["IT delivery", "RegHub delivery team"]])]),
        ("6. Acceptance", ["The business accepts the release when the November 2026 B1, B2 and D2_I values produced by RegHub "
                           "match the manually prepared returns within S$1k per cell, and all DCG rules in scope pass or are explained."]
         if not old else ["Acceptance criteria to be agreed."]),
    ], meta=f"Version {version} · Owner: Financial Controller · Status: {'Superseded' if old else 'Approved'}")


def build() -> None:
    if PROG.exists():
        shutil.rmtree(PROG)
    if MISC.exists():
        shutil.rmtree(MISC)

    # ---------------- Governance
    docx(PROG / "01 PMO" / "Steering Committee Minutes - 14 Nov 2026.docx",
         "RegHub Steering Committee – Minutes, 14 November 2026", [
             ("Attendees", ["CFO (chair), Financial Controller, Head of Regulatory Compliance, Regulatory Reporting Lead, "
                            "Head of Data Governance, RegHub delivery lead, Internal Audit (observer)."]),
             ("1. Decisions", [("bullets", [
                 "D-01: Go-live of automated B1, B2 and D2_I approved for the December 2026 reporting month, with a parallel run for November 2026.",
                 "D-02: The MAS XML schema (XSD v3.0) is the single reference for cell definitions; see ADR-007.",
                 "D-03: The D2_I S236/S237 finding (two cells resolve to the same tags) goes to Regulatory Compliance for interpretation before go-live.",
                 "D-04: The D4_I mismatch (88 cells use a dimension key that is in MAS's mapping workbook but not in the XSD) will be raised with MAS by Compliance.",
                 "D-05: Preparer/approver segregation in RegHub is mandatory from go-live (REQ-006)."])]),
             ("2. Risks and issues", [("table", [
                 ["ID", "Risk / issue", "Owner", "Status"],
                 ["R-04", "Late GL mappings for new nostro accounts break BU_0002 (see INC-2026-0412)", "Finance - Regulatory Reporting", "Mitigating"],
                 ["R-07", "Six XML element names differ between MAS mapping workbook and XSD", "RegHub delivery lead", "Open"],
                 ["R-09", "Key-person dependency on one SQL developer for cell mappings", "Financial Controller", "Open"]])]),
             ("3. Actions", [("bullets", [
                 "A-11: Regulatory Reporting Lead to complete November parallel run comparison by 5 Dec 2026.",
                 "A-12: Head of Data Governance to confirm data owners for all B1 cells in the cell mapping.",
                 "A-13: Delivery lead to present the DR test result at the next meeting."])]),
         ], meta="Classification: Internal")

    xlsx(PROG / "01 PMO" / "RACI - MAS610 Monthly Submission.xlsx", {
        "RACI": [
            ["Activity", "Financial Controller", "Reg Reporting Lead", "Data owners", "Compliance", "RegHub support", "CFO"],
            ["Load GL and risk datamart extracts (BD1)", "I", "A", "R", "", "R", ""],
            ["Run cell calculations for B1, B2, D2_I (BD2)", "I", "A/R", "C", "", "C", ""],
            ["Investigate validation rule failures (BD3-BD4)", "I", "A", "R", "C", "C", ""],
            ["Variance review vs prior month (BD4)", "A", "R", "C", "", "", ""],
            ["Generate and XSD-validate XML (BD5)", "I", "A", "", "", "R", ""],
            ["Approve return (four-eyes)", "A/R", "R", "", "C", "", "I"],
            ["Submit to MAS (BD6)", "I", "A/R", "", "I", "", "I"],
            ["Attest quarterly", "C", "C", "", "C", "", "A/R"],
        ],
        "Legend": [["Code", "Meaning"], ["R", "Responsible"], ["A", "Accountable"], ["C", "Consulted"], ["I", "Informed"]],
    })

    prs = Presentation()
    def slide(title, bullets, notes=""):
        s = prs.slides.add_slide(prs.slide_layouts[1])
        s.shapes.title.text = title
        tf = s.placeholders[1].text_frame
        tf.text = bullets[0]
        for b in bullets[1:]:
            tf.add_paragraph().text = b
        if notes:
            s.notes_slide.notes_text_frame.text = notes
    slide("RegHub – Weekly Status, Week 47 (2026)", ["Overall: AMBER", "Parallel run for November 2026 in progress", FICTION])
    slide("Progress this week", ["B1 and B2 values reconciled to the manual return for 21 of 23 cells",
                                  "D2_I: 804 of 819 cells populated from the risk datamart",
                                  "DCG validation: 17 of 17 B1 rules executed; BU_0002 failed once (INC-2026-0412, fixed)"],
          notes="B2 C8 Deposits and Balances = 1,250,000 (S$'000) matches the manual return.")
    slide("Risks needing attention", ["R-07: XML element name differences (6) – waiting on MAS clarification",
                                       "R-09: key-person dependency on SQL developer",
                                       "D2_I S236/S237 interpretation pending with Compliance"])
    slide("Next week", ["Complete parallel-run sign-off (A-11)", "DR failover test in UAT", "Reviewer training using the RegHub user guide"])
    (PROG / "01 PMO").mkdir(parents=True, exist_ok=True)
    prs.save(PROG / "01 PMO" / "Weekly Status Report W47.pptx")

    text(PROG / "01 PMO" / "UAT kickoff - meeting invite.txt", """
Subject: RegHub UAT kickoff
When: Monday 23 November 2026, 10:00-11:00 SGT
Where: Level 12, Room Merlion / Teams link in calendar
Please bring your laptop. Coffee and pastries provided.
Agenda to follow. Reply if you can't make it.
""")

    pdf(PROG / "Governance" / "Regulatory Data Governance Policy v2.0.pdf",
        "Regulatory Data Governance Policy – v2.0", [
            ("1. Purpose and scope", ["This policy sets the rules for data used in regulatory returns submitted by Kestrel Bay Bank, "
                                      "including MAS 610. It applies to every system, extract and spreadsheet that feeds a regulatory return."]),
            ("2. Data ownership", ["Every reported cell has exactly one named data owner, recorded in the cell mapping. "
                                   "The data owner is accountable for the accuracy and timeliness of the source data behind the cell.",
                                   ("bullets", [f"{o}" for o in OWNERS])]),
            ("3. Controls", [("bullets", [
                "C1 Four-eyes: the preparer and the approver of a return must be different people.",
                "C2 Validation: all applicable MAS business validation rules must run before submission; failures are explained in writing.",
                "C3 Traceability: each cell value must be reproducible from its documented source SQL.",
                "C4 Change control: changes to cell SQL follow the bank's change process and are logged.",
                "C5 Variance review: month-on-month variances above 10% or S$5m are explained by the data owner."])]),
            ("4. Record keeping", ["Submitted XML files, validation results and sign-off evidence are retained for at least 5 years."]),
            ("5. Exceptions", ["Exceptions require written approval from the Head of Data Governance and the Financial Controller, and expire after 90 days."]),
            ("6. Review", ["This policy is reviewed every year by the Data Governance Council. Version 2.0 was approved on 2 September 2026."]),
        ])

    pdf(PROG / "Governance" / "Internal Audit Report - Regulatory Reporting 2026.pdf",
        "Internal Audit Report – Regulatory Reporting (MAS 610), 2026", [
            ("Executive summary", ["Overall rating: Needs Improvement. The MAS 610 process relies on manual spreadsheets with limited "
                                   "traceability from reported cells back to source data. Management has launched project RegHub to address this."]),
            ("Findings", [("table", [
                ["Ref", "Finding", "Rating", "Agreed action", "Due"],
                ["IA-01", "No evidence of four-eyes review for 3 of 12 monthly returns", "High", "Enforce preparer/approver segregation in RegHub", "Dec 2026"],
                ["IA-02", "Validation failures not documented", "Medium", "Record explanation for every failed DCG rule", "Dec 2026"],
                ["IA-03", "Cell values not traceable to source", "High", "Maintain cell mapping with source SQL and data owner", "Dec 2026"],
                ["IA-04", "No DR test of the reporting process", "Medium", "Run annual DR test of RegHub", "Mar 2027"]])]),
            ("Scope and approach", ["Audit covered January to August 2026 returns for B1, B2 and D2_I, interviews with the "
                                    "Regulatory Reporting team and data owners, and re-performance of 40 sampled cells."]),
        ])

    # ---------------- Business
    brd(PROG / "Requirements" / "BRD - MAS610 Reporting Automation v1.2.docx", "v1.2")
    brd(PROG / "Requirements" / "Archive" / "BRD - MAS610 Reporting Automation v0.7 (old).docx", "v0.7", old=True)

    # ---------------- Architecture
    docx(PROG / "Design" / "Solution Architecture - RegHub MAS610 Platform v0.9.docx",
         "Solution Architecture Document – RegHub MAS 610 Platform v0.9", [
             ("1. Context", ["RegHub turns source data into validated MAS 610 returns. It replaces the spreadsheet process "
                             "described in the BRD and addresses Internal Audit findings IA-01 to IA-04."]),
             ("2. Architecture overview", [("bullets", [
                 "Source layer: General Ledger (gl_balances) and Risk Datamart (exposures, counterparties, positions).",
                 "Staging: daily extracts landed in the RegHub staging schema with as_of_date partitioning.",
                 "Tag engine: standard tags per axis (product P-, counterparty C-, location L-, currency CCY-, general G-, measure M-) built from the XSD dimension keys.",
                 "Cell calculation: each cell = its tags (AND across axes) + one measure, or a cell-specific SQL from the cell mapping.",
                 "Validation engine: runs the 397 MAS DCG business validation rules; results stored per run.",
                 "XML generator: builds the submission file and validates it against MAS 610 XML Schema v3.0 (see API spec).",
                 "Reviewer UI: variance review, rule explanations, four-eyes approval (see RegHub User Guide)."])]),
             ("3. Key design decisions", [("table", [
                 ["ADR", "Decision"],
                 ["ADR-007", "Use the MAS XSD as the single reference for cell definitions"],
                 ["ADR-008", "Tag SQL fragments are defined once per tag and reused by all cells"],
                 ["ADR-009", "No AI at run time: values are produced by deterministic SQL only"]])]),
             ("4. Non-functional", ["Monthly batch completes within 2 hours for B1, B2 and D2_I. RTO 8 hours, RPO 1 hour (see DR plan). "
                                    "Hosted on the bank's private cloud (see Environment Matrix)."]),
             ("5. Integration", ["Outbound: XML file uploaded to MAS through the bank's existing regulatory submission channel by the "
                                 "Regulatory Reporting Lead. RegHub does not connect to MAS directly."]),
         ], meta="Version 0.9 · Status: Draft for ARB")

    text(PROG / "Design" / "ADR-007 Use XSD as the single reference for cell definitions.md", """
# ADR-007: Use the MAS XSD as the single reference for cell definitions

Status: Accepted (Steering Committee decision D-02, 14 Nov 2026)

> Kestrel Bay Bank is fictional. Mock material for a knowledge-base pilot.

## Context
MAS publishes three overlapping descriptions of each MAS 610 cell: the reporting forms (PDF), the
XML-to-Excel template mapping workbook, and the XML schema (XSD v3.0). They disagree in places:
six XML element names are spelled differently between the mapping workbook and the XSD, and in
D4_I 88 cells use a dimension key that is not in the XSD.

## Decision
Treat the XSD as the reference. Each cell is one XML record: a value element (for example `B1_Amount`)
plus dimension keys (for example `Bk_Sfp_Assets=CashBalances`). The mapping workbook is used only to
place cells on the Excel template.

## Consequences
- Submission files always validate against the schema MAS checks.
- Mapping-workbook differences are logged as findings and raised with MAS (decision D-04).
- When MAS issues a new XSD, the change log shows every affected cell.
""")

    # ---------------- Application
    docx(PROG / "Application" / "RegHub User Guide - Reviewer.docx", "RegHub User Guide – Reviewer", [
        ("1. Who this guide is for", ["Approvers and reviewers of MAS 610 returns in RegHub."]),
        ("2. Signing in", ["Open RegHub from the Finance portal and sign in with your bank account. Reviewers need the role "
                           "REGHUB_APPROVER (see the RegHub Access Matrix)."]),
        ("3. Reviewing a return", [("bullets", [
            "Pick the reporting month and the report (B1, B2 or D2_I).",
            "The Variance tab shows each cell's current and prior value; rows above 10% or S$5m are highlighted.",
            "The Rules tab lists every DCG validation rule; a failed rule needs an explanation before you can approve.",
            "Click a cell to see its source SQL, source table and data owner."])]),
        ("4. Approving", ["Click Approve. RegHub blocks approval if you prepared the same return (four-eyes control C1)."]),
        ("5. Release notes – v1.3", [("bullets", ["Added D2_I sector view", "Export of rule explanations to PDF", "Fixed: variance threshold ignored negative values"])]),
    ])

    # ---------------- Technology
    text(PROG / "Design" / "XML Generator Service - API Spec.md", """
# XML Generator Service – API specification (v1)

> Kestrel Bay Bank is fictional. Mock material for a knowledge-base pilot.

Internal REST service in RegHub that builds the MAS 610 XML submission file from calculated cell values
and validates it against MAS 610 XML Schema v3.0.

## POST /v1/returns/{report}/xml
Build the XML for one report and reporting month.

Request body:
```json
{"as_of": "2026-11-30", "entity": "KBB-SG", "basis": "SG-inc: Singapore operations"}
```
Responses:
- `200` – `{ "file_id": "...", "xsd_valid": true, "records": 20 }`
- `422` – XSD validation failed; body lists `element`, `dimension_keys`, `error`.
- `409` – validation rules not yet run for this month.

## GET /v1/returns/{report}/xml/{file_id}
Download the generated XML file (`application/xml`).

## Rules
- Amounts are written in S$ thousands with no decimals.
- Each cell becomes one record: value element (e.g. `B1_Amount`) + dimension keys (e.g. `Bk_Sfp_Assets=CashBalances`).
- The service refuses to build a file if any blocking DCG rule failed without an explanation.
- Timeouts: 120 s per report. Retries are the caller's job.
""")

    # ---------------- Data
    xlsx(PROG / "Design" / "Data Lineage - B1 Assets.xlsx", {
        "B1 lineage": [["Cell", "Row label", "Source system", "Source table", "GL range", "Data owner", "Nov 2026 value (S$'000)"]]
        + [[c, l, "general_ledger", "gl_balances", g, o, v] for c, l, v, g, o in B1],
        "Notes": [["Note"], ["Values are from the November 2026 parallel run (pilot data, fictional bank)."],
                  ["B1 C8 Cash and Balances = cash in vault + nostros + balances with MAS (GL 10100-10399)."],
                  ["Lineage for B2 and D2_I is in progress (action A-12)."]],
    })

    xlsx(PROG / "Data" / "Source System Data Dictionary - Risk Datamart.xlsx", {
        "Tables": [["Table", "Description", "Grain", "Refresh"],
                   ["exposures", "Credit exposures by counterparty, country and product", "one row per counterparty x product x date", "Daily 02:00 SGT"],
                   ["counterparties", "Counterparty master with bank counterparty type and country", "one row per counterparty", "Daily 01:30 SGT"],
                   ["positions", "Positions by bank product code, counterparty and currency", "one row per position x date", "Daily 02:00 SGT"],
                   ["gl_balances", "General ledger balances (from the GL, copied nightly)", "one row per GL code x date", "Daily 23:30 SGT"]],
        "Columns": [["Table", "Column", "Type", "Description"],
                    ["exposures", "as_of_date", "TEXT", "Reporting date (YYYY-MM-DD)"],
                    ["exposures", "counterparty", "TEXT", "Counterparty ID"],
                    ["exposures", "counterparty_type", "TEXT", "Bank counterparty type (BNK, CBK, CORP, RETAIL, GOVT, INS, INTLORG, SOLEPROP, STATBOARD)"],
                    ["exposures", "country", "TEXT", "ISO country of the counterparty"],
                    ["exposures", "product", "TEXT", "Bank product code"],
                    ["exposures", "amount_sgd", "REAL", "Outstanding amount in SGD"],
                    ["counterparties", "bank_cpty_type", "TEXT", "Mapped to MAS sector via map_counterparty_types"],
                    ["counterparties", "location_flag", "TEXT", "SG = resident in Singapore"],
                    ["positions", "bank_product_code", "TEXT", "Mapped to MAS product family via map_products (e.g. MORTGAGE → LOANS)"],
                    ["positions", "ccy", "TEXT", "ISO currency"],
                    ["gl_balances", "gl_code", "TEXT", "GL account; ranges map to B1/B2 rows (see B1 lineage)"],
                    ["gl_balances", "balance_sgd", "REAL", "Closing balance in SGD"]],
    })

    # ---------------- Infrastructure
    xlsx(PROG / "Infra" / "Environment Matrix - RegHub.xlsx", {
        "Environments": [["Environment", "Purpose", "App host", "Database", "Data", "Batch schedule"],
                         ["DEV", "Development", "reghub-dev-app01", "PostgreSQL 16 (dev cluster)", "Synthetic", "On demand"],
                         ["SIT", "System integration test", "reghub-sit-app01", "PostgreSQL 16 (test cluster)", "Masked copy", "Daily 03:00"],
                         ["UAT", "Business acceptance, parallel run", "reghub-uat-app01/02", "PostgreSQL 16 (uat cluster)", "Production copy (restricted)", "BD1-BD5 03:00"],
                         ["PROD", "Live monthly reporting", "reghub-prd-app01/02", "PostgreSQL 16 HA (primary + standby)", "Production", "BD1-BD5 03:00"],
                         ["DR", "Disaster recovery for PROD", "reghub-dr-app01", "PostgreSQL 16 standby (async replica)", "Production replica", "Standby"]],
    })
    docx(PROG / "Infra" / "DR Plan - Regulatory Reporting.docx", "Disaster Recovery Plan – RegHub (Regulatory Reporting)", [
        ("1. Objectives", ["RTO 8 hours and RPO 1 hour for RegHub production during the reporting window (BD1 to BD6)."]),
        ("2. Topology", ["Production runs active/passive in the primary data centre with an asynchronous PostgreSQL replica in the DR site "
                         "(see Environment Matrix). Generated XML files are written to replicated storage."]),
        ("3. Failover steps", [("bullets", [
            "Declare the incident and inform the Regulatory Reporting Lead.",
            "Promote the DR PostgreSQL replica and start reghub-dr-app01.",
            "Re-run the batch from the last completed stage (runs are idempotent).",
            "Confirm validation results match the last good run before generating XML."])]),
        ("4. Testing", ["Annual DR test (Internal Audit action IA-04). First test planned in UAT in December 2026."]),
    ])

    # ---------------- Security
    xlsx(PROG / "Security" / "RegHub Access Matrix.xlsx", {
        "Roles": [["Role", "Who", "Prepare return", "Edit cell SQL", "Explain rule failure", "Approve return", "Generate XML", "Admin"],
                  ["REGHUB_PREPARER", "Regulatory Reporting analysts", "Y", "N", "Y", "N", "N", "N"],
                  ["REGHUB_APPROVER", "Financial Controller, Reg Reporting Lead", "N", "N", "Y", "Y", "Y", "N"],
                  ["REGHUB_DATA_OWNER", "Data owners (" + ", ".join(OWNERS[:3]) + ", …)", "N", "N", "Y", "N", "N", "N"],
                  ["REGHUB_DEVELOPER", "RegHub delivery team (non-prod only)", "N", "Y", "N", "N", "N", "N"],
                  ["REGHUB_ADMIN", "RegHub support", "N", "N", "N", "N", "N", "Y"]],
        "SoD rules": [["Rule", "Description"],
                      ["SoD-1", "A user cannot hold REGHUB_PREPARER and REGHUB_APPROVER at the same time"],
                      ["SoD-2", "REGHUB_DEVELOPER has no access to production data"],
                      ["SoD-3", "Access is recertified quarterly by the Financial Controller"]],
    })
    text(PROG / "Security" / "Threat Model - XML Submission.md", """
# Threat model – XML submission path (STRIDE)

> Kestrel Bay Bank is fictional. Mock material for a knowledge-base pilot.

Scope: from the XML Generator Service to the upload of the file to MAS by the Regulatory Reporting Lead.

| Threat (STRIDE) | Example | Control |
|---|---|---|
| Spoofing | Someone uploads a file pretending to be the approver | Upload only by named REGHUB_APPROVER users with MFA |
| Tampering | XML edited after approval | SHA-256 of the approved file stored; checked before upload |
| Repudiation | Approver denies approving | Approval events logged with user, time and file hash |
| Information disclosure | XML file left on a shared drive | Files kept only in RegHub storage; no export to shared drives |
| Denial of service | Batch fails on BD5 | DR plan, idempotent re-runs |
| Elevation of privilege | Developer changes production cell SQL | SoD-2; change control C4 |

Residual risk: manual upload step remains; accepted by the Steering Committee until MAS API submission is available.
""")

    # ---------------- Operations
    docx(PROG / "Ops" / "Runbook - MAS610 Month-End Submission.docx", "Runbook – MAS 610 Month-End Submission", [
        ("1. Timeline", [("table", [
            ["Business day", "Step", "Owner"],
            ["BD1", "Confirm GL and risk datamart extracts loaded for the month-end as_of_date", "RegHub support"],
            ["BD2", "Run cell calculations for B1, B2, D2_I", "Reg Reporting analyst"],
            ["BD3", "Run DCG validation rules; open a ticket for each failure", "Reg Reporting analyst"],
            ["BD4", "Data owners explain failures and variances above 10% or S$5m", "Data owners"],
            ["BD5", "Generate XML and validate against XSD v3.0; four-eyes approval", "Reg Reporting Lead / Financial Controller"],
            ["BD6", "Upload to MAS and file evidence", "Reg Reporting Lead"]])]),
        ("2. Commands", ["Regenerate the functional specs if MAS published changes: python -m mas610 build, then python -m mas610 spec all.",
                         "Run the test plan before the monthly run: python -m mas610 test all. All tests must pass or be waived by the Reg Reporting Lead."]),
        ("3. Common failures", [("table", [
            ["Symptom", "Likely cause", "Fix"],
            ["BU_0002 fails (B1_2 D14 ≠ B1 C8)", "New nostro GL account not in range 10100-10399", "Add the GL code to the cell mapping; re-run BD2 (see INC-2026-0412)"],
            ["XSD validation error on element name", "Mapping workbook spelling differs from XSD", "Use the XSD name (ADR-007)"],
            ["D2_I values zero for a sector", "Counterparty type not mapped", "Update map_counterparty_types"]])]),
        ("4. Escalation", ["If the return cannot be approved by BD5 17:00, the Reg Reporting Lead informs the Financial Controller and Regulatory Compliance."]),
    ])
    pdf(PROG / "Ops" / "Incident Report INC-2026-0412 - B1 validation failure.pdf",
        "Incident Report INC-2026-0412 – B1 validation failure (BU_0002)", [
            ("Summary", ["During the November 2026 parallel run, DCG rule BU_0002 failed: B1_2 D14 (Cash and Balances) did not equal "
                         "B1 C8 (Cash and Balances). The difference was S$2,350k."]),
            ("Timeline", [("bullets", ["BD3 09:10 – rule failure detected by the validation engine.",
                                       "BD3 11:30 – Finance - Regulatory Reporting traced the gap to a new nostro account (GL 10412) opened in October.",
                                       "BD3 15:00 – GL 10412 reclassified into the cash range; cell C8 recalculated; rule passed."])]),
            ("Root cause", ["The new nostro account was created outside the GL range 10100-10399 used by the B1 C8 cell SQL, "
                            "so it was included in B1_2 but not in B1."]),
            ("Actions", [("table", [["Action", "Owner", "Due"],
                                    ["Add a monthly check for new GL accounts not covered by any cell mapping", "RegHub delivery lead", "15 Dec 2026"],
                                    ["Update runbook common-failures table", "Reg Reporting Lead", "Done"]])]),
            ("Impact", ["None on regulatory submissions: the parallel run is not submitted. Logged as risk R-04."]),
        ])

    # ---------------- Noise (should be tagged N)
    MISC.mkdir(parents=True, exist_ok=True)
    text(MISC / "Team lunch poll - Friday.txt", """
Friday team lunch – vote by Thursday noon!
1. Chicken rice at the hawker centre
2. Pizza in the pantry
3. Korean BBQ (if budget allows)
Current votes: 1 = 4, 2 = 2, 3 = 5
""")
    shutil.copy(PROG / "Requirements" / "BRD - MAS610 Reporting Automation v1.2.docx",
                MISC / "Copy of BRD - MAS610 Reporting Automation v1.2.docx")
    d = Document(); d.add_heading("Meeting Notes", 0)
    for f in ["Date:", "Attendees:", "Agenda:", "Notes:", "Actions:"]:
        d.add_paragraph(f)
    d.save(MISC / "Template - Meeting Notes (blank).docx")
    (MISC / "~$lution Architecture - RegHub MAS610 Platform v0.9.docx").write_bytes(b"\x0bkbb.analyst" + b"\x00" * 150)
    xlsx(MISC / "Personal - Expense claim Nov 2026.xlsx", {
        "Claim": [["Date", "Item", "Amount (SGD)"], ["2026-11-03", "Taxi to client site", 18.40],
                  ["2026-11-14", "Team dinner (approved)", 62.00], ["2026-11-20", "Mobile data top-up", 15.00]]})
    png(MISC / "team_offsite_photo.png")
    text(MISC / "notes - random.txt", """
random notes
- ask Priya re the D2_I thing??
- XSD v3 vs mapping wb – element names differ, 6 of them I think
- buy printer ink
- parallel run ok-ish, B1 mostly matches
- dentist thu 4pm
""")


if __name__ == "__main__":
    build()
    files = [p for p in ROOT.rglob("*") if p.is_file() and "mas610_doc_workbench" not in p.parts]
    print(f"{len(files)} mock files written under {ROOT}")
    for p in sorted(files):
        print(" ", p.relative_to(ROOT))
