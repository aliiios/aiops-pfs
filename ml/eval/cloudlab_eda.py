from collections import Counter, defaultdict

import pandas as pd

from ml.src.feature_extraction import FEATURE_NAMES


def summarize_partition(examples):
    """Summarize eligible feature windows per target."""
    groups = defaultdict(list)

    for item in examples:
        groups[item.window.target_id].append(item)

    result = {}

    for target, items in sorted(groups.items()):
        profile = items[0].window.profile
        names = FEATURE_NAMES[profile]

        frame = pd.DataFrame(
            [{name: item.window.metrics[name] for name in names} for item in items]
        )

        statistics = {}

        for name in names:
            series = frame[name].dropna()

            statistics[name] = {
                "count": len(series),
                "null_count": int(frame[name].isna().sum()),
                "minimum": float(series.min()) if len(series) else None,
                "maximum": float(series.max()) if len(series) else None,
                "mean": float(series.mean()) if len(series) else None,
                "median": float(series.median()) if len(series) else None,
                "q25": float(series.quantile(0.25)) if len(series) else None,
                "q75": float(series.quantile(0.75)) if len(series) else None,
                "constant": series.nunique() == 1,
            }

        correlation = frame.corr()

        result[target] = {
            "profile": profile,
            "windows": len(items),
            "runs": len({item.run_id for item in items}),
            "labels": dict(Counter(item.label for item in items)),
            "first_window": min(item.window.window_end for item in items).isoformat(),
            "last_window": max(item.window.window_end for item in items).isoformat(),
            "statistics": statistics,
            "correlations": {
                name: {
                    other: (
                        None
                        if pd.isna(correlation.loc[name, other])
                        else float(correlation.loc[name, other])
                    )
                    for other in names
                }
                for name in names
            },
        }

    return result


def development_eda(train, validation):
    """Produce EDA without receiving the held-out test partition."""
    return {
        "train": summarize_partition(train),
        "validation": summarize_partition(validation),
    }
