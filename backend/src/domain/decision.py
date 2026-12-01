"""Handoff criterion for 马赛克拼花色样索引."""


RULE = {"metric": 'holdout_quantization', "operator": '<=', "threshold": 0.88,
        "success_action": 'publish_mosaic_color_grid', "fallback_action": 'rescan_mosaic_color_edge'}


def handoff(result):
    value = result["metrics"][RULE["metric"]]
    eligible = value <= RULE["threshold"]
    return {
        **RULE, "observed": value, "eligible": eligible,
        "action": RULE["success_action"] if eligible else RULE["fallback_action"],
        "review_ids": [row["id"] for row in result["records"] if row["review"]],
    }
