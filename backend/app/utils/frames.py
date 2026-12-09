"""Dtype helpers that work with both object-backed and pandas 3 string-backed text columns."""

import pandas as pd


def is_text(s: pd.Series) -> bool:
    return pd.api.types.is_object_dtype(s) or pd.api.types.is_string_dtype(s)
