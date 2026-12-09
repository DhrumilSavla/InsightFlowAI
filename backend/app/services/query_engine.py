"""Controlled analytical query execution for Chat With Your Data.

Security model:
* Only operations in OPERATIONS can run; plans are validated (columns must exist in the dataset
  schema, enums are allowlisted, limits are bounded) before any SQL is built.
* SQL is assembled by this module only — identifiers are validated *and* quoted, values are bound
  as parameters. No model-generated SQL or code is ever executed.
* DuckDB runs in-memory over a registered DataFrame with external access disabled and the
  configuration locked, a memory limit, and a timeout that interrupts long queries.
"""

import threading

import duckdb
import pandas as pd
from pydantic import BaseModel, Field, ValidationError, field_validator

from app.core.config import settings
from app.core.exceptions import AppError, ValidationFailed
from app.services import data_profiler as P
from app.services import statistical_engine as S
from app.utils.serialization import df_to_records, round_or_none

AGGS = {"sum", "mean", "median", "min", "max", "count", "distinct_count"}
GRANS = {"day", "week", "month", "quarter", "year"}
FILTER_OPS = {"eq", "neq", "in", "gt", "gte", "lt", "lte", "between", "contains"}
OPERATIONS = {"aggregate", "top_n", "time_series", "compare_groups", "distribution", "correlation",
              "describe", "count_rows", "missing_values", "anomalies", "unsupported"}


class QueryTimeout(AppError):
    status_code = 408
    code = "query_timeout"


class Filter(BaseModel):
    column: str
    op: str = "eq"
    value: object = None

    @field_validator("op")
    @classmethod
    def _op(cls, v):
        if v not in FILTER_OPS:
            raise ValueError(f"filter op must be one of {sorted(FILTER_OPS)}")
        return v


class Plan(BaseModel):
    operation: str
    params: dict = Field(default_factory=dict)
    filters: list[Filter] = Field(default_factory=list, max_length=10)

    @field_validator("operation")
    @classmethod
    def _operation(cls, v):
        if v not in OPERATIONS:
            raise ValueError(f"operation must be one of {sorted(OPERATIONS)}")
        return v


def q(name: str) -> str:
    """Quote an identifier for DuckDB (callers must have validated it against the schema)."""
    return '"' + str(name).replace('"', '""') + '"'


def validate_plan(raw: dict, profile: dict) -> Plan:
    try:
        plan = Plan.model_validate(raw)
    except ValidationError as exc:
        raise ValidationFailed(f"Invalid analysis plan: {exc.errors()[0]['msg']}", code="invalid_plan") from None
    cols = P.column_map(profile)
    p = plan.params

    def col(key, required=False, types: tuple | None = None):
        v = p.get(key)
        if v in (None, ""):
            if required:
                raise ValidationFailed(f"The analysis needs a '{key}' column.", code="invalid_plan")
            p[key] = None
            return
        if v not in cols:
            raise ValidationFailed(f"Unknown column '{v}'.", code="unknown_column")
        if types and cols[v]["detected_type"] not in types:
            raise ValidationFailed(f"Column '{v}' is {cols[v]['detected_type']}; expected {' or '.join(types)}.",
                                   code="invalid_plan")

    op = plan.operation
    if "agg" in p and p["agg"] not in AGGS:
        raise ValidationFailed(f"Unsupported aggregation '{p['agg']}'.", code="invalid_plan")
    if "order" in p and p["order"] not in ("asc", "desc"):
        p["order"] = "desc"
    try:
        p["limit"] = max(1, min(int(p.get("limit") or 10), 50))
    except (TypeError, ValueError):
        p["limit"] = 10
    numeric = ("numeric",)
    if op in ("aggregate", "top_n"):
        measure_types = (None if p.get("agg") in ("count", "distinct_count")
                         else ("numeric", "boolean") if p.get("agg") == "mean" else numeric)
        col("measure", types=measure_types)
        col("group_by", required=(op == "top_n"))
        col("subgroup_by")
        if p.get("sub_limit") is not None:
            try:
                p["sub_limit"] = max(1, min(int(p["sub_limit"]), 10))
            except (TypeError, ValueError):
                p["sub_limit"] = None
        if p.get("subgroup_by"):
            if not p.get("group_by"):
                p["group_by"], p["subgroup_by"] = p["subgroup_by"], None
            elif p["subgroup_by"] == p["group_by"]:
                p["subgroup_by"] = None
            elif (cols[p["subgroup_by"]].get("unique_count") or 0) < (cols[p["group_by"]].get("unique_count") or 0):
                # The coarser column is the parent: Region > City, Category > Sub-Category.
                p["group_by"], p["subgroup_by"] = p["subgroup_by"], p["group_by"]
        p.setdefault("agg", "sum" if p.get("measure") else "count")
    elif op == "time_series":
        col("date_column", required=True, types=("datetime",))
        col("measure", types=numeric)
        p.setdefault("agg", "sum" if p.get("measure") else "count")
        if p.get("granularity") not in GRANS:
            p["granularity"] = "month"
    elif op == "compare_groups":
        col("group_by", required=True)
        col("measure", types=numeric)
        vals = p.get("values") or []
        if not isinstance(vals, list) or not (1 <= len(vals) <= 10):
            raise ValidationFailed("Comparison needs between 1 and 10 group values.", code="invalid_plan")
        p["values"] = [str(v) for v in vals]
        p.setdefault("agg", "sum" if p.get("measure") else "count")
    elif op == "distribution":
        col("column", required=True)
    elif op == "correlation":
        col("column_a", required=True, types=numeric)
        col("column_b", required=True, types=numeric)
    elif op == "describe":
        col("column")
    for f in plan.filters:
        if f.column not in cols:
            raise ValidationFailed(f"Unknown filter column '{f.column}'.", code="unknown_column")
    return plan


# ----------------------------------------------------------------------------- execution

class _Runner:
    def __init__(self, df: pd.DataFrame, profile: dict) -> None:
        self.df = df
        self.profile = profile
        self.types = {c["name"]: c["detected_type"] for c in profile["columns"]}
        self.con = duckdb.connect(":memory:")
        self.con.execute(f"SET memory_limit='{settings.DUCKDB_MEMORY_LIMIT}'")
        self.con.execute("SET threads=2")
        self.con.register("data", df)
        self.con.execute("SET enable_external_access=false")
        self.con.execute("SET lock_configuration=true")

    def close(self):
        self.con.close()

    def run(self, sql: str, params: list) -> pd.DataFrame:
        timer = threading.Timer(settings.QUERY_TIMEOUT_SECONDS, self.con.interrupt)
        timer.start()
        try:
            return self.con.execute(sql, params).df()
        except duckdb.InterruptException:
            raise QueryTimeout("The query took too long and was stopped.") from None
        except duckdb.Error as exc:
            raise ValidationFailed(f"The analysis could not be run: {str(exc).splitlines()[0][:200]}",
                                   code="query_error") from None
        finally:
            timer.cancel()

    # -- SQL helpers
    def where(self, filters: list[Filter], extra: list[tuple[str, list]] | None = None) -> tuple[str, list]:
        clauses, params = [], []
        for f in filters:
            c, t = q(f.column), self.types.get(f.column)
            if t == "numeric":
                lhs, cast = f"TRY_CAST({c} AS DOUBLE)", "CAST(? AS DOUBLE)"
            elif t == "datetime":
                lhs, cast = f"CAST({c} AS TIMESTAMP)", "CAST(? AS TIMESTAMP)"
            else:
                lhs, cast = f"lower(CAST({c} AS VARCHAR))", "lower(CAST(? AS VARCHAR))"
            if f.op == "in":
                vals = f.value if isinstance(f.value, list) else [f.value]
                vals = vals[:50]
                clauses.append(f"{lhs} IN ({', '.join([cast] * len(vals))})")
                params.extend(str(v) for v in vals)
            elif f.op == "between":
                if not isinstance(f.value, list) or len(f.value) != 2:
                    raise ValidationFailed("'between' needs [min, max].")
                clauses.append(f"{lhs} BETWEEN {cast} AND {cast}")
                params.extend(str(v) for v in f.value)
            elif f.op == "contains":
                clauses.append(f"CAST({c} AS VARCHAR) ILIKE ?")
                params.append("%" + str(f.value).replace("%", r"\%").replace("_", r"\_") + "%")
            else:
                sym = {"eq": "=", "neq": "<>", "gt": ">", "gte": ">=", "lt": "<", "lte": "<="}[f.op]
                clauses.append(f"{lhs} {sym} {cast}")
                params.append(str(f.value))
        for clause, ps in extra or []:
            clauses.append(clause)
            params.extend(ps)
        return (" WHERE " + " AND ".join(clauses)) if clauses else "", params

    @staticmethod
    def agg_expr(agg: str, measure: str | None) -> str:
        if measure is None:
            return "COUNT(*)"
        m = f"TRY_CAST({q(measure)} AS DOUBLE)"
        return {"sum": f"SUM({m})", "mean": f"AVG({m})", "median": f"MEDIAN({m})", "min": f"MIN({m})",
                "max": f"MAX({m})", "count": f"COUNT({q(measure)})",
                "distinct_count": f"COUNT(DISTINCT {q(measure)})"}[agg]


def _nested(r: "_Runner", op: str, p: dict, expr: str, where: str, params: list) -> dict:
    """Two-level grouping: parents (e.g. Region) ranked by their own value, then the leading
    children (e.g. City) inside each parent. Each level is aggregated from the raw rows, so means
    and medians stay correct (no averaging of averages)."""
    g1, g2 = q(p["group_by"]), q(p["subgroup_by"])
    order = "ASC" if p.get("order") == "asc" else "DESC"
    k1, k2 = f"COALESCE(CAST({g1} AS VARCHAR), '(missing)')", f"COALESCE(CAST({g2} AS VARCHAR), '(missing)')"
    counts = r.run(f"SELECT COUNT(DISTINCT {k1}) AS n1, COUNT(DISTINCT ({k1}, {k2})) AS n2 FROM data{where}", params)
    n_parents, n_pairs = int(counts["n1"].iloc[0]), int(counts["n2"].iloc[0])
    limit = int(p["limit"])
    if op == "top_n":
        parents = limit
        per_parent = p.get("sub_limit") or (5 if limit == 1 else 3 if limit <= 5 else 1)
    else:
        parents = min(n_parents, max(limit, 15))
        per_parent = n_pairs if n_pairs <= 50 else max(1, min(5, 50 // max(parents, 1)))
    sql = (f"WITH parent AS (SELECT {k1} AS p, {expr} AS pv FROM data{where} GROUP BY 1 "
           f"ORDER BY pv {order} NULLS LAST LIMIT {int(parents)}), "
           f"child AS (SELECT {k1} AS p, {k2} AS c, {expr} AS v FROM data{where} GROUP BY 1, 2), "
           f"ranked AS (SELECT p, c, v, ROW_NUMBER() OVER (PARTITION BY p ORDER BY v {order} NULLS LAST) AS rn FROM child) "
           f"SELECT parent.p, parent.pv, ranked.c, ranked.v FROM parent JOIN ranked ON parent.p = ranked.p "
           f"WHERE rn <= {int(per_parent)} ORDER BY parent.pv {order} NULLS LAST, parent.p, ranked.v {order} NULLS LAST")
    res = r.run(sql, params + params)
    additive = p["agg"] in ("sum", "count")
    total = r.run(f"SELECT {expr} AS total FROM data{where}", params)["total"].iloc[0] if additive else None
    pname, cname = p["group_by"], p["subgroup_by"]
    ptotal, pshare = f"{pname} total", f"% of {pname}"
    rows = []
    for rec in df_to_records(res):
        pv, v = rec["pv"], rec["v"]
        row = {pname: rec["p"], ptotal: pv, cname: rec["c"], "value": v}
        if additive:
            row[pshare] = round(v / float(pv) * 100, 2) if pv and v is not None else None
            row["parent_share_pct"] = round(pv / float(total) * 100, 2) if total and pv is not None else None
        rows.append(row)
    top_pair = None
    if op == "top_n":
        tp = r.run(f"SELECT {k1} AS p, {k2} AS c, {expr} AS v FROM data{where} GROUP BY 1, 2 "
                   f"ORDER BY v {order} NULLS LAST LIMIT 1", params)
        if len(tp):
            rec = df_to_records(tp)[0]
            top_pair = {pname: rec["p"], cname: rec["c"], "value": rec["v"]}
    columns = [pname, ptotal, cname, "value"] + ([pshare] if additive else [])
    return {"columns": columns, "rows": rows, "nested": True, "total": round_or_none(total),
            "groups_total": n_parents, "subgroups_total": n_pairs, "per_parent": int(per_parent), "top_pair": top_pair}


def execute(plan: Plan, df: pd.DataFrame, profile: dict, analytics: dict | None = None) -> dict:
    op, p = plan.operation, plan.params
    if op == "unsupported":
        return {"columns": [], "rows": []}
    if op == "missing_values":
        rows = [{"column": c["name"], "missing_count": c["missing_count"], "missing_pct": c["missing_pct"]}
                for c in sorted(profile["columns"], key=lambda c: -c["missing_pct"]) if c["missing_count"]]
        return {"columns": ["column", "missing_count", "missing_pct"], "rows": rows}
    if op == "anomalies":
        items = (analytics or {}).get("anomalies", {}).get("items", [])
        rows = [{"severity": a["severity"], "column": a["column"], "method": a["method"],
                 "observed_value": a["observed_value"], "explanation": a["explanation"]} for a in items[:15]]
        return {"columns": ["severity", "column", "method", "observed_value", "explanation"], "rows": rows}

    r = _Runner(df, profile)
    try:
        where, params = r.where(plan.filters)
        if op in ("aggregate", "top_n"):
            expr = r.agg_expr(p["agg"], p.get("measure"))
            if p.get("group_by") and p.get("subgroup_by"):
                return _nested(r, op, p, expr, where, params)
            if p.get("group_by"):
                g = q(p["group_by"])
                order = "ASC" if p.get("order") == "asc" else "DESC"
                sql = (f"SELECT COALESCE(CAST({g} AS VARCHAR), '(missing)') AS grp, {expr} AS value FROM data{where} "
                       f"GROUP BY 1 ORDER BY value {order} NULLS LAST LIMIT {int(p['limit'])}")
                res = r.run(sql, params)
                total = r.run(f"SELECT {expr} AS total FROM data{where}", params)["total"].iloc[0] \
                    if p["agg"] in ("sum", "count") else None
                rows = df_to_records(res.rename(columns={"grp": p["group_by"]}))
                for row in rows:
                    v = row["value"]
                    row["share_pct"] = round(v / float(total) * 100, 2) if total and v is not None else None
                ngroups = r.run(f"SELECT COUNT(DISTINCT {g}) AS n FROM data{where}", params)["n"].iloc[0]
                return {"columns": [p["group_by"], "value", "share_pct"], "rows": rows,
                        "total": round_or_none(total), "groups_total": int(ngroups)}
            res = r.run(f"SELECT {expr} AS value, COUNT(*) AS n FROM data{where}", params)
            return {"columns": ["value"], "rows": df_to_records(res)}
        if op == "time_series":
            gran = p["granularity"]
            d = q(p["date_column"])
            expr = r.agg_expr(p["agg"], p.get("measure"))
            sql = (f"SELECT date_trunc('{gran}', CAST({d} AS TIMESTAMP)) AS period, {expr} AS value FROM data"
                   f"{where or ' WHERE 1=1'} AND {d} IS NOT NULL GROUP BY 1 ORDER BY 1")
            res = r.run(sql, params)
            rows = df_to_records(res)
            from app.services.analytics_common import pct_change, period_label

            prev = None
            for row in rows:
                ts = pd.Timestamp(row["period"])
                row["period"] = period_label(ts, gran)
                row["change_pct"] = round_or_none(pct_change(row["value"], prev), 2) if prev is not None else None
                prev = row["value"]
            return {"columns": ["period", "value", "change_pct"], "rows": rows}
        if op == "compare_groups":
            g = q(p["group_by"])
            expr = r.agg_expr(p["agg"], p.get("measure"))
            placeholders = ", ".join(["lower(?)"] * len(p["values"]))
            where2, params2 = r.where(plan.filters, [(f"lower(CAST({g} AS VARCHAR)) IN ({placeholders})", p["values"])])
            res = r.run(f"SELECT MIN(CAST({g} AS VARCHAR)) AS grp, {expr} AS value, COUNT(*) AS records FROM data{where2} "
                        f"GROUP BY lower(CAST({g} AS VARCHAR)) ORDER BY value DESC NULLS LAST", params2)
            return {"columns": [p["group_by"], "value", "records"],
                    "rows": df_to_records(res.rename(columns={"grp": p["group_by"]}))}
        if op == "correlation":
            a, b = q(p["column_a"]), q(p["column_b"])
            res = r.run(f"SELECT corr(TRY_CAST({a} AS DOUBLE), TRY_CAST({b} AS DOUBLE)) AS r, "
                        f"COUNT(*) FILTER (WHERE {a} IS NOT NULL AND {b} IS NOT NULL) AS n FROM data{where}", params)
            return {"columns": ["r", "n"], "rows": df_to_records(res)}
        if op == "count_rows":
            res = r.run(f"SELECT COUNT(*) AS value FROM data{where}", params)
            return {"columns": ["value"], "rows": df_to_records(res), "total": int(len(df))}
        if op == "distribution":
            c = p["column"]
            if r.types.get(c) == "numeric":
                sub = df if not plan.filters else r.run(f"SELECT {q(c)} FROM data{where}", params)
                dist = S.distribution_analysis(sub, c)
                return {"columns": ["bin", "count"], "rows": [{"bin": b["bin"], "count": b["count"]} for b in dist["bins"]],
                        "shape": dist["shape"], "skewness": dist.get("skewness")}
            res = r.run(f"SELECT CAST({q(c)} AS VARCHAR) AS value, COUNT(*) AS count FROM data{where} "
                        f"GROUP BY 1 ORDER BY 2 DESC LIMIT 20", params)
            return {"columns": ["value", "count"], "rows": df_to_records(res)}
        if op == "describe":
            c = p.get("column")
            if c is None:
                return {"columns": ["metric", "value"], "rows": [
                    {"metric": "rows", "value": profile["row_count"]},
                    {"metric": "columns", "value": profile["column_count"]},
                    {"metric": "missing_pct", "value": profile["missing_pct"]},
                    {"metric": "duplicate_rows", "value": profile["duplicate_rows"]},
                    {"metric": "quality_score", "value": profile["quality_score"]},
                ]}
            if r.types.get(c) == "numeric":
                m = f"TRY_CAST({q(c)} AS DOUBLE)"
                res = r.run(f"SELECT COUNT({m}) AS count, AVG({m}) AS mean, MEDIAN({m}) AS median, MIN({m}) AS min, "
                            f"MAX({m}) AS max, STDDEV_SAMP({m}) AS std, SUM({m}) AS sum FROM data{where}", params)
            else:
                res = r.run(f"SELECT COUNT({q(c)}) AS count, COUNT(DISTINCT {q(c)}) AS distinct_values, "
                            f"MODE(CAST({q(c)} AS VARCHAR)) AS most_common FROM data{where}", params)
            rec = df_to_records(res)[0]
            return {"columns": ["metric", "value"], "rows": [{"metric": k, "value": round_or_none(v)} for k, v in rec.items()]}
    finally:
        r.close()
    return {"columns": [], "rows": []}
