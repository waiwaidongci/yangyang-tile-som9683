"""Worst-case screening must equal the exact maximum over the calibrated box."""
import itertools

import numpy as np
import pytest

from src.domain import screening
from src.domain.algorithm import evaluate
from src.domain.contract import Observation, Parameters
from src.domain.fixture import sample_rows


def chart(rows):
    result = evaluate(rows, Parameters())
    return screening.chart_model({"diagnostics": result["diagnostics"]})


def observations(count):
    return [Observation(**row).model_dump() for row in sample_rows()[:count]]


def brute(lot, model, bounds, steps):
    from src.domain.screening import _Problem

    problem = _Problem(lot, model, bounds)
    axes = [np.linspace(problem.lo[axis], problem.hi[axis], steps) for axis in range(3)]
    best = 0
    for offset in itertools.product(*axes):
        best = max(best, int(np.count_nonzero(problem.errors(np.array(offset)) > problem.limit)))
    return best


@pytest.mark.parametrize("width", [0.3, 1.0, 3.0])
def test_matches_dense_brute_force(width):
    lot = observations(50)
    model = chart(observations(180))
    bounds = {term: (-width, width) for term in screening.TERMS}
    result = screening.worst_case(lot, model, bounds)
    assert result["exact"] is True
    assert result["out_of_line_count"] >= brute(lot, model, bounds, 60)
    assert result["out_of_line_count"] == brute(lot, model, bounds, 60)


def test_zero_box_reproduces_signed_count():
    lot = observations(40)
    model = chart(observations(180))
    bounds = {term: (0, 0) for term in screening.TERMS}
    result = screening.worst_case(lot, model, bounds)
    from src.domain.screening import _Problem

    problem = _Problem(lot, model, bounds)
    direct = int(np.count_nonzero(problem.errors(np.zeros(3)) > problem.limit))
    assert result["out_of_line_count"] == direct
    assert result["exact"] is True


def test_counts_only_increase_as_the_box_widens():
    lot = observations(80)
    model = chart(observations(180))
    previous = -1
    for width in (0.0, 0.25, 0.5, 1.0, 2.0, 4.0):
        bounds = {term: (-width, width) for term in screening.TERMS}
        count = screening.worst_case(lot, model, bounds)["out_of_line_count"]
        assert count >= previous
        previous = count


def test_delta_is_reported_in_original_units():
    lot = observations(30)
    model = chart(observations(180))
    bounds = {"lightness": (-2, 0), "green_red": (0, 3), "blue_yellow": (-1, 1)}
    result = screening.worst_case(lot, model, bounds)
    assert -2 <= result["delta"]["lightness"] <= 0
    assert 0 <= result["delta"]["green_red"] <= 3
    assert -1 <= result["delta"]["blue_yellow"] <= 1


def test_out_of_line_ids_match_the_count():
    lot = observations(40)
    model = chart(observations(180))
    bounds = {term: (-1, 1) for term in screening.TERMS}
    result = screening.worst_case(lot, model, bounds)
    assert len(result["out_of_line_ids"]) == result["out_of_line_count"]
    assert set(result["out_of_line_ids"]) <= {row["id"] for row in lot}


def test_empty_lot_is_rejected():
    model = chart(observations(180))
    with pytest.raises(ValueError):
        screening.worst_case([], model, {term: (-1, 1) for term in screening.TERMS})


def test_malformed_chart_model_is_rejected():
    with pytest.raises(ValueError):
        screening.chart_model({"diagnostics": {"quantization_limit": 0.8}})
