#!/usr/bin/env python
#
# Copyright 2025 The Krkn Authors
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

"""Resiliency evaluation orchestrator for Krkn chaos runs.

This module provides the `Resiliency` class which loads the canonical
`alerts.yaml`, executes every SLO expression against Prometheus in the
chaos-test time window, determines pass/fail status and calculates an
overall resiliency score using the generic weighted model implemented
in `krkn.resiliency.score`.
"""

from __future__ import annotations

import datetime
import logging
import os
from typing import Dict, List, Any, Optional, Tuple

import yaml
import json
import dataclasses
from krkn_lib.models.telemetry import ChaosRunTelemetry

from krkn_lib.prometheus.krkn_prometheus import KrknPrometheus
from krkn.prometheus.collector import evaluate_slos
from krkn.resiliency.score import calculate_resiliency_score


class Resiliency:  
    """Central orchestrator for resiliency scoring."""

    def __init__(self, alerts_yaml_path: str):
       
        if not os.path.exists(alerts_yaml_path):
            raise FileNotFoundError(f"alerts file not found: {alerts_yaml_path}")
        with open(alerts_yaml_path, "r", encoding="utf-8") as fp:
            raw_yaml_data = yaml.safe_load(fp)
        logging.info("Loaded SLO configuration from %s", alerts_yaml_path)

        self._slos = self._normalise_alerts(raw_yaml_data)
        self._results: Dict[str, bool] = {}
        self._score: Optional[int] = None
        self._breakdown: Optional[Dict[str, int]] = None
        self._health_check_results: Dict[str, bool] = {}
        self.scenario_reports: List[Dict[str, Any]] = []
        self.summary: Optional[Dict[str, Any]] = None
        self.detailed_report: Optional[Dict[str, Any]] = None

    # ---------------------------------------------------------------------
    # Public API
    # ---------------------------------------------------------------------

    def calculate_score(
        self,
        *,
        health_check_results: Optional[Dict[str, bool]] = None,
    ) -> int:
        """Calculate the resiliency score using collected SLO results."""
        slo_defs = {slo["name"]: {"severity": slo["severity"], "weight": slo.get("weight")} for slo in self._slos}
        score, breakdown = calculate_resiliency_score(
            slo_definitions=slo_defs,
            prometheus_results=self._results,
            health_check_results=health_check_results or {},
        )
        self._score = score
        self._breakdown = breakdown
        self._health_check_results = health_check_results or {}
        return score

    def to_dict(self) -> Dict[str, Any]:
        """Return a dictionary ready for telemetry output."""
        if self._score is None:
            raise RuntimeError("calculate_score() must be called before to_dict()")
        return {
            "score": self._score,
            "breakdown": self._breakdown,
            "slo_results": self._results,
            "health_check_results": getattr(self, "_health_check_results", {}),
        }

    # ------------------------------------------------------------------
    # Scenario-based resiliency evaluation
    # ------------------------------------------------------------------
    def add_scenario_report(
        self,
        *,
        scenario_name: str,
        prom_cli: KrknPrometheus,
        start_time: datetime.datetime,
        end_time: datetime.datetime,
        weight: float | int = 1,
        health_check_results: Optional[Dict[str, bool]] = None,
    ) -> int:
        """
        Evaluate SLOs for a single scenario window and store the result.

        Args:
            scenario_name: Human-friendly scenario identifier.
            prom_cli: Initialized KrknPrometheus instance.
            start_time: Window start.
            end_time: Window end.
            weight: Weight to use for the final weighted average calculation (must be > 0).
            health_check_results: Optional mapping of custom health-check name ➡ bool.
        Returns:
            The calculated integer resiliency score (0-100) for this scenario.
        """
        # Validate weight
        try:
            weight = float(weight)
            if weight <= 0:
                logging.warning(
                    f"Invalid weight {weight} for scenario '{scenario_name}' (must be > 0). Using default weight=1"
                )
                weight = 1
        except (TypeError, ValueError):
            logging.warning(
                f"Invalid weight type '{weight}' for scenario '{scenario_name}' (must be numeric). Using default weight=1"
            )
            weight = 1

        slo_display_names: Dict[str, str] = {}
        slo_results = evaluate_slos(
            prom_cli=prom_cli,
            slo_list=self._slos,
            start_time=start_time,
            end_time=end_time,
            rendered_names=slo_display_names,
        )
        slo_defs = {slo["name"]: {"severity": slo["severity"], "weight": slo.get("weight")} for slo in self._slos}
        score, breakdown = calculate_resiliency_score(
            slo_definitions=slo_defs,
            prometheus_results=slo_results,
            health_check_results=health_check_results or {},
        )
        scenario_report: Dict[str, Any] = {
            "name": scenario_name,
            "window": {
                "start": start_time.isoformat(),
                "end": end_time.isoformat(),
            },
            "score": score,
            "weight": weight,
            "breakdown": breakdown,
            "slo_results": slo_results,
            "health_check_results": health_check_results or {},
        }
        if slo_display_names:
            scenario_report["slo_display_names"] = slo_display_names
        self.scenario_reports.append(scenario_report)
        return score

    def _merge_scenario_slo_results(self) -> Dict[str, bool]:
        """Merge SLO results from all per-scenario evaluations.

        A SLO is considered failed if it failed in *any* scenario window.
        This avoids a redundant full-window Prometheus query by reusing the
        results already collected during ``add_scenario_report()`` calls.
        """
        merged: Dict[str, bool] = {}
        for rep in self.scenario_reports:
            for name, passed in rep["slo_results"].items():
                if name in merged:
                    merged[name] = merged[name] and passed
                else:
                    merged[name] = passed
        return merged

    def finalize_report(
        self,
        *,
        prom_cli: KrknPrometheus,
        total_start_time: datetime.datetime,
        total_end_time: datetime.datetime,
    ) -> None:
        if not self.scenario_reports:
            raise RuntimeError("No scenario reports added – nothing to finalize")

        # ---------------- Weighted average (primary resiliency_score) ----------
        total_weight = sum(rep["weight"] for rep in self.scenario_reports)

        if total_weight <= 0:
            logging.error(
                f"Invalid total weight {total_weight} (sum of all scenario weights). "
                "All scenario weights must be positive numbers. Defaulting to simple average."
            )
            # Fallback to simple average if weights are invalid
            resiliency_score = int(sum(rep["score"] for rep in self.scenario_reports) / len(self.scenario_reports))
        else:
            weighted_sum = sum(rep["score"] * rep["weight"] for rep in self.scenario_reports)
            resiliency_score = int(weighted_sum / total_weight)

        logging.info(f"Calculated weighted resiliency score: {resiliency_score}/100 (weighted average of {len(self.scenario_reports)} scenarios)")

        logging.info(
            "Deriving full-run SLO results by merging %d per-scenario evaluations",
            len(self.scenario_reports),
        )
        full_slo_results = self._merge_scenario_slo_results()
        slo_defs = {slo["name"]: {"severity": slo["severity"], "weight": slo.get("weight")} for slo in self._slos}
        _overall_score, full_breakdown = calculate_resiliency_score(
            slo_definitions=slo_defs,
            prometheus_results=full_slo_results,
            health_check_results={},
        )

        self.summary = {
            "scenarios": {rep["name"]: rep["score"] for rep in self.scenario_reports},
            "resiliency_score": resiliency_score,
            "passed_slos": full_breakdown.get("passed", 0),
            "total_slos": full_breakdown.get("passed", 0) + full_breakdown.get("failed", 0),
        }

        # Detailed report currently limited to per-scenario information; system stability section removed
        self.detailed_report = {
            "scenarios": self.scenario_reports,
        }

    def get_summary(self) -> Dict[str, Any]:
        """Return the concise resiliency_summary structure."""
        if not hasattr(self, "summary") or self.summary is None:
            raise RuntimeError("finalize_report() must be called first")
        return self.summary

    def get_detailed_report(self) -> Dict[str, Any]:
        """Return the full resiliency-report structure."""
        if not hasattr(self, "detailed_report") or self.detailed_report is None:
            raise RuntimeError("finalize_report() must be called first")
        return self.detailed_report

    def get_scenario_slo_details(self) -> List[Dict[str, Any]]:
        """Return per-scenario SLO details with name, severity, and pass/fail."""
        severity_map = {slo["name"]: slo["severity"] for slo in self._slos}
        result = []
        for report in self.scenario_reports:
            display_names = report.get("slo_display_names", {})
            slo_details = [
                {
                    "name": name if passed else display_names.get(name, name),
                    "severity": severity_map.get(name, "unknown"),
                    "passed": passed,
                }
                for name, passed in report["slo_results"].items()
            ]
            result.append({
                "scenario": report["name"],
                "slo_details": slo_details,
            })
        return result

    @staticmethod
    def compact_breakdown(report: Dict[str, Any]) -> Dict[str, int]:
        """Return a compact summary dict for a single scenario report."""
        try:
            passed = report["breakdown"]["passed"]
            failed = report["breakdown"]["failed"]
            score_val = report["score"]
        except Exception:
            passed = report.get("breakdown", {}).get("passed", 0)
            failed = report.get("breakdown", {}).get("failed", 0)
            score_val = report.get("score", 0)
        return {
            "resiliency_score": score_val,
            "passed_slos": passed,
            "total_slos": passed + failed,
        }

    def attach_compact_to_telemetry(self, chaos_telemetry: ChaosRunTelemetry) -> None:
        """Embed per-scenario compact resiliency reports into a ChaosRunTelemetry instance."""
        score_map = {
            rep["name"]: self.compact_breakdown(rep) for rep in self.scenario_reports
        }
        new_scenarios = []
        for item in getattr(chaos_telemetry, "scenarios", []):
            if isinstance(item, dict):
                name = item.get("scenario")
                if name in score_map:
                    item["resiliency_report"] = score_map[name]
                new_scenarios.append(item)
            else:
                name = getattr(item, "scenario", None)
                try:
                    item_dict = dataclasses.asdict(item)
                except Exception:
                    item_dict = {
                        k: getattr(item, k)
                        for k in dir(item)
                        if not k.startswith("__") and not callable(getattr(item, k))
                    }
                if name in score_map:
                    item_dict["resiliency_report"] = score_map[name]
                new_scenarios.append(item_dict)
        chaos_telemetry.scenarios = new_scenarios

    def add_scenario_reports(
        self,
        *,
        scenario_telemetries,
        prom_cli: KrknPrometheus,
        scenario_type: str,
        batch_start_dt: datetime.datetime,
        batch_end_dt: datetime.datetime,
        weight: int | float = 1,
    ) -> None:
        """Evaluate SLOs for every telemetry item belonging to a scenario window,
        store the result and enrich the telemetry list with a compact resiliency breakdown.

        Args:
            scenario_telemetries: Iterable with telemetry objects/dicts for the
                current scenario batch window.
            prom_cli: Pre-configured :class:`KrknPrometheus` instance.
            scenario_type: Fallback scenario identifier in case individual
                telemetry items do not provide one.
            batch_start_dt: Fallback start timestamp for the batch window.
            batch_end_dt: Fallback end timestamp for the batch window.
            weight: Weight to assign to every scenario when calculating the final
                weighted average.
            logger: Optional custom logger.
        """

        for tel in scenario_telemetries:
            try:
                # -------- Extract timestamps & scenario name --------------------
                if isinstance(tel, dict):
                    st_ts = tel.get("start_timestamp")
                    en_ts = tel.get("end_timestamp")
                    scen_name = tel.get("scenario", scenario_type)
                else:
                    st_ts = getattr(tel, "start_timestamp", None)
                    en_ts = getattr(tel, "end_timestamp", None)
                    scen_name = getattr(tel, "scenario", scenario_type)

                if st_ts and en_ts:
                    st_dt = datetime.datetime.fromtimestamp(int(st_ts))
                    en_dt = datetime.datetime.fromtimestamp(int(en_ts))
                else:
                    st_dt = batch_start_dt
                    en_dt = batch_end_dt

                # -------- Calculate resiliency score for the scenario -----------
                self.add_scenario_report(
                    scenario_name=str(scen_name),
                    prom_cli=prom_cli,
                    start_time=st_dt,
                    end_time=en_dt,
                    weight=weight,
                    health_check_results=None,
                )

                compact = self.compact_breakdown(self.scenario_reports[-1])
                if isinstance(tel, dict):
                    tel["resiliency_report"] = compact
                else:
                    setattr(tel, "resiliency_report", compact)
            except Exception as exc:
                logging.error("Resiliency per-scenario evaluation failed: %s", exc)

    def finalize_and_save(
        self,
        *,
        prom_cli: KrknPrometheus,
        total_start_time: datetime.datetime,
        total_end_time: datetime.datetime,
        run_mode: str = "standalone",
        detailed_path: str = "resiliency-report.json",
    ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        """Finalize resiliency scoring, persist reports and return them.

        Args:
            prom_cli: Pre-configured KrknPrometheus instance.
            total_start_time: Start time for the full test window.
            total_end_time: End time for the full test window.
            run_mode: "detailed" or "standalone" mode.

        Returns:
            (detailed_report)
        """

        try:
            self.finalize_report(
                prom_cli=prom_cli,
                total_start_time=total_start_time,
                total_end_time=total_end_time,
            )
            detailed = self.get_detailed_report()

            if run_mode == "detailed":
                # krknctl expects the detailed report on stdout in a special format
                try:
                    detailed_json = json.dumps(detailed)
                    print(f"KRKN_RESILIENCY_REPORT_JSON:{detailed_json}")
                    logging.info("Resiliency report logged to stdout for krknctl.")
                except Exception as exc:
                    logging.error("Failed to serialize and log detailed resiliency report: %s", exc)
            else:
                # Stand-alone mode – write to files for post-run consumption
                try:
                    with open(detailed_path, "w", encoding="utf-8") as fp:
                        json.dump(detailed, fp, indent=2)
                    logging.info("Resiliency report written: %s", detailed_path)
                except Exception as io_exc:
                    logging.error("Failed to write resiliency report files: %s", io_exc)

        except Exception as exc:
            logging.error("Failed to finalize resiliency scoring: %s", exc)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _normalise_alerts(raw_alerts: Any) -> List[Dict[str, Any]]:
        """Convert raw YAML alerts data into internal SLO list structure."""
        if not isinstance(raw_alerts, list):
            raise ValueError("SLO configuration must be a list under key 'slos' or top-level list")

        slos: List[Dict[str, Any]] = []
        used_names = set()
        for idx, alert in enumerate(raw_alerts):
            if not (isinstance(alert, dict) and "expr" in alert and "severity" in alert):
                logging.warning("Skipping invalid alert entry at index %d: %s", idx, alert)
                continue
            base_name = alert.get("description") or f"slo_{idx}"
            if isinstance(base_name, (dict, list)):
                # e.g. an unquoted {$value}, which YAML parses as a dict
                base_name = str(base_name)
            # Results are keyed by name, so two SLOs must never share one.
            name = base_name
            occurrence = 1
            while name in used_names:
                occurrence += 1
                name = f"{base_name} ({occurrence})"
            if occurrence > 1:
                logging.warning(
                    "SLO name '%s' is already in use, the entry at index %d is reported as '%s'",
                    base_name, idx, name,
                )
            used_names.add(name)
            slos.append(
                {
                    "name": name,
                    "expr": alert["expr"],
                    "severity": str(alert["severity"]).lower(),
                    "weight": alert.get("weight")
                }
            )
        return slos

