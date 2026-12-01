"""Worst-case arrival screening of a lot against an approved color chart.

A delivery lot is measured by one instrument during one shift, so every chip in
the lot shares the instrument's systematic color deviation: a single offset
applied to lightness, green-red and blue-yellow alike.  The calibration record
bounds each of the three terms, giving a rectangular box of possible offsets.
The approved chart's review line is its ``quantization_limit``: a chip is out of
line when its color-map error exceeds that limit.

The count that decides acceptance is the largest number of chips that can be
out of line under one shared offset in the calibrated box::

    max over delta in box of #{chips : error(chip + delta) > quantization_limit}

The chart report carries the standardized color model (mean, scale and map
weights), so the error is reproduced with exactly the metric the reviewer
approved.  The search evaluates a deterministic grid, refines the most
promising basins, then runs a branch-and-bound pass whose bound can prove the
maximum whenever the box can be subdivided cheaply enough; ``exact`` reports
whether that proof completed.
"""
import heapq
import itertools
import time

import numpy as np


TERMS = ("lightness", "green_red", "blue_yellow")

_SEED = 20261201
_SMALL = 400
_MEDIUM = 1500
# Cap the chip-by-cell-by-offset intermediate array at about this many floats.
_WORKING_SET = 4_000_000


def points_of(rows):
    return np.asarray([[row[term] for term in TERMS] for row in rows], dtype=float)


def chart_model(report):
    """Extract the reproducible color model stored with an approved chart."""
    diagnostics = (report or {}).get("diagnostics") or {}
    model = diagnostics.get("model")
    if not model:
        raise ValueError("The chart does not carry a reproducible color model.")
    try:
        mean = np.asarray(model["mean"], dtype=float)
        scale = np.asarray(model["scale"], dtype=float)
        weights = np.asarray(model["weights"], dtype=float)
        limit = float(diagnostics["quantization_limit"])
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError("The chart color model is malformed.") from error
    if mean.shape != (3,) or scale.shape != (3,):
        raise ValueError("The chart color model is malformed.")
    if weights.ndim != 2 or weights.shape[0] < 1 or weights.shape[1] != 3:
        raise ValueError("The chart color model is malformed.")
    if np.any(scale <= 0):
        raise ValueError("The chart color model is malformed.")
    if not (np.all(np.isfinite(mean)) and np.all(np.isfinite(scale))
            and np.all(np.isfinite(weights)) and np.isfinite(limit)):
        raise ValueError("The chart color model is malformed.")
    return {"mean": mean, "scale": scale, "weights": weights, "limit": limit}


class _Problem:
    """A lot's standardized chips and the shared offset box to search."""

    def __init__(self, rows, model, bounds):
        raw = points_of(rows)
        self.ids = [row["id"] for row in rows]
        self.points = (raw - model["mean"]) / model["scale"]
        self.weights = model["weights"]
        self.limit = model["limit"]
        self.scale = model["scale"]
        low = np.asarray([bounds[term][0] for term in TERMS], dtype=float)
        high = np.asarray([bounds[term][1] for term in TERMS], dtype=float)
        self.lo = low / self.scale
        self.hi = high / self.scale
        self.d0 = np.sum((self.points[:, None, :] - self.weights[None, :, :]) ** 2, axis=2)
        self.evaluations = 0

    def errors(self, offset):
        offset = np.asarray(offset, dtype=float)
        cross = self.points @ offset
        weight_cross = self.weights @ offset
        squared = self.d0 + 2.0 * (cross[:, None] - weight_cross[None, :]) + offset @ offset
        return np.sqrt(np.maximum(squared.min(axis=1), 0.0))

    def score(self, offset):
        errors = self.errors(offset)
        self.evaluations += 1
        count = int(np.count_nonzero(errors > self.limit))
        excess = float(np.sum(np.maximum(errors - self.limit, 0.0)))
        return count, excess, errors

    def counts(self, offsets):
        """Out-of-line count for each offset, vectorized with a bounded working set."""
        offsets = np.asarray(offsets, dtype=float)
        result = np.empty(len(offsets), dtype=int)
        cells = self.weights.shape[0]
        span = max(1, _WORKING_SET // max(1, len(self.ids) * cells))
        for start in range(0, len(offsets), span):
            chunk = offsets[start:start + span]                      # span x 3
            cross = self.points @ chunk.T                            # chips x span
            weight_cross = self.weights @ chunk.T                    # cells x span
            squared = (self.d0[:, :, None]
                       + 2.0 * (cross[:, None, :] - weight_cross[None, :, :])
                       + np.sum(chunk ** 2, axis=1)[None, None, :])
            errors = np.sqrt(np.maximum(squared.min(axis=1), 0.0))   # chips x span
            result[start:start + len(chunk)] = np.count_nonzero(errors > self.limit, axis=0)
        self.evaluations += len(offsets)
        return result

    def upper_counts(self, low, high):
        """Per-chip upper bound over an offset sub-box.

        ``max_delta min_j f_j(delta) <= min_j max_delta f_j(delta)``: swapping the
        minimum and maximum is a safe over-estimate.  Each ``f_j(delta)`` is a
        norm, hence convex, so its maximum over the box sits on a corner.
        """
        corners = [np.where(np.asarray(corner, dtype=bool), high, low)
                   for corner in itertools.product((0, 1), repeat=3)]
        largest = None
        for delta in corners:
            distance = np.sqrt(np.maximum(self.d0 + 2.0 * (self.points @ delta)[:, None]
                                          - 2.0 * (self.weights @ delta)[None, :]
                                          + delta @ delta, 0.0))
            largest = distance if largest is None else np.maximum(largest, distance)
        return largest.min(axis=1)


def _grid(problem, size):
    axes = []
    for axis in range(3):
        if problem.hi[axis] > problem.lo[axis]:
            axes.append(np.linspace(problem.lo[axis], problem.hi[axis], size))
        else:
            axes.append(np.asarray([problem.lo[axis]]))
    return np.asarray(list(itertools.product(*axes)), dtype=float)


def _corners(problem):
    return np.asarray([np.where(np.asarray(corner, dtype=bool), problem.hi, problem.lo)
                       for corner in itertools.product((0, 1), repeat=3)], dtype=float)


def _pattern_search(problem, start, floor_step):
    offset = np.clip(np.asarray(start, dtype=float), problem.lo, problem.hi)
    count, excess, _ = problem.score(offset)
    steps = np.where(problem.hi > problem.lo, np.maximum((problem.hi - problem.lo) / 4.0, 1e-12), 0.0)
    for _ in range(300):
        improved = False
        for axis in range(3):
            if steps[axis] <= 0:
                continue
            for direction in (1.0, -1.0):
                candidate = offset.copy()
                candidate[axis] = np.clip(candidate[axis] + direction * steps[axis],
                                          problem.lo[axis], problem.hi[axis])
                if np.array_equal(candidate, offset):
                    continue
                trial_count, trial_excess, _ = problem.score(candidate)
                if (trial_count, trial_excess) > (count, excess):
                    offset, count, excess = candidate, trial_count, trial_excess
                    improved = True
        if not improved:
            steps *= 0.5
            if np.all(steps <= floor_step):
                break
    return offset, count


def _certify(problem, offset, count, max_nodes, deadline):
    """Subdivide the box; prove no other offset reaches a higher count."""
    heap = []
    counter = itertools.count()

    def bound(low, high):
        upper = problem.upper_counts(low, high)
        return int(np.count_nonzero(upper > problem.limit))

    top = bound(problem.lo, problem.hi)
    heapq.heappush(heap, (-top, next(counter), problem.lo.copy(), problem.hi.copy()))
    nodes = 0
    tolerance = 1e-9
    while heap:
        if nodes >= max_nodes or time.monotonic() > deadline:
            return offset, count, False
        negative, _, low, high = heapq.heappop(heap)
        # The heap pops the largest upper bound first, so when the best
        # remaining bound cannot beat the incumbent, the incumbent is optimal.
        if -negative <= count:
            return offset, count, True
        nodes += 1
        extents = high - low
        axis = int(np.argmax(extents))
        if extents[axis] <= tolerance:
            trial, trial_count, _ = problem.score((low + high) / 2.0)
            if trial_count > count:
                offset, count = trial, trial_count
            continue
        middle = (low[axis] + high[axis]) / 2.0
        mask = np.arange(3) == axis
        children = ((low, np.where(mask, middle, high)),
                    (np.where(mask, middle, low), high))
        for child_low, child_high in children:
            child_bound = bound(child_low, child_high)
            if child_bound > count:
                heapq.heappush(heap, (-child_bound, next(counter), child_low, child_high))
    return offset, count, True


def worst_case(rows, model, bounds):
    """Return the largest out-of-line count over the calibrated offset box."""
    if not rows:
        raise ValueError("A screening lot must contain at least one chip.")
    problem = _Problem(rows, model, bounds)
    size = len(problem.ids)

    sample = 25 if size <= _SMALL else (17 if size <= _MEDIUM else 11)
    offsets = [_grid(problem, sample), _corners(problem), np.asarray([(problem.lo + problem.hi) / 2.0])]
    zero = np.zeros(3)
    if np.all(zero >= problem.lo) and np.all(zero <= problem.hi):
        offsets.append(np.asarray([zero]))
    candidates = np.vstack(offsets)
    counts = problem.counts(candidates)
    order = np.argsort(-counts, kind="stable")[:12]

    offset, count = candidates[order[0]], int(counts[order[0]])
    floor_step = np.maximum((problem.hi - problem.lo) * 1e-6, 1e-12)
    for index in order[:8]:
        refined_offset, refined = _pattern_search(problem, candidates[index], floor_step)
        if refined > count:
            offset, count = refined_offset, refined

    if np.any(problem.hi > problem.lo):
        max_nodes = 20000 if size <= _SMALL else (2500 if size <= _MEDIUM else 300)
        offset, count, exact = _certify(problem, offset, count, max_nodes, time.monotonic() + 4.0)
    else:
        offset = problem.lo.copy()
        count, _, _ = problem.score(offset)
        exact = True

    errors = problem.errors(offset)
    delta = offset * problem.scale
    return {
        "out_of_line_count": count,
        "observation_count": len(rows),
        "out_of_line_ids": [identifier for identifier, error in zip(problem.ids, errors)
                            if error > problem.limit],
        "delta": {term: float(delta[index]) for index, term in enumerate(TERMS)},
        "limit": problem.limit,
        "exact": bool(exact),
        "evaluations": problem.evaluations,
    }
