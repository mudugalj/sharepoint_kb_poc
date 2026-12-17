"""Exercise source-to-target retrieval from a large workbook and Spark metadata JSON."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from kb import config
from kb.db import connect, init_db
from kb.indexer import build_index
from kb.scan import Progress, run_scan
from kb.search import content_search


def _write_lineage_workbook(path: Path, row_count: int = 10_000) -> None:
    from openpyxl import Workbook

    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet("Synthetic MAS610 D2 lineage")
    sheet.append([
        "lineage_id", "report_code", "business_area", "source_system", "source_table",
        "source_column", "target_report", "target_cell", "target_field",
        "transformation_logic", "scala_spark_expression",
    ])
    for row_number in range(1, row_count + 1):
        is_tail = row_number == row_count
        sheet.append([
            f"SYN-LINEAGE-{row_number:05d}",
            "MAS610_D2",
            "Loans" if row_number % 2 else "Deposits",
            "LoanServicing" if is_tail else ("LoanServicing" if row_number % 2 else "DepositLedger"),
            "loan_account" if is_tail else ("loan_account" if row_number % 2 else "deposit_account"),
            "interest_due_amt" if is_tail else ("principal_outstanding" if row_number % 2 else "available_balance"),
            "MAS610_D2",
            "D2!R010C004" if is_tail else f"D2!R{row_number % 80 + 1:03d}C{row_number % 12 + 1:03d}",
            "D2_LOAN_INTEREST_RECEIVABLE" if is_tail else f"D2_SYNTHETIC_FIELD_{row_number:05d}",
            ("Synthetic rule: include active loans, convert interest_due_amt to SGD using the month-end FX rate, "
             "then aggregate by reporting entity. This row is test data, not an official MAS requirement."
             if is_tail else "Synthetic mapping; see the report specification for the applicable rule."),
            ("when(status == 'ACTIVE', interest_due_amt * fx.rate).otherwise(0)"
             if is_tail else f"col(source_field_{row_number}).alias(target_field_{row_number})"),
        ])
    workbook.save(path)


def _write_spark_metadata(path: Path) -> None:
    path.write_text(json.dumps({
        "metadata": {
            "project": "Synthetic MAS 610 regulatory reporting lineage",
            "description": "Demo data only; not an authoritative regulatory interpretation.",
            "report_code": "MAS610_D2",
        },
        "sourceDfPipeline": [
            {"ID": "deposit_ledger_df", "Options": [
                {"key": "type", "value": "jdbc"},
                {"key": "source", "value": "synthetic.deposit_account"},
            ]},
        ],
        "derivedDfPipeline": [
            {"ID": "deposit_interest_df", "Options": [{"key": "type", "value": "map"}]},
            {"ID": "d2_deposit_output_df", "Options": [{"key": "type", "value": "agg"}]},
        ],
        "derivedDfPipelineMappingMP": [
            {"ID": "deposit_interest_df", "Options": [
                {"key": "col(deposit_ledger_df.interest_accrued_amt).alias(interest_accrued_amt)"},
                {"key": "expr(interest_accrued_amt * fx.month_end_rate).alias(D2_DEPOSIT_INTEREST_PAYABLE)"},
            ]},
        ],
        "derivedDfPipelineMapSrcMap": [
            {"ID": "deposit_interest_df", "Options": [{"key": "source", "value": "deposit_ledger_df"}]},
        ],
        "outputDfPipeline": [
            {"ID": "d2_deposit_output_df", "Options": [
                {"key": "type", "value": "jdbc"},
                {"key": "target", "value": "synthetic.mas610_d2_deposit_summary"},
            ]},
        ],
        "lineageRows": [
            {
                "lineage_id": "SYN-JSON-D2-0001",
                "report_code": "MAS610_D2",
                "source_system": "DepositLedger",
                "source_table": "deposit_account",
                "source_column": "interest_accrued_amt",
                "target_table": "synthetic.mas610_d2_deposit_summary",
                "target_field": "D2_DEPOSIT_INTEREST_PAYABLE",
                "transformation_logic": "Multiply accrued deposit interest by the month-end FX rate; aggregate by reporting entity.",
                "scala_spark_expression": "col('interest_accrued_amt') * fx.month_end_rate",
                "plain_english": "This synthetic mapping converts accrued deposit interest to the reporting currency and sums it into the D2 deposit-interest target.",
            },
        ],
    }, indent=2), encoding="utf-8")


def _write_scala_pipeline(path: Path) -> None:
    path.write_text(
        """// Synthetic demonstration only; not an official MAS reporting rule.
object SyntheticD2Lineage {
  def buildLoanInterest(loanAccount: DataFrame, fxRates: DataFrame): DataFrame = {
    val activeLoans = loanAccount.filter(col("status") === "ACTIVE")
    activeLoans
      .join(fxRates, Seq("currency_code", "reporting_date"), "left")
      .withColumn("D2_LOAN_INTEREST_RECEIVABLE", col("interest_due_amt") * col("month_end_rate"))
      .groupBy("reporting_entity")
      .agg(sum("D2_LOAN_INTEREST_RECEIVABLE").as("D2_LOAN_INTEREST_RECEIVABLE"))
  }
}
""",
        encoding="utf-8",
    )


class LineageRetrievalTests(unittest.TestCase):
    def test_large_excel_tail_and_spark_json_lineage_are_searchable(self):
        with tempfile.TemporaryDirectory(prefix="kb_lineage_test_") as temp:
            root = Path(temp)
            docs = root / "docs"
            docs.mkdir()
            _write_lineage_workbook(docs / "MAS610_D2_Loans_Deposits_Lineage.xlsx")
            _write_spark_metadata(docs / "MAS610_D2_Deposit_Spark_Metadata.json")
            _write_scala_pipeline(docs / "MAS610_D2_Loan_Interest.scala")

            old_db = config.SETTINGS["db_path"]
            old_reports = config.SETTINGS["reports_dir"]
            old_graphify = config.SETTINGS["graphify"]
            old_use_llm = config.SETTINGS["tagging"]["use_llm"]
            config.SETTINGS["db_path"] = str(root / "test.sqlite")
            config.SETTINGS["reports_dir"] = str(root / "reports")
            config.SETTINGS["graphify"] = {
                **old_graphify, "output_dir": str(root / "graphify"),
            }
            config.SETTINGS["tagging"]["use_llm"] = False
            try:
                init_db()
                run_scan(root=docs, progress=Progress(log_dir=root / "logs"))
                with connect() as db:
                    db.execute("UPDATE files SET kb_relevant='Y', primary_domain='Data'")
                    build_index(db)
                    workbook_hits = content_search(
                        db, "D2_LOAN_INTEREST_RECEIVABLE interest_due_amt month-end FX", limit=20
                    )
                    json_hits = content_search(
                        db, "D2_DEPOSIT_INTEREST_PAYABLE interest_accrued_amt month-end FX", limit=20
                    )
                    scala_hits = content_search(
                        db, "D2_LOAN_INTEREST_RECEIVABLE interest_due_amt reporting_entity", limit=20
                    )

                workbook_text = "\n".join(hit["text"] for hit in workbook_hits)
                json_text = "\n".join(hit["text"] for hit in json_hits)
                self.assertIn("SYN-LINEAGE-10000", workbook_text)
                for field in ("interest_due_amt", "D2_LOAN_INTEREST_RECEIVABLE", "month-end FX rate"):
                    self.assertIn(field, workbook_text)
                for field in (
                    "deposit_account", "interest_accrued_amt", "D2_DEPOSIT_INTEREST_PAYABLE",
                    "month_end_rate", "transformation_logic",
                ):
                    self.assertIn(field, json_text)
                self.assertTrue(any("activeLoans" in hit["text"] for hit in scala_hits))
            finally:
                config.SETTINGS["db_path"] = old_db
                config.SETTINGS["reports_dir"] = old_reports
                config.SETTINGS["graphify"] = old_graphify
                config.SETTINGS["tagging"]["use_llm"] = old_use_llm


if __name__ == "__main__":
    unittest.main()
