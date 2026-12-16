# Copyright 2026 The Krkn Authors
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

import datetime
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from krkn_lib.models.k8s import ResiliencyReport
from krkn_lib.models.telemetry import ChaosRunTelemetry, ScenarioTelemetry
from reportlab.platypus import Table

from krkn.resiliency.resiliency import Resiliency
from krkn.summarized_reports.transform import build_chaos_report, build_chaos_report_pdf
from krkn.summarized_reports.transform_html import build_chaos_report_html

EXPECTED_SCORE_ROWS = [
    ["a.yaml", "Weight: 1.0x", "0 / 100"],
    ["a.yaml", "Weight: 3.0x", "100 / 100"],
]


class TestRepeatedScenarioScores(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        alerts = self.directory / "alerts.yaml"
        alerts.write_text("- {expr: 'latency > 5', severity: critical, description: latency}\n")
        self.res = Resiliency(str(alerts))
        self.run_data = ChaosRunTelemetry()

    def score_windows(self, *, objects=False, reverse=False, second="a.yaml"):
        prom = Mock()
        violation = [{"values": [[200 if reverse else 100, "8"]]}]
        prom.process_prom_query_in_range.side_effect = (
            [[], violation] if reverse else [violation, []]
        )
        for name, start, weight in [("a.yaml", 100, 1), (second, 200, 3)]:
            item = {"scenario": name, "start_timestamp": start, "end_timestamp": start + 59}
            if objects:
                item = ScenarioTelemetry(item)
            self.run_data.scenarios.append(item)
            self.res.add_scenario_reports(
                scenario_telemetries=[item],
                prom_cli=prom,
                scenario_type="pod_scenarios",
                batch_start_dt=datetime.datetime.fromtimestamp(start),
                batch_end_dt=datetime.datetime.fromtimestamp(start + 59),
                weight=weight,
            )
        self.res.attach_compact_to_telemetry(self.run_data)
        self.res.finalize_report(
            prom_cli=prom,
            total_start_time=datetime.datetime.fromtimestamp(100),
            total_end_time=datetime.datetime.fromtimestamp(259),
        )
        summary = self.res.get_summary()
        self.run_data.overall_resiliency_report = ResiliencyReport(json_object=summary)
        return {
            "telemetry": json.loads(self.run_data.to_json()),
            "resiliency_report": self.res.get_detailed_report(),
        }

    def test_dict_scores_survive_serialization(self):
        data = self.score_windows()["telemetry"]
        scores = [s["resiliency_report"]["resiliency_score"] for s in data["scenarios"]]
        self.assertEqual(scores, [0, 100])
        self.assertEqual(data["overall_resiliency_report"]["scenarios"], {"a.yaml": 100})
        self.assertEqual(data["overall_resiliency_report"]["resiliency_score"], 75)

    def test_object_scores_in_reverse_order(self):
        data = self.score_windows(objects=True, reverse=True)["telemetry"]
        scores = [s["resiliency_report"]["resiliency_score"] for s in data["scenarios"]]
        self.assertEqual(scores, [100, 0])
        self.assertEqual(data["overall_resiliency_report"]["resiliency_score"], 25)

    def test_unscored_execution_does_not_inherit_another_score(self):
        self.run_data.scenarios.append({"scenario": "a.yaml"})
        data = self.score_windows(second="b.yaml")["telemetry"]
        self.assertNotIn("resiliency_report", data["scenarios"][0])
        self.assertEqual(data["scenarios"][1]["resiliency_report"]["resiliency_score"], 0)

    def test_distinct_names(self):
        data = self.score_windows(second="b.yaml")
        self.assertEqual(
            data["telemetry"]["overall_resiliency_report"]["scenarios"],
            {"a.yaml": 0, "b.yaml": 100},
        )
        self.assertIn("(0×1.0 + 100×3.0) ÷ 4.0 = 75", build_chaos_report(data))

    def test_attach_without_precomputed_compact_scores(self):
        self.score_windows()
        self.run_data.scenarios = [{"scenario": "a.yaml"}, {"scenario": "a.yaml"}]
        self.res.attach_compact_to_telemetry(self.run_data)
        scores = [s["resiliency_report"]["resiliency_score"] for s in self.run_data.scenarios]
        self.assertEqual(scores, [0, 100])

    def test_reordered_executions_with_one_missing_score(self):
        self.score_windows()
        items = self.run_data.scenarios
        items.reverse()
        del items[0]["resiliency_report"]
        self.res.attach_compact_to_telemetry(self.run_data)
        scores = [s["resiliency_report"]["resiliency_score"] for s in self.run_data.scenarios]
        self.assertEqual(scores, [100, 0])

    def test_partial_compact_result_recovers_missing_score(self):
        self.score_windows()
        first = self.run_data.scenarios[0]
        del first["resiliency_report"]["resiliency_score"]
        self.res.attach_compact_to_telemetry(self.run_data)
        self.assertEqual(first["resiliency_report"]["resiliency_score"], 0)

    def test_ambiguous_window_does_not_borrow_a_score(self):
        self.score_windows()
        first, second = self.run_data.scenarios
        second.update(start_timestamp=100, end_timestamp=159)
        reports = self.res.scenario_reports
        reports[1]["window"] = reports[0]["window"]
        del first["resiliency_report"]
        self.res.attach_compact_to_telemetry(self.run_data)
        self.assertNotIn("resiliency_report", first)
        self.assertEqual(second["resiliency_report"]["resiliency_score"], 100)

    def test_reordered_executions_keep_inline_scores(self):
        self.score_windows(objects=True)
        self.run_data.scenarios.reverse()
        self.res.attach_compact_to_telemetry(self.run_data)
        scores = [s["resiliency_report"]["resiliency_score"] for s in self.run_data.scenarios]
        self.assertEqual(scores, [100, 0])

    def test_legacy_weight_only_details(self):
        data = self.score_windows(second="b.yaml")
        for window in data["resiliency_report"]["scenarios"]:
            del window["score"]
        self.assertIn("(0×1.0 + 100×3.0) ÷ 4.0 = 75", build_chaos_report(data))

    def test_partial_details_keep_summary_only_scenario(self):
        data = self.score_windows(second="b.yaml")
        del data["resiliency_report"]["scenarios"][0]
        self.assertIn("(0×1 + 100×3.0) ÷ 4.0 = 75", build_chaos_report(data))

    def test_extra_detail_does_not_change_summary_calculation(self):
        data = self.score_windows(second="b.yaml")
        data["resiliency_report"]["scenarios"].append(
            {"name": "other.yaml", "score": 0, "weight": 4}
        )
        report = build_chaos_report(data)
        self.assertNotIn("other.yaml", report)
        self.assertIn("(0×1.0 + 100×3.0) ÷ 4.0 = 75", report)

    def test_inconsistent_detail_score_falls_back_to_summary(self):
        data = self.score_windows(second="b.yaml")
        data["resiliency_report"]["scenarios"][0]["score"] = 100
        self.assertIn("(0×1.0 + 100×3.0) ÷ 4.0 = 75", build_chaos_report(data))

    def test_text_calculation_includes_both_windows(self):
        report = build_chaos_report(self.score_windows())
        self.assertIn("(0×1.0 + 100×3.0) ÷ 4.0 = 75", report)
        self.assertEqual(report.count("(weight: "), 2)

    def test_html_score_rows_and_total_weight(self):
        path = self.directory / "report.html"
        build_chaos_report_html(self.score_windows(), str(path))
        html = path.read_text()
        self.assertIn("Total weight: 4.0x", html)
        rows = [
            [re.sub(r"<[^>]+>", "", cell) for cell in re.findall(r"<td>(.*?)</td>", row)]
            for row in html.split("</tr>")
            if "<td>Weight:" in row
        ]
        self.assertEqual(rows, EXPECTED_SCORE_ROWS)

    @patch("reportlab.platypus.SimpleDocTemplate.build")
    def test_pdf_score_rows_and_total_weight(self, build):
        build_chaos_report_pdf(self.score_windows(), str(self.directory / "report.pdf"))
        paragraphs = [
            p.getPlainText() for p in build.call_args.args[0] if hasattr(p, "getPlainText")
        ]
        self.assertIn("Total weight: 4.0x", " ".join(paragraphs))
        tables = [p for p in build.call_args.args[0] if isinstance(p, Table)]
        rows = [[cell.getPlainText() for cell in row] for row in tables[-1]._cellvalues]
        self.assertEqual(rows[0], ["Scenario", "Weight", "Score"])
        self.assertEqual(rows[1:], EXPECTED_SCORE_ROWS)
