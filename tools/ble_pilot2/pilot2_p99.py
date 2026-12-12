"""D-06 p99 definition and threshold-freeze *draft* (pure host).

This module defines the statistical contract for Pilot-2 p99 but deliberately
does not freeze a production threshold.  A short D-05 load-feasibility window
may compute an observational p99, but it cannot produce
PILOT_THRESHOLD_READY.  That state requires a complete formal Pilot sample set
and a separate approval record.
"""
from __future__ import annotations

import hashlib
import json
import math

from ble_420ms_pilot2_policy import nearest_rank, p99_limit_ms

P99_POLICY_VERSION = "p2-p99-draft-1"
P99_METHOD = "nearest_rank"
P99_PERCENTILE = 0.99
P99_METRIC = "command_rtt_ms"
P99_SAMPLE_UNIT = "one successful command response"
P99_PILOT_MIN_SAMPLES = 600
P99_FORMAL_WINDOW = "complete formal Pilot run; all successful command samples"
P99_SHORT_WINDOW = "10s load-feasibility window; observational only"
P99_FLOOR_MS = 100
P99_MARGIN = 1.5
P99_QUANTUM_MS = 10
P99_FREEZE_STATE = "DRAFT_NOT_FROZEN"
SHORT_WINDOW_ROLE = "LOAD_FEASIBILITY_ONLY"
FORMAL_PILOT_EVIDENCE = "FORMAL_PILOT"

P99_POLICY = {
    "version": P99_POLICY_VERSION,
    "method": P99_METHOD,
    "percentile": P99_PERCENTILE,
    "metric": P99_METRIC,
    "sample_unit": P99_SAMPLE_UNIT,
    "pilot_min_samples": P99_PILOT_MIN_SAMPLES,
    "formal_window": P99_FORMAL_WINDOW,
    "short_window": P99_SHORT_WINDOW,
    "formula": "max(100, ceil_to_10ms(1.5 * p99_ms))",
    "short_window_role": SHORT_WINDOW_ROLE,
    "freeze_state": P99_FREEZE_STATE,
    "threshold_source": "FORMAL_PILOT_APPROVAL",
    "approval_fields": ("approved_by", "approved_at", "threshold_ms",
                        "threshold_source"),
}


def policy_sha256():
    """Hash the draft policy so a freeze proposal can pin its version."""
    body = json.dumps(P99_POLICY, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def _finite_samples(samples):
    if not isinstance(samples, (list, tuple)):
        raise ValueError("samples must be a list or tuple")
    values = []
    for sample in samples:
        if type(sample) not in (int, float):
            raise ValueError("samples must contain only int/float")
        value = float(sample)
        if not math.isfinite(value) or value < 0:
            raise ValueError("samples must be finite and non-negative")
        values.append(value)
    if not values:
        raise ValueError("samples must not be empty")
    return values


def p99_from_samples(samples):
    """Compute nearest-rank p99; raises on empty/invalid samples."""
    values = sorted(_finite_samples(samples))
    return nearest_rank(values, P99_PERCENTILE)


def sample_quality(samples, min_samples=P99_PILOT_MIN_SAMPLES):
    values = _finite_samples(samples)
    return {
        "count": len(values),
        "min_samples": min_samples,
        "enough_for_pilot": len(values) >= min_samples,
        "role": SHORT_WINDOW_ROLE if len(values) < min_samples
                else "PILOT_SIZED_SAMPLE",
    }


def draft_limit_ms(p99_ms):
    """Return the draft limit and mark it explicitly unfrozen."""
    if type(p99_ms) not in (int, float):
        raise ValueError("p99_ms must be a number")
    if not math.isfinite(float(p99_ms)) or p99_ms < 0:
        raise ValueError("p99_ms must be finite and non-negative")
    return {
        "p99_ms": p99_ms,
        "limit_ms": p99_limit_ms(p99_ms),
        "margin": P99_MARGIN,
        "floor_ms": P99_FLOOR_MS,
        "quantum_ms": P99_QUANTUM_MS,
        "frozen": False,
        "state": P99_FREEZE_STATE,
    }


def freeze_readiness(samples, *, evidence_kind, formal_pilot_complete,
                     approved_by, approved_at, threshold_ms,
                     threshold_source):
    """Evaluate whether a freeze proposal may go to review.

    Never freezes a threshold.  The strongest result is
    READY_FOR_REVIEW; any missing/unsafe condition yields NOT_READY with
    field-level reasons (no sample values or credentials).
    """
    reasons = []
    try:
        quality = sample_quality(samples)
    except ValueError as exc:
        quality = {"count": 0, "enough_for_pilot": False}
        reasons.append(f"samples_invalid:{exc}")
    if not quality["enough_for_pilot"]:
        reasons.append("samples_below_pilot_minimum")
    if evidence_kind != FORMAL_PILOT_EVIDENCE:
        reasons.append("evidence_is_not_formal_pilot")
    if formal_pilot_complete is not True:
        reasons.append("formal_pilot_incomplete")
    if not isinstance(approved_by, str) or not approved_by.strip():
        reasons.append("approver_missing")
    if not isinstance(approved_at, str) or not approved_at.strip():
        reasons.append("approval_time_missing")
    if type(threshold_ms) not in (int, float):
        reasons.append("threshold_missing")
    elif not math.isfinite(float(threshold_ms)) or threshold_ms <= 0:
        reasons.append("threshold_invalid")
    if threshold_source != "FORMAL_PILOT_APPROVAL":
        reasons.append("threshold_source_invalid")
    return {
        "status": "READY_FOR_REVIEW" if not reasons else "NOT_READY",
        "frozen": False,
        "reasons": reasons,
        "sample_count": quality.get("count", 0),
        "policy": dict(P99_POLICY),
        "policy_sha256": policy_sha256(),
    }
