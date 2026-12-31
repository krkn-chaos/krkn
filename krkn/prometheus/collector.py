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

from __future__ import annotations

import datetime
import logging
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, Any, List, Optional, Tuple

from krkn_lib.prometheus.krkn_prometheus import KrknPrometheus


# -----------------------------------------------------------------------------
# SLO evaluation helpers (used by krkn.resiliency)
# -----------------------------------------------------------------------------


_PLACEHOLDER_RE = re.compile(r"\{\{\s*(?:\$labels\.([\w\-]+)|(\$value))\s*\}\}")


def _extract_sample_for_formatting(
    prometheus_result: Any,
) -> Optional[Tuple[Dict[str, Any], Optional[str]]]:
    """Select the violating series and sample value (falling back to first sample)."""
    if not isinstance(prometheus_result, list):
        return None

    for series in prometheus_result:
        if not isinstance(series, dict):
            continue
        if "values" in series and isinstance(series["values"], list):
            for sample in series["values"]:
                if isinstance(sample, (list, tuple)) and len(sample) >= 2:
                    try:
                        if float(sample[1]) > 0:
                            return series, str(sample[1])
                    except (TypeError, ValueError):
                        continue
        elif "value" in series and isinstance(series["value"], (list, tuple)) and len(series["value"]) >= 2:
            val = series["value"][1]
            try:
                if float(val) != 0:
                    return series, str(val)
            except (TypeError, ValueError):
                return series, None if val is None else str(val)

    metric_fallback: Optional[Dict[str, Any]] = None
    for series in prometheus_result:
        if not isinstance(series, dict):
            continue
        if "values" in series and isinstance(series["values"], list):
            for sample in series["values"]:
                if isinstance(sample, (list, tuple)) and len(sample) >= 2 and sample[1] is not None:
                    return series, str(sample[1])
        elif "value" in series and isinstance(series["value"], (list, tuple)) and len(series["value"]) >= 2:
            if series["value"][1] is not None:
                return series, str(series["value"][1])
        if metric_fallback is None and isinstance(series.get("metric"), dict):
            metric_fallback = series

    if metric_fallback is not None:
        return metric_fallback, None

    return None


def format_prometheus_description(description: str, prometheus_result: Any) -> str:
    """Render ``{{$labels.*}}`` and ``{{$value}}`` placeholders from a PromQL result.

    Supports both range-query (``values``) and instant-query (``value``) payloads,
    preferring the first violating series/sample when available and leaving
    unresolved placeholders intact.
    """
    if not isinstance(description, str) or "{{" not in description or not prometheus_result:
        return description

    extracted = _extract_sample_for_formatting(prometheus_result)
    if extracted is None:
        return description

    series, sample_value = extracted
    metric = series.get("metric")

    def _replace_match(match: re.Match[str]) -> str:
        label_key, value_token = match.group(1), match.group(2)
        if label_key is not None:
            if isinstance(metric, dict) and label_key in metric and metric[label_key] is not None:
                return str(metric[label_key])
            return match.group(0)
        if value_token is not None and sample_value is not None:
            return sample_value
        return match.group(0)

    return _PLACEHOLDER_RE.sub(_replace_match, description)


def slo_passed(prometheus_result: List[Any]) -> Optional[bool]:
    if not prometheus_result:
        return None
    has_samples = False
    for series in prometheus_result:
        if "values" in series:
            has_samples = True
            for _ts, val in series["values"]:
                try:
                    if float(val) > 0:
                        return False
                except (TypeError, ValueError):
                    continue
        elif "value" in series:
            has_samples = True
            try:
                return float(series["value"][1]) == 0
            except (TypeError, ValueError):
                return False

    # If we reached here and never saw any samples, skip
    return None if not has_samples else True


def evaluate_slos(
    prom_cli: KrknPrometheus,
    slo_list: List[Dict[str, Any]],
    start_time: datetime.datetime,
    end_time: datetime.datetime,
    max_workers: int = 10,
    rendered_names: Optional[Dict[str, str]] = None,
) -> Dict[str, bool]:
    """Evaluate a list of SLO expressions against Prometheus in parallel.

    Args:
        prom_cli: Configured Prometheus client.
        slo_list: List of dicts with keys ``name``, ``expr``.
        start_time: Start timestamp.
        end_time: End timestamp.
        max_workers: Maximum number of concurrent PromQL queries. Clamped to
            a minimum of 1.
        rendered_names: Optional dict populated with ``canonical_name -> formatted_name``
            for failing SLOs whose description placeholders were substituted.
    Returns:
        Mapping name -> bool indicating pass status.
        True means good we passed the SLO test otherwise failed the SLO
    """
    results: Dict[str, bool] = {}

    if not slo_list:
        return results

    logging.info("Evaluating %d SLOs over window %s – %s", len(slo_list), start_time, end_time)

    if (start_time.tzinfo is None) != (end_time.tzinfo is None):
        raise ValueError("start_time and end_time must both be timezone-aware or both be naive")
    max_chunk = datetime.timedelta(seconds=100_000)
    chunks: List[Tuple[datetime.datetime, datetime.datetime]] = []
    cursor = start_time
    while cursor < end_time:
        chunk_end = min(cursor + max_chunk, end_time)
        chunks.append((cursor, chunk_end))
        cursor = chunk_end
    if not chunks:
        chunks = [(start_time, end_time)]

    def _eval_single(slo: Dict[str, Any]) -> Tuple[str, bool, Optional[str]]:
        try:
            expr = slo["expr"]
            name = slo["name"]
        except KeyError as exc:
            raise ValueError(
                f"Malformed SLO definition (missing key {exc}): {slo!r}"
            ) from exc
        try:
            any_data = False
            for chunk_start, chunk_end in chunks:
                response = prom_cli.process_prom_query_in_range(
                    expr,
                    start_time=chunk_start,
                    end_time=chunk_end,
                )
                passed = slo_passed(response)
                if passed is not None:
                    any_data = True
                if passed is False:
                    rendered = format_prometheus_description(name, response)
                    return name, False, (rendered if rendered != name else None)
            if not any_data:
                logging.debug("SLO '%s' query returned no data; assuming pass.", name)
            return name, True, None
        except Exception as exc:
            logging.error("PromQL query failed for SLO '%s': %s", name, exc)
            return name, False, None

    worker_count = min(len(slo_list), max(1, max_workers))
    with ThreadPoolExecutor(max_workers=worker_count) as pool:
        futures = {pool.submit(_eval_single, slo): slo for slo in slo_list}
        for future in as_completed(futures):
            try:
                name, passed, rendered = future.result()
                results[name] = passed
                if rendered_names is not None:
                    if rendered is not None:
                        rendered_names[name] = rendered
                    else:
                        rendered_names.pop(name, None)
            except Exception as exc:
                slo = futures[future]
                slo_name = slo.get("name", "<unknown>")
                logging.error("Unexpected error evaluating SLO '%s': %s",
                              slo_name, exc)
                results[slo_name] = False
                if rendered_names is not None:
                    rendered_names.pop(slo_name, None)

    return results
