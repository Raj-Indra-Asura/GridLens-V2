"""Runnable answer checks for the hand-worked examples in roadmap/."""
from __future__ import annotations

import pytest

from roadmap.exercises import (
    solve_week2_two_hour_example,
    week1_hand_worked_example,
    week2_two_hour_lp_inputs,
    week3_metric_example,
)


def test_week1_hand_worked_schedule_matches_learning_notes():
    rows = week1_hand_worked_example()

    assert [row["soc_kwh"] for row in rows] == pytest.approx([87.95, 97.43, 50.0], abs=0.01)
    assert [row["grid_import_kwh"] for row in rows] == pytest.approx([100.0, 0.0, 35.0])
    assert [row["grid_export_kwh"] for row in rows] == pytest.approx([0.0, 20.0, 0.0])
    assert sum(row["heat_loss_kwh"] for row in rows) == pytest.approx(5.0)
    assert [row["cost"] for row in rows] == pytest.approx([18.0, -1.2, 6.3])


def test_week2_lp_matrices_and_solution_match_learning_notes():
    objective, equalities, rhs, bounds = week2_two_hour_lp_inputs()
    result = solve_week2_two_hour_example()

    assert objective.shape == (12,)
    assert equalities.shape == (4, 12)
    assert rhs.tolist() == [50.0, 0.0, 50.0, 0.0]
    assert len(bounds) == 12
    assert result.success
    assert result.fun == pytest.approx(13.6001, abs=0.001)
    assert result.x[0] == pytest.approx(50.0)
    assert result.x[1] == pytest.approx(0.0)
    assert result.x[6] == pytest.approx(0.0)
    assert result.x[7] == pytest.approx(45.0)


def test_week3_hand_calculated_metrics_match_learning_notes():
    metrics = week3_metric_example()

    assert metrics == pytest.approx(
        {
            "raw_violation_rate_pct": 50.0,
            "final_violation_rate_pct": 25.0,
            "repair_recovery_rate_pct": 50.0,
            "fallback_rate_pct": 0.0,
            "mean_verified_regret_pct": 13.3333333333,
        }
    )
