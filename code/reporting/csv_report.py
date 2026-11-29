"""CSV export adapter for ContractReport."""
import csv
from common.schemas import ContractReport
from reporting.report_builder import build_tabular_report


def render_csv_report(report: ContractReport) -> str:
    rows = build_tabular_report(report)
    fields = ["Clause", "Status", "Risk", "Retrieval score", "Retrieval method", "Analysis method", "Explanation", "Playbook Position",
              "Citation", "Source", "Citation Start", "Citation End", "Recommendation"]
    import io
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=fields)
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue()


def write_csv_report(report: ContractReport, output_path: str):
    with open(output_path, "w", newline="", encoding="utf-8") as target:
        target.write(render_csv_report(report))
