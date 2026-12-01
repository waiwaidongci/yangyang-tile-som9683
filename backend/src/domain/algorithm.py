"""Lay measured mosaic chips out on a two-dimensional self-organizing map."""
import numpy as np
from scipy.spatial.distance import cdist
from sklearn.preprocessing import StandardScaler

from src.domain.numeric import matrix, number


COLOR = ("lightness", "green_red", "blue_yellow")


def train(points, coordinates):
    rng = np.random.default_rng(91)
    weights = points[rng.choice(len(points), len(coordinates), replace=False)].copy()
    separation = cdist(coordinates, coordinates, metric="sqeuclidean")
    radius_start = (coordinates.max() + 1) / 2.5
    for epoch in range(36):
        fraction = epoch / 35
        radius = radius_start * (0.50 / radius_start) ** fraction
        rate = 0.42 * (0.07 / 0.42) ** fraction
        for point in points[rng.permutation(len(points))]:
            winner = np.argmin(np.sum((weights - point) ** 2, axis=1))
            influence = np.exp(-separation[winner] / (2 * radius ** 2))
            weights += rate * influence[:, None] * (point - weights)
    return weights


def evaluate(rows, params):
    colors = matrix(rows, COLOR)
    order = sorted(range(len(rows)), key=lambda i: rows[i]["id"])
    validation, reference = order[::5], [i for position, i in enumerate(order) if position % 5]
    if len(np.unique(colors[reference], axis=0)) < params.grid_side ** 2:
        raise ValueError("Provide at least one distinct reference chip per requested map cell.")
    scaler = StandardScaler().fit(colors[reference])
    normalized = scaler.transform(colors)
    coordinates = np.array([(r, c) for r in range(params.grid_side) for c in range(params.grid_side)])
    weights = train(normalized[reference], coordinates)
    distances = cdist(normalized, weights)
    pairing = np.argsort(distances, axis=1)[:, :2]
    neighbor_gap = np.abs(coordinates[pairing[:, 0]] - coordinates[pairing[:, 1]]).sum(axis=1)
    errors = distances[np.arange(len(rows)), pairing[:, 0]]
    limit = 1.25 * np.quantile(errors[reference], 0.95)
    real_chips = scaler.inverse_transform(weights)
    nearest_reference = np.argmin(distances[reference], axis=0)
    representatives = [rows[reference[i]]["id"] for i in nearest_reference]
    return {
        "metrics": {
            "holdout_quantization": number(errors[validation].mean()),
            "holdout_topographic_error": number(np.mean(neighbor_gap[validation] > 1)),
            "occupied_cells": len(np.unique(pairing[:, 0])),
        },
        "diagnostics": {
            "grid_side": params.grid_side,
            "quantization_limit": number(limit),
            # The standardized map, kept so an approved chart can be replayed
            # exactly when later lots are screened against this review line.
            "model": {
                "mean": [number(value) for value in scaler.mean_],
                "scale": [number(value) for value in scaler.scale_],
                "weights": [[number(value) for value in cell] for cell in weights],
            },
            "cells": [
                {"map_row": int(r + 1), "map_col": int(c + 1), "reference_chip": key,
                 **dict(zip(COLOR, map(number, lab)))}
                for (r, c), key, lab in zip(coordinates, representatives, real_chips)
            ],
        },
        "records": [
            {"id": chip["id"], "grid_cell": f"R{r + 1}C{c + 1}", "map_row": int(r + 1), "map_col": int(c + 1),
             "reference_chip": representatives[cell], "color_map_error": number(error),
             "review": bool(error > limit)}
            for chip, cell, (r, c), error in zip(rows, pairing[:, 0], coordinates[pairing[:, 0]], errors)
        ],
    }
