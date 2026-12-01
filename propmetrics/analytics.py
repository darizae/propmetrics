"""Snapshot-bound analytical core. No HTTP, UI or agent-specific computations."""

from contextlib import contextmanager
from threading import Timer
from .deadline import remaining, check_deadline, cancellation

from decimal import Decimal, localcontext, ROUND_HALF_EVEN

import duckdb

from .contracts import (
    AggregateSpec,
    HistogramSpec,
    CompareSpec,
    ContractError,
    CONTRACT_VERSION,
    METRIC_VERSION,
    analysis_id,
)
from .identity import parse_decimal
from .storage import load_json

METRICS = ("min", "p25", "median", "p75", "max")
COVERAGE_LIMIT = dict(
    code="coverage_release_wide",
    message="Accepted and rejected totals refer to the entire release, not the selected cohort.",
    evidence_ref=None,
)
OFFICIAL_LIMIT = dict(
    code="official_quarantine",
    message="Ambiguous municipality-code groups and invalid geometries were excluded. The retained releases do not establish historical cohort equivalence.",
    evidence_ref="nrw-local-1",
)
EMPTY_LIMIT = dict(
    code="empty_side",
    message="At least one comparison cohort is empty.",
    evidence_ref=None,
)
MAX_GROUPS = 2000
MAX_SAFE_COUNT = 2**53 - 1


def rounded(value):
    if value is None:
        return None
    with localcontext() as ctx:
        ctx.prec = 60
        result = value.quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN)
        return format(abs(result) if not result else result, ".2f")


def checked_count(n):
    if not 0 <= n <= MAX_SAFE_COUNT:
        raise ContractError("limit_exceeded", "observation_count", "unsafe_integer")
    return n


def public_metrics(n, values):
    return {
        "observation_count": checked_count(n),
        **{f"{k}_eur_per_m2": rounded(v) for k, v in zip(METRICS, values)},
    }


@contextmanager
def connection():
    check_deadline()
    conn = duckdb.connect(
        config={
            "threads": 2,
            "memory_limit": "256MB",
            "enable_external_access": True,
            "autoinstall_known_extensions": False,
            "autoload_known_extensions": False,
            "max_temp_directory_size": "512MB",
        }
    )

    timer = None
    signal = cancellation.get()
    interrupt = conn.interrupt
    try:
        if signal is not None:
            signal.register(interrupt)
        left = remaining()
        if left is not None:
            check_deadline()
            timer = Timer(left, conn.interrupt)
            timer.daemon = True
            timer.start()
        check_deadline()
        yield conn
        check_deadline()
    except duckdb.Error:
        check_deadline()
        raise
    finally:
        if signal is not None:
            signal.unregister(interrupt)
        if timer is not None:
            timer.cancel()
            timer.join()
        conn.close()


class Analysis:
    """One immutable snapshot per operation; no shared mutable DuckDB cursor."""

    def __init__(self, store, snapshot_id):
        self.store = store
        try:
            self.snapshot = store.snapshot(snapshot_id)
        except ValueError as exc:
            if str(exc) == "snapshot_not_retained":
                raise ContractError(
                    "snapshot_not_found", "snapshot_id", "unknown_snapshot"
                ) from None
            raise
        self.sid = snapshot_id
        self.dates = {
            x["reference_date"]: x["release_id"]
            for x in self.snapshot["identity"]["date_releases"]
        }
        self.dictionaries = {}
        self.cohorts = []
        self.selections = {}

    def dictionary(self, rid):
        if rid not in self.dictionaries:
            self.dictionaries[rid] = load_json(
                self.store.release_path(rid) / "dictionary.json"
            )
        return self.dictionaries[rid]

    def resolve(self, selection, side="selection"):
        signatures = {}
        for day in selection.reference_dates:
            if day not in self.dates:
                raise ContractError(
                    "unsupported_date", "reference_dates", "unknown_date"
                )
            rid = self.dates[day]
            dictionary = self.dictionary(rid)
            municipalities = dictionary["municipalities"]
            uses = dictionary["land_uses"]
            if (
                selection.municipality_ids is not None
                and not set(selection.municipality_ids) <= municipalities.keys()
            ):
                raise ContractError(
                    "invalid_selection", "municipality_ids", "unknown_id"
                )
            mapping = None
            if selection.land_use_codes is not None:
                codes = selection.land_use_codes
                for code in codes:
                    if code not in uses:
                        raise ContractError(
                            "invalid_selection", "land_use_codes", "unknown_id"
                        )
                    entry = uses[code]
                    signature = (entry["taxonomy_version"], entry["label"])
                    if code in signatures and signatures[code] != signature:
                        raise ContractError(
                            "invalid_selection",
                            "land_use_codes",
                            "inconsistent_taxonomy",
                        )
                    signatures[code] = signature
            else:
                matches = [
                    cohort
                    for entry in uses.values()
                    for cohort in entry["canonical_cohorts"]
                    if cohort["canonical_cohort_id"] == selection.canonical_cohort_id
                ]
                if not matches or any(m != matches[0] for m in matches):
                    raise ContractError(
                        "invalid_selection",
                        "canonical_cohort_id",
                        "unknown_or_ambiguous_mapping",
                    )
                cohort = matches[0]
                codes = sorted(cohort["member_codes"])
                mapping = cohort["mapping_version"]
                if (
                    not codes
                    or len(codes) != len(set(codes))
                    or not set(codes) <= uses.keys()
                    or not mapping
                ):
                    raise ContractError(
                        "invalid_selection", "canonical_cohort_id", "invalid_mapping"
                    )
            resolved = dict(
                side=side,
                reference_date=day,
                release_id=rid,
                land_use_codes=codes,
                mapping_version=mapping,
            )
            self.cohorts.append(resolved)
            self.selections[(side, day)] = selection

    def population(self, cohort):
        day, rid = cohort["reference_date"], cohort["release_id"]
        selection = self.selections[(cohort["side"], day)]
        codes = cohort["land_use_codes"]
        sql = (
            "SELECT * FROM read_parquet(?) WHERE reference_date = ? AND land_use_code IN ("
            + ",".join("?" for _ in codes)
            + ")"
        )
        args = [str(self.store.release_path(rid) / "zones.parquet"), day, *codes]
        if selection.municipality_ids is not None:
            sql += (
                " AND municipality_id IN ("
                + ",".join("?" for _ in selection.municipality_ids)
                + ")"
            )
            args += selection.municipality_ids
        return sql, args

    def coverage(self, releases):
        result = []
        for rid in sorted({r["release_id"] for r in releases}):
            root = self.store.release_path(rid)
            manifest = load_json(root / "manifest.json")
            quality = load_json(root / "quality.json")
            result.append(
                dict(
                    release_id=rid,
                    scope="release",
                    reference_dates=manifest["reference_dates"],
                    **{
                        k: quality[k]
                        for k in (
                            "source_count",
                            "accepted_count",
                            "rejected_count",
                            "rejected_by_reason",
                        )
                    },
                )
            )
        return result

    def envelope(self, operation, spec, n, limitations=None):
        releases = [
            dict(reference_date=day, release_id=self.dates[day])
            for day in sorted({c["reference_date"] for c in self.cohorts})
        ]
        normalized = spec.model_dump(exclude_none=True)
        return dict(
            contract_version=CONTRACT_VERSION,
            metric_version=METRIC_VERSION,
            operation=operation,
            snapshot_id=self.sid,
            data_kind=self.snapshot["identity"]["data_kind"],
            normalized_spec=normalized,
            analysis_id=analysis_id(operation, normalized, releases, self.cohorts),
            releases=releases,
            resolved_cohorts=self.cohorts,
            units="EUR/m2",
            methodology_path="/api/v1/methodology",
            coverage=self.coverage(releases),
            limitations=[
                COVERAGE_LIMIT,
                *(
                    [OFFICIAL_LIMIT]
                    if self.snapshot["identity"]["data_kind"] == "official"
                    else []
                ),
                *(limitations or []),
            ],
            observation_count=checked_count(n),
            empty=n == 0,
        )

    def grouped(self, conn, cohort, groups):
        # All interpolating ranks selected with integer arithmetic in DuckDB.
        # Only the six boundary values per group cross into Python Decimal.
        population, args = self.population(cohort)
        keys = ", ".join(groups)
        prefix = keys + ", " if keys else ""
        partition = "PARTITION BY " + keys if keys else ""
        rank_columns = []
        for k in (1, 2, 3):
            for ceiling in (0, 3):
                rank_columns.append(
                    f"max(v) FILTER (WHERE rn = ((n-1)*{k}+{ceiling})//4+1)"
                )
        query = f"""WITH ranked AS (
            SELECT {prefix}eur_per_m2 AS v,
              row_number() OVER ({partition} ORDER BY eur_per_m2) AS rn,
              count(*) OVER ({partition}) AS n
            FROM ({population})
        )
        SELECT {prefix}count(*), min(v), max(v), {", ".join(rank_columns)}
        FROM ranked
        {("GROUP BY " + keys + " ORDER BY " + keys) if keys else ""}
        LIMIT {MAX_GROUPS + 1}
        """
        rows = conn.execute(query, args).fetchall()
        if len(rows) > MAX_GROUPS:
            raise ContractError("limit_exceeded", "group_by", "max_groups")
        for row in rows:
            group = dict(zip(groups, row[: len(groups)]))
            n, low, high, *ranks = row[len(groups) :]
            values = [None] * 5
            if n:
                with localcontext() as ctx:
                    ctx.prec = 60
                    quantiles = []
                    for i, k in enumerate((1, 2, 3)):
                        fraction = Decimal(((n - 1) * k) % 4) / 4
                        left, right = ranks[2 * i : 2 * i + 2]
                        quantiles.append(left + (right - left) * fraction)
                    values = [low, *quantiles, high]
            yield group, n, values

    def aggregate(self, spec):
        self.resolve(spec)
        groups = [g for g in spec.group_by if g != "reference_date"]
        rows, empty_dates = [], []
        with connection() as conn:
            for cohort in self.cohorts:
                total = 0
                for group, n, values in self.grouped(conn, cohort, groups):
                    total += n
                    rows.append(
                        dict(
                            release_id=cohort["release_id"],
                            reference_date=cohort["reference_date"],
                            municipality_id=group.get("municipality_id"),
                            land_use_code=group.get("land_use_code"),
                            metrics=public_metrics(n, values),
                        )
                    )
                    if len(rows) > MAX_GROUPS:
                        raise ContractError("limit_exceeded", "group_by", "max_groups")
                if not total:
                    empty_dates.append(cohort["reference_date"])
        return dict(
            **self.envelope(
                "aggregate",
                spec,
                sum(row["metrics"]["observation_count"] for row in rows),
            ),
            rows=rows,
            row_count=len(rows),
            empty_dates=empty_dates,
        )

    def distribution(self, spec):
        self.resolve(spec)
        edges = [parse_decimal(v) for v in spec.edges]
        clauses, params = ["count(*) FILTER (WHERE eur_per_m2 < ?)"], [edges[0]]
        for i, (a, b) in enumerate(zip(edges, edges[1:])):
            op = "<=" if i == len(edges) - 2 else "<"
            clauses.append(
                f"count(*) FILTER (WHERE eur_per_m2 >= ? AND eur_per_m2 {op} ?)"
            )
            params += [a, b]
        clauses.append("count(*) FILTER (WHERE eur_per_m2 > ?)")
        params.append(edges[-1])
        sql, args = self.population(self.cohorts[0])
        with connection() as conn:
            counts = conn.execute(
                "SELECT " + ", ".join(clauses) + " FROM (" + sql + ")", params + args
            ).fetchone()
        bins = [
            dict(
                lower=a,
                upper=b,
                upper_inclusive=i == len(edges) - 2,
                observation_count=counts[i + 1],
            )
            for i, (a, b) in enumerate(zip(spec.edges, spec.edges[1:]))
        ]
        return dict(
            **self.envelope("distribution", spec, sum(counts)),
            edges=spec.edges,
            bins=bins,
            underflow_count=counts[0],
            overflow_count=counts[-1],
        )

    def comparability(self):
        matches = []
        for entry in self.snapshot["compatibility"]:
            for first, second in (("a", "b"), ("b", "a")):
                if all(
                    self.evidence_covers(entry, label, cohort)
                    for label, cohort in zip((first, second), self.cohorts)
                ):
                    matches.append(entry)
                    break
        for status in ("not_comparable", "confirmed", "unknown"):
            valid = [
                e
                for e in matches
                if e["status"] == status
                and e.get("evidence_ref")
                and e.get("references")
            ]
            if valid:
                return dict(
                    status=status,
                    reason_codes=sorted({r for e in valid for r in e["reason_codes"]}),
                    evidence_refs=sorted({e["evidence_ref"] for e in valid}),
                )
        return dict(
            status="unknown", reason_codes=["missing_evidence"], evidence_refs=[]
        )

    def evidence_covers(self, entry, label, cohort):
        if entry[label] != {k: cohort[k] for k in ("release_id", "reference_date")}:
            return False
        if (
            entry[label + "_land_use_codes"] != cohort["land_use_codes"]
            or entry[label + "_mapping_version"] != cohort["mapping_version"]
        ):
            return False
        selection = self.selections[(cohort["side"], cohort["reference_date"])]
        ids = selection.municipality_ids
        if ids is None:
            ids = self.dictionary(cohort["release_id"])["municipalities"].keys()
        if entry.get(label + "_all_municipalities") is True:
            return True
        scope = set(entry.get(label + "_municipality_ids", []))
        # A known discontinuity within a selected population cannot be erased
        # by a broader positive review of that population.
        if entry["status"] == "not_comparable":
            return bool(set(ids) & scope)
        return set(ids) <= scope

    def compare(self, spec):
        self.resolve(spec.a, "a")
        self.resolve(spec.b, "b")
        sides, medians = [], []
        with connection() as conn:
            for cohort in self.cohorts:
                _, n, values = next(self.grouped(conn, cohort, []))
                medians.append(values[2])
                sides.append(
                    dict(
                        release_id=cohort["release_id"],
                        reference_date=cohort["reference_date"],
                        metrics=public_metrics(n, values),
                        limitations=[COVERAGE_LIMIT],
                    )
                )
        comparability = self.comparability()
        limitations = []
        delta = percent = None
        if None in medians:
            limitations.append(EMPTY_LIMIT)
            comparability["reason_codes"] = sorted(
                set(comparability["reason_codes"] + ["empty_side"])
            )
        elif comparability["status"] == "confirmed":
            with localcontext() as ctx:
                ctx.prec = 60
                delta = medians[1] - medians[0]
                percent = delta / medians[0] * 100 if medians[0] else None
        else:
            limitations.append(
                dict(
                    code="comparison_unconfirmed",
                    message="No confirmed equivalence for these cohorts; differences are not reported.",
                    evidence_ref=None,
                )
            )
        return dict(
            **self.envelope(
                "compare",
                spec,
                sum(s["metrics"]["observation_count"] for s in sides),
                limitations,
            ),
            a=sides[0],
            b=sides[1],
            comparability=comparability,
            median_delta_eur_per_m2=rounded(delta),
            median_delta_percent=rounded(percent),
        )


def analyze(store, operation, request):
    models = {
        "aggregate": AggregateSpec,
        "distribution": HistogramSpec,
        "compare": CompareSpec,
    }
    if operation not in models:
        raise ContractError("unsupported_operation")
    spec = models[operation].model_validate(request)
    return getattr(Analysis(store, spec.snapshot_id), operation)(spec)
