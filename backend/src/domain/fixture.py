"""Sample observations for the documented workflow."""
import numpy as np


def observation(i, rng):
    row, column = divmod(i % 30, 6)
    blend = rng.normal(0, 1, size=3)
    return {"lightness": 53 + 5.1 * row + 0.82 * column + 0.85 * blend[0],
            "green_red": -18 + 5.3 * column + 0.7 * row + blend[1],
            "blue_yellow": 10 + 1.4 * column + 3.05 * row + blend[2]}


def sample_rows():
    rng = np.random.default_rng(766)
    rows = []
    for i in range(180):
        fields = observation(i, rng)
        values = {key: value.item() if isinstance(value, np.generic) else value for key, value in fields.items()}
        rows.append({"id": f"tile-som-{i + 1:03d}", **values})
    return rows
