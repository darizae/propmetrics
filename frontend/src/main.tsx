import React, { useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import {
  QueryClient,
  QueryClientProvider,
  useQuery,
} from "@tanstack/react-query";
import {
  AppShell,
  AppNavbar,
  AppNavbarLink,
  PageHeading,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  Button,
  Alert,
  Select,
  Input,
  Spinner,
  Table,
  TableHeader,
  TableRow,
  TableHead,
  TableBody,
  TableCell,
} from "@darizae/marisma";
import {
  BarChart,
  Bar,
  XAxis,
  YAxis,
  Tooltip,
  ResponsiveContainer,
  Legend,
} from "recharts";
import maplibregl from "maplibre-gl";
import type { GeoJSONSource } from "maplibre-gl";
import type { FeatureCollection, Geometry } from "geojson";
import {
  request,
  ApiError,
  dictPath,
  endpoint,
  artifact,
  base64url,
  decodeState,
  parseArtifact,
  saveFile,
  exportResult,
  type S,
  type Result,
  type Artifact,
  type Spec,
  type Operation,
} from "./api";
import "maplibre-gl/dist/maplibre-gl.css";
import "./style.css";
const nf = new Intl.NumberFormat("en-GB", { maximumFractionDigits: 2 });
const fmt = (v: string | number | null) =>
  v === null ? "—" : nf.format(Number(v));
const money = (v: string | null) => (v === null ? "—" : fmt(v) + " €/m²");
const key = (r: S["ZoneRecord"]) =>
  r.release_id + ":" + r.reference_date + ":" + r.source_zone_id;
const nav = [
  ["/", "Overview"],
  ["/explore", "Explore"],
  ["/compare", "Compare"],
  ["/data", "Data"],
  ["/agent", "Agent"],
];
function useLocation() {
  const [loc, setLoc] = useState(location.pathname + location.search);
  useEffect(() => {
    const fn = () => setLoc(location.pathname + location.search);
    window.addEventListener("popstate", fn);
    return () => window.removeEventListener("popstate", fn);
  }, []);
  return loc;
}
function go(path: string) {
  const u = new URL(path, location.origin);
  const sid = new URLSearchParams(location.search).get("snapshot");
  if (sid && !u.searchParams.has("snapshot") && u.pathname !== "/analysis")
    u.searchParams.set("snapshot", sid);
  history.pushState(null, "", u.pathname + u.search);
  window.dispatchEvent(new PopStateEvent("popstate"));
}
function Q<T>(k: unknown[], path: string, enabled = true, body?: unknown) {
  return useQuery({
    queryKey: k,
    queryFn: ({ signal }) => request<T>(path, signal, body),
    enabled,
    retry: (count, error) =>
      count < 2 &&
      error instanceof ApiError &&
      ["concurrency_limited", "rate_limited"].includes(error.code),
    retryDelay: 1000,
    staleTime: 60000,
  });
}
function Status({
  pending,
  error,
  retry,
}: {
  pending?: boolean;
  error?: Error | null;
  retry?: () => void;
}) {
  return pending ? (
    <p role="status" className="status">
      <Spinner /> Loading verified data…
    </p>
  ) : error ? (
    <Alert variant="danger" title="Unable to load">
      {error.message} {retry && <Button onClick={retry}>Retry</Button>}
    </Alert>
  ) : null;
}
function Heading({
  title,
  description,
  eyebrow = "LAND REFERENCE VALUES",
}: {
  title: string;
  description: string;
  eyebrow?: string;
}) {
  return (
    <PageHeading eyebrow={eyebrow} title={title} description={description} />
  );
}
function Coverage({
  r,
}: {
  r: { coverage: S["Coverage"][]; limitations: S["Limitation"][] };
}) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>Coverage & limitations</CardTitle>
      </CardHeader>
      <CardContent>
        {r.coverage.map((c) => (
          <div key={c.release_id} className="coverage">
            <strong>{c.reference_dates.join(", ")}</strong>
            <span>
              {fmt(c.accepted_count)} accepted / {fmt(c.source_count)} source
              records · {fmt(c.rejected_count)} excluded
            </span>
            {c.rejected_by_reason.map((x) => (
              <small key={x.reason}>
                {x.reason.replaceAll("_", " ")}: {fmt(x.count)}
              </small>
            ))}
          </div>
        ))}
        {r.limitations.map((x) => (
          <p className="muted" key={x.code}>
            {x.message}
          </p>
        ))}
      </CardContent>
    </Card>
  );
}
function Metrics({ m }: { m: S["Metrics"] }) {
  return (
    <div className="metrics">
      {[
        ["Median", money(m.median_eur_per_m2)],
        ["Observations", fmt(m.observation_count)],
        ["25th percentile", money(m.p25_eur_per_m2)],
        ["75th percentile", money(m.p75_eur_per_m2)],
      ].map(([label, v]) => (
        <Card key={label}>
          <CardContent>
            <span className="eyebrow">{label}</span>
            <p className="metric">{v}</p>
          </CardContent>
        </Card>
      ))}
    </div>
  );
}
function MetricTable({
  rows,
}: {
  rows: { label: string; metrics: S["Metrics"] }[];
}) {
  return (
    <Table scrollLabel="Exact metrics">
      <TableHeader>
        <TableRow>
          {["Cohort", "Count", "Min", "P25", "Median", "P75", "Max"].map(
            (x) => (
              <TableHead key={x}>{x}</TableHead>
            ),
          )}
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.map((r, i) => (
          <TableRow key={i}>
            <TableCell>{r.label}</TableCell>
            <TableCell>{fmt(r.metrics.observation_count)}</TableCell>
            {[
              r.metrics.min_eur_per_m2,
              r.metrics.p25_eur_per_m2,
              r.metrics.median_eur_per_m2,
              r.metrics.p75_eur_per_m2,
              r.metrics.max_eur_per_m2,
            ].map((x, j) => (
              <TableCell key={j}>{money(x)}</TableCell>
            ))}
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}
function Tools({ r }: { r: Result }) {
  const [msg, setMsg] = useState(""),
    [busy, setBusy] = useState(false);
  const current = useRef(r.analysis_id);
  current.current = r.analysis_id;
  return (
    <div className="actions">
      <Button
        disabled={busy}
        onClick={async () => {
          setBusy(true);
          setMsg("");
          try {
            await exportResult(r);
            if (current.current === r.analysis_id)
              setMsg("CSV and analysis artifact verified and downloaded.");
          } catch (e) {
            setMsg(String(e));
          } finally {
            setBusy(false);
          }
        }}
      >
        Export CSV + artifact
      </Button>
      <Button
        variant="secondary"
        onClick={() => {
          const s = base64url(JSON.stringify(artifact(r)));
          if (s.length > 4000) {
            saveFile(
              new Blob([JSON.stringify(artifact(r), null, 2)], {
                type: "application/json",
              }),
              "analysis.json",
            );
            setMsg("Analysis artifact saved; share URL would be too long.");
          } else go("/analysis?state=" + s);
        }}
      >
        Reopen / share
      </Button>
      <span role="status" className="muted">
        {msg}
      </span>
      <details className="id">
        <summary>Analysis identity</summary>
        <code>{r.analysis_id}</code>
      </details>
    </div>
  );
}
type Choice = { date: string; municipality: string; landUse: string };
const selection = (c: Choice): S["SelectionFields"] => ({
  reference_dates: [c.date],
  ...(c.municipality
    ? { municipality_ids: [c.municipality] }
    : { all_municipalities: true as const }),
  ...(c.landUse.startsWith("cohort:")
    ? { canonical_cohort_id: c.landUse.slice(7) }
    : { land_use_codes: [c.landUse] }),
});
function initial(d: S["DatasetDetail"], date?: string): Choice {
  const day = date || d.date_releases.at(-1)!.reference_date;
  const cohort = d.default_cohorts.find((x) => x.reference_date === day);
  return {
    date: day,
    municipality: "",
    landUse:
      cohort?.land_use_code ||
      (cohort?.canonical_cohort_id
        ? "cohort:" + cohort.canonical_cohort_id
        : ""),
  };
}
function readChoice(d: S["DatasetDetail"], prefix = ""): Choice {
  const p = new URLSearchParams(location.search);
  const c = initial(d, p.get(prefix + "date") ?? undefined);
  return {
    date: c.date,
    municipality: p.get(prefix + "municipality") ?? c.municipality,
    landUse: p.get(prefix + "use") ?? c.landUse,
  };
}
function params(c: Choice, prefix = "", p = new URLSearchParams()) {
  p.set(prefix + "date", c.date);
  p.set(prefix + "municipality", c.municipality);
  p.set(prefix + "use", c.landUse);
  return p;
}
function Filters({
  d,
  value,
  onApply,
  label = "Selection",
}: {
  d: S["DatasetDetail"];
  value: Choice;
  onApply: (v: Choice) => void;
  label?: string;
}) {
  const [draft, setDraft] = useState(value),
    [search, setSearch] = useState("");
  useEffect(
    () => setDraft(value),
    [value.date, value.municipality, value.landUse],
  );
  const sid = d.snapshot_id;
  const valid = d.date_releases.some((x) => x.reference_date === draft.date);
  const m = Q<S["Municipalities"]>(
    ["municipalities", sid, draft.date],
    dictPath("municipalities", sid, draft.date),
    valid,
  );
  const u = Q<S["LandUses"]>(
    ["uses", sid, draft.date],
    dictPath("land-uses", sid, draft.date),
    valid,
  );
  const places = m.data?.items || [];
  const uses = u.data?.items || [];
  const cohorts = [
    ...new Map(
      uses
        .flatMap((x) => x.canonical_cohorts)
        .map((x) => [x.canonical_cohort_id, x]),
    ).values(),
  ];
  const ready =
    valid &&
    m.isSuccess &&
    u.isSuccess &&
    (draft.municipality === "" ||
      places.some((x) => x.municipality_id === draft.municipality)) &&
    (uses.some((x) => x.land_use_code === draft.landUse) ||
      cohorts.some((x) => "cohort:" + x.canonical_cohort_id === draft.landUse));
  return (
    <Card>
      <CardContent>
        <fieldset>
          <legend>{label}</legend>
          <div className="filters">
            <Select
              label={label + " reference date"}
              value={draft.date}
              options={d.date_releases.map((x) => ({
                value: x.reference_date,
                label: x.reference_date,
              }))}
              onValueChange={(date) =>
                setDraft({ ...initial(d, date), municipality: "" })
              }
            />
            <Input
              label={label + " municipality search"}
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Name or official code"
            />
            <Select
              label={label + " municipality"}
              value={draft.municipality || "all"}
              options={[
                { value: "all", label: "All accepted municipalities" },
                ...places
                  .filter(
                    (x) =>
                      x.municipality_id === draft.municipality ||
                      (x.name + " " + x.municipality_id)
                        .toLowerCase()
                        .includes(search.toLowerCase()),
                  )
                  .map((x) => ({
                    value: x.municipality_id,
                    label: x.name + " · " + x.municipality_id,
                  })),
              ]}
              onValueChange={(v) =>
                setDraft({ ...draft, municipality: v === "all" ? "" : v })
              }
            />
            <Select
              label={label + " land use"}
              value={draft.landUse}
              placeholder="Choose exact code"
              options={[
                ...uses.map((x) => ({
                  value: x.land_use_code,
                  label: x.land_use_code + " — " + x.label,
                })),
                ...cohorts.map((x) => ({
                  value: "cohort:" + x.canonical_cohort_id,
                  label: x.label,
                })),
              ]}
              onValueChange={(v) => setDraft({ ...draft, landUse: v })}
            />
            <div className="filter-actions">
              <Button disabled={!ready} onClick={() => onApply(draft)}>
                Apply {label.toLowerCase()}
              </Button>
              <Button
                variant="ghost"
                onClick={() => {
                  setDraft(value);
                  setSearch("");
                }}
              >
                Reset
              </Button>
            </div>
          </div>
          <Status
            pending={m.isPending || u.isPending}
            error={m.error || u.error}
          />
          {!valid && (
            <Alert variant="danger">
              Reference date is not in this snapshot. Choose a valid date.
            </Alert>
          )}
        </fieldset>
      </CardContent>
    </Card>
  );
}
const edges = ["0", "100", "250", "500", "1000", "2000", "4000", "10000"];
function Histogram({
  a,
  b,
}: {
  a: S["DistributionResult"];
  b?: S["DistributionResult"];
}) {
  const data = [
    {
      label: "Below " + a.edges[0],
      A: a.underflow_count,
      B: b?.underflow_count,
    },
    ...a.bins.map((x, i) => ({
      label: x.lower + "–" + x.upper,
      A: x.observation_count,
      B: b?.bins[i]?.observation_count,
    })),
    {
      label: "Above " + a.edges.at(-1),
      A: a.overflow_count,
      B: b?.overflow_count,
    },
  ];
  return (
    <Card>
      <CardHeader>
        <CardTitle>Distribution · EUR/m²</CardTitle>
      </CardHeader>
      <CardContent>
        <div className="chart" aria-hidden="true">
          <ResponsiveContainer width="100%" height={240}>
            <BarChart data={data} accessibilityLayer={false}>
              <XAxis
                dataKey="label"
                tick={{ fontSize: 10, fill: "var(--marisma-muted)" }}
              />
              <YAxis
                allowDecimals={false}
                tick={{ fill: "var(--marisma-muted)" }}
              />
              <Tooltip
                contentStyle={{
                  background: "var(--marisma-card)",
                  color: "var(--marisma-text)",
                }}
              />
              {b && <Legend />}
              <Bar
                dataKey="A"
                name={b ? "Cohort A" : "Observations"}
                fill="var(--marisma-primary)"
                isAnimationActive={false}
              />
              {b && (
                <Bar
                  dataKey="B"
                  name="Cohort B"
                  fill="#b77928"
                  isAnimationActive={false}
                />
              )}
            </BarChart>
          </ResponsiveContainer>
        </div>
        <details>
          <summary>Exact bin counts (table)</summary>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Range</TableHead>
                <TableHead>{b ? "A" : "Count"}</TableHead>
                {b && <TableHead>B</TableHead>}
              </TableRow>
            </TableHeader>
            <TableBody>
              {data.map((x) => (
                <TableRow key={x.label}>
                  <TableCell>{x.label}</TableCell>
                  <TableCell>{fmt(x.A)}</TableCell>
                  {b && <TableCell>{fmt(x.B ?? 0)}</TableCell>}
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </details>
        <p className="muted">
          Bins are lower-inclusive, upper-exclusive except the final interval.
          Below/above counts are separate.
        </p>
      </CardContent>
    </Card>
  );
}
function Overview({ d, loc }: { d: S["DatasetDetail"]; loc: string }) {
  const c = readChoice(d),
    spec: S["AggregateSpec"] = {
      snapshot_id: d.snapshot_id,
      ...selection(c),
      group_by: ["reference_date"],
    };
  const h = { snapshot_id: d.snapshot_id, ...selection(c), edges };
  const a = Q<S["AggregateResult"]>(
    ["aggregate", spec],
    endpoint("aggregate"),
    !!c.landUse,
    spec,
  );
  const hist = Q<S["DistributionResult"]>(
    ["distribution", h],
    endpoint("distribution"),
    !!c.landUse,
    h,
  );
  const historical = {
    ...spec,
    reference_dates: d.date_releases.map((x) => x.reference_date),
  };
  const series = Q<S["AggregateResult"]>(
    ["series", historical],
    endpoint("aggregate"),
    !!c.landUse,
    historical,
  );
  return (
    <>
      <Heading
        title="Land value intelligence"
        description="Explore published Bodenrichtwerte (BRW), not property transaction prices."
      />
      <Filters d={d} value={c} onApply={(v) => go("/?" + params(v))} />
      {!c.landUse && (
        <Alert variant="info">Select a land-use cohort to start.</Alert>
      )}
      <Status
        pending={!!c.landUse && a.isPending}
        error={a.error}
        retry={() => a.refetch()}
      />
      {a.data && (
        <>
          <Metrics m={a.data.rows[0].metrics} />
          {a.data.empty && (
            <Alert variant="info">
              No accepted observations match this selection.
            </Alert>
          )}
          <Tools r={a.data} />
          <Coverage r={a.data} />
        </>
      )}
      <Status pending={!!c.landUse && hist.isPending} error={hist.error} />
      {hist.data && <Histogram a={hist.data} />}
      <Card>
        <CardHeader>
          <CardTitle>Reference-date observations</CardTitle>
        </CardHeader>
        <CardContent>
          <Status
            pending={!!c.landUse && series.isPending}
            error={series.error}
          />
          {series.data && (
            <MetricTable
              rows={series.data.rows.map((x) => ({
                label: x.reference_date,
                metrics: x.metrics,
              }))}
            />
          )}
          <p className="muted">
            Separate cross-sectional values. No trend line or growth claim
            without reviewed equivalence.
          </p>
        </CardContent>
      </Card>
    </>
  );
}
function Compare({ d }: { d: S["DatasetDetail"] }) {
  const a = readChoice(d, "a_"),
    b = readChoice(d, "b_");
  if (!new URLSearchParams(location.search).has("a_date"))
    a.date = d.date_releases[0].reference_date;
  const spec: S["CompareSpec"] = {
    snapshot_id: d.snapshot_id,
    a: selection(a),
    b: selection(b),
  };
  const enabled = !!a.landUse && !!b.landUse;
  const cmp = Q<S["CompareResult"]>(
    ["compare", spec],
    endpoint("compare"),
    enabled,
    spec,
  );
  const ha = { snapshot_id: d.snapshot_id, ...selection(a), edges },
    hb = { snapshot_id: d.snapshot_id, ...selection(b), edges };
  const qa = Q<S["DistributionResult"]>(
      ["distribution", ha],
      endpoint("distribution"),
      enabled,
      ha,
    ),
    qb = Q<S["DistributionResult"]>(
      ["distribution", hb],
      endpoint("distribution"),
      enabled,
      hb,
    );
  function apply(x: Choice, side: "a" | "b") {
    go(
      "/compare?" +
        params(side === "b" ? x : b, "b_", params(side === "a" ? x : a, "a_")),
    );
  }
  return (
    <>
      <Heading
        title="Compare cohorts"
        description="Two explicit selections, identical histogram bins and a conservative comparability assessment."
      />
      <div className="two">
        <Filters
          d={d}
          label="Cohort A"
          value={a}
          onApply={(x) => apply(x, "a")}
        />
        <Filters
          d={d}
          label="Cohort B"
          value={b}
          onApply={(x) => apply(x, "b")}
        />
      </div>
      <Status
        pending={enabled && cmp.isPending}
        error={cmp.error}
        retry={() => cmp.refetch()}
      />
      {cmp.data && (
        <>
          <Alert
            variant={
              cmp.data.comparability.status === "confirmed"
                ? "success"
                : "warning"
            }
            title={
              "Comparability: " +
              cmp.data.comparability.status.replace("_", " ")
            }
          >
            {cmp.data.comparability.reason_codes.join(", ") ||
              "Reviewed evidence applies."}{" "}
            {cmp.data.median_delta_percent === null
              ? "No percentage change is asserted."
              : "Median difference: " +
                fmt(cmp.data.median_delta_percent) +
                "%"}
          </Alert>
          <Card>
            <CardContent>
              <MetricTable
                rows={[
                  {
                    label: "A · " + cmp.data.a.reference_date,
                    metrics: cmp.data.a.metrics,
                  },
                  {
                    label: "B · " + cmp.data.b.reference_date,
                    metrics: cmp.data.b.metrics,
                  },
                ]}
              />
            </CardContent>
          </Card>
          <Tools r={cmp.data} />
          <Coverage r={cmp.data} />
        </>
      )}
      <Status
        pending={enabled && (qa.isPending || qb.isPending)}
        error={qa.error || qb.error}
      />
      {qa.data && qb.data && <Histogram a={qa.data} b={qb.data} />}
    </>
  );
}
const bands = [
  { limit: 250, color: "#d9eee8", label: "Below 250" },
  { limit: 500, color: "#94c7b9", label: "250–499.99" },
  { limit: 1000, color: "#4b9b8a", label: "500–999.99" },
  { limit: 2000, color: "#237267", label: "1,000–1,999.99" },
  { limit: Infinity, color: "#17443f", label: "2,000 or more" },
];
function MapCanvas({
  items,
  bbox,
  onViewport,
  onSelect,
}: {
  items: S["ZoneItem"][];
  bbox: number[];
  onViewport: (b: number[]) => void;
  onSelect: (r: S["ZoneRecord"]) => void;
}) {
  const el = useRef<HTMLDivElement>(null),
    map = useRef<maplibregl.Map | null>(null),
    [loaded, setLoaded] = useState(false),
    [fail, setFail] = useState("");
  const callbacks = useRef({ onViewport, onSelect, items });
  callbacks.current = { onViewport, onSelect, items };
  useEffect(() => {
    if (!el.current) return;
    try {
      const m = new maplibregl.Map({
        container: el.current,
        style: {
          version: 8,
          sources: {},
          layers: [
            {
              id: "background",
              type: "background",
              paint: { "background-color": "#e7eeec" },
            },
          ],
        },
        bounds: [
          [bbox[0], bbox[1]],
          [bbox[2], bbox[3]],
        ],
        fitBoundsOptions: { padding: 8, duration: 0 },
        attributionControl: false,
        maxZoom: 18,
        minZoom: 5,
      });
      map.current = m;
      m.addControl(
        new maplibregl.NavigationControl({ showCompass: false }),
        "top-right",
      );
      m.on("load", () => {
        m.addSource("zones", {
          type: "geojson",
          data: { type: "FeatureCollection", features: [] },
        });
        m.addLayer({
          id: "fills",
          type: "fill",
          source: "zones",
          paint: {
            "fill-color": [
              "step",
              ["get", "value"],
              bands[0].color,
              250,
              bands[1].color,
              500,
              bands[2].color,
              1000,
              bands[3].color,
              2000,
              bands[4].color,
            ],
            "fill-opacity": 0.82,
          },
        });
        m.addLayer({
          id: "lines",
          type: "line",
          source: "zones",
          paint: { "line-color": "#172e2a", "line-width": 0.7 },
        });
        m.on("click", "fills", (e) => {
          const id = e.features?.[0]?.properties?.id;
          const row = callbacks.current.items.find((x) => key(x.record) === id);
          if (row) callbacks.current.onSelect(row.record);
        });
        setLoaded(true);
      });
      m.on("error", () =>
        setFail("Map rendering unavailable. Use the accessible zone table."),
      );
      return () => {
        m.remove();
        map.current = null;
        setLoaded(false);
      };
    } catch {
      setFail("WebGL unavailable. Use the accessible zone table.");
    }
  }, []);
  useEffect(() => {
    if (!loaded || !map.current) return;
    const data: FeatureCollection<Geometry> = {
      type: "FeatureCollection",
      features: items
        .filter((x) => x.geometry)
        .map((x) => ({
          type: "Feature",
          geometry: x.geometry as Geometry,
          properties: { id: key(x.record), value: Number(x.record.eur_per_m2) },
        })),
    };
    (map.current.getSource("zones") as GeoJSONSource).setData(data);
  }, [items, loaded]);
  return (
    <>
      <div className="map-frame">
        <div
          ref={el}
          className="map"
          aria-label="Interactive land reference zone map"
        />
        <div className="map-credit">
          Offline vector zones · no external tiles
        </div>
      </div>
      {fail && <Alert variant="warning">{fail}</Alert>}
      <Button
        variant="secondary"
        disabled={!loaded}
        onClick={() => {
          const b = map.current!.getBounds();
          callbacks.current.onViewport(
            [b.getWest(), b.getSouth(), b.getEast(), b.getNorth()].map((x) =>
              Number(x.toFixed(8)),
            ),
          );
        }}
      >
        Apply visible map area
      </Button>
      <div className="legend" aria-label="Map legend in EUR per square metre">
        {bands.map((x) => (
          <span key={x.label}>
            <i style={{ background: x.color }} />
            {x.label}
          </span>
        ))}
      </div>
    </>
  );
}
function ZoneTable({
  r,
  onSelect,
}: {
  r: S["ZonesResult"];
  onSelect: (r: S["ZoneRecord"]) => void;
}) {
  return (
    <Table scrollLabel="Zone observations">
      <TableHeader>
        <TableRow>
          {[
            "Zone ID",
            "Municipality",
            "Land use",
            "Value €/m²",
            "District",
            "Details",
          ].map((x) => (
            <TableHead key={x}>{x}</TableHead>
          ))}
        </TableRow>
      </TableHeader>
      <TableBody>
        {r.items.map((x) => (
          <TableRow key={key(x.record)}>
            <TableCell>{x.record.source_zone_id}</TableCell>
            <TableCell>{x.record.municipality_name}</TableCell>
            <TableCell>{x.record.land_use_code}</TableCell>
            <TableCell>{fmt(x.record.eur_per_m2)}</TableCell>
            <TableCell>{x.record.district ?? "—"}</TableCell>
            <TableCell>
              <Button variant="secondary" onClick={() => onSelect(x.record)}>
                Inspect {x.record.source_zone_id}
              </Button>
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}
function ZoneDetail({
  selected,
  snapshot,
  close,
}: {
  selected: S["ZoneRecord"];
  snapshot: string;
  close: () => void;
}) {
  const detail = Q<S["ZoneDetail"]>(
    ["zone", snapshot, selected],
    selected
      ? "/api/v1/zones/" +
          encodeURIComponent(selected.release_id) +
          "/" +
          selected.reference_date +
          "/" +
          base64url(selected.source_zone_id) +
          "?snapshot_id=" +
          snapshot
      : "",
    !!selected,
  );
  return (
    <Card>
      <CardHeader>
        <CardTitle>Zone {selected.source_zone_id}</CardTitle>
      </CardHeader>
      <CardContent>
        <Status pending={detail.isPending} error={detail.error} />
        {detail.data && (
          <>
            <p className="metric">
              {money(detail.data.item.record.eur_per_m2)}
            </p>
            <p>
              {detail.data.item.record.municipality_name} ·{" "}
              {detail.data.item.record.land_use_label} ·{" "}
              {detail.data.item.record.reference_date}
            </p>
            <p>Geometry: {detail.data.item.geometry_info.status}</p>
            <code className="id">{detail.data.item.record.release_id}</code>
          </>
        )}
        <Button variant="secondary" onClick={close}>
          Close detail
        </Button>
      </CardContent>
    </Card>
  );
}
function Explore({
  d,
  loc,
  tableOnly = false,
}: {
  d: S["DatasetDetail"];
  loc: string;
  tableOnly?: boolean;
}) {
  const c = readChoice(d);
  const p = new URLSearchParams(location.search);
  const defaultB =
    d.data_kind === "synthetic"
      ? [6.9, 50.9, 7.3, 51.3]
      : [6.65, 51.12, 6.95, 51.36];
  const bbox = p.has("bbox") ? p.get("bbox")!.split(",").map(Number) : defaultB;
  const validB =
    bbox.length === 4 &&
    bbox.every(Number.isFinite) &&
    bbox[0] < bbox[2] &&
    bbox[1] < bbox[3] &&
    (bbox[2] - bbox[0]) * (bbox[3] - bbox[1]) <= 1;
  const entire = tableOnly || p.get("entire") === "1";
  const sort = p.get("sort") || "zone_key";
  const spec: S["ZoneSpec"] = {
    snapshot_id: d.snapshot_id,
    ...selection(c),
    ...(entire ? {} : { bbox }),
    sort: sort as S["ZoneSpec"]["sort"],
  };
  const [cursor, setCursor] = useState<string | undefined>(),
    [stack, setStack] = useState<(string | undefined)[]>([]),
    [selected, setSelected] = useState<S["ZoneRecord"] | null>(null),
    [bboxDraft, setBboxDraft] = useState(bbox.join(","));
  useEffect(() => {
    setCursor(undefined);
    setStack([]);
    setSelected(null);
    setBboxDraft(bbox.join(","));
  }, [loc]);
  const body = {
    ...spec,
    page_size: 50,
    include_geometry: !entire,
    ...(cursor ? { cursor } : {}),
  };
  const q = Q<S["ZonesResult"]>(
    ["zones", loc, body],
    endpoint("zones"),
    !!c.landUse && (entire || validB),
    body,
  );
  function update(changes: Record<string, string>) {
    const pp = params(c);
    if (p.has("bbox")) pp.set("bbox", p.get("bbox")!);
    if (p.has("entire")) pp.set("entire", p.get("entire")!);
    if (p.has("sort")) pp.set("sort", p.get("sort")!);
    Object.entries(changes).forEach(([k, v]) => pp.set(k, v));
    go((tableOnly ? "/data" : "/explore") + "?" + pp);
  }
  return (
    <>
      <Heading
        title={tableOnly ? "Data catalogue" : "Explore the zones"}
        description={
          tableOnly
            ? "Inspect exact records, source archives and methodology."
            : "Pan or zoom, apply a bounded viewport, and inspect the underlying accepted observations."
        }
      />
      <Filters
        d={d}
        value={c}
        onApply={(v) =>
          go((tableOnly ? "/data" : "/explore") + "?" + params(v))
        }
      />
      {!tableOnly && (
        <Card>
          <CardContent>
            <Input
              label="Viewport (west, south, east, north)"
              value={bboxDraft}
              onChange={(e) => setBboxDraft(e.target.value)}
            />
            <div className="actions">
              <Button onClick={() => update({ bbox: bboxDraft, entire: "0" })}>
                Apply coordinates
              </Button>
              <Button
                variant="secondary"
                onClick={() => update({ entire: entire ? "0" : "1" })}
              >
                {entire ? "Use map area" : "Entire cohort table"}
              </Button>
            </div>
            {!entire && !validB && (
              <Alert variant="warning">
                Enter a valid bounding box of at most one square degree.
              </Alert>
            )}
            {!entire && validB && (
              <MapCanvas
                key={bbox.join(",")}
                items={q.data?.items || []}
                bbox={bbox}
                onViewport={(v) => update({ bbox: v.join(","), entire: "0" })}
                onSelect={setSelected}
              />
            )}
          </CardContent>
        </Card>
      )}
      <Select
        label="Sort records"
        value={sort}
        options={[
          { value: "zone_key", label: "Zone identity" },
          { value: "value_asc", label: "Lowest value first" },
          { value: "value_desc", label: "Highest value first" },
        ]}
        onValueChange={(v) => update({ sort: v })}
      />
      <Status
        pending={!!c.landUse && (entire || validB) && q.isPending}
        error={q.error}
        retry={() => q.refetch()}
      />
      {q.data && (
        <>
          <Alert
            variant={
              q.data.has_more || q.data.geometry_incomplete ? "warning" : "info"
            }
          >
            {fmt(q.data.observation_count)} matching observations;{" "}
            {fmt(q.data.returned_count)} on this page.{" "}
            {q.data.has_more || q.data.geometry_incomplete
              ? "Map page is incomplete; refine or paginate."
              : ""}
          </Alert>
          {q.data.empty ? (
            <p>No accepted observations match the selection.</p>
          ) : (
            <ZoneTable r={q.data} onSelect={setSelected} />
          )}
          <div className="actions">
            <Button
              variant="secondary"
              disabled={!stack.length}
              onClick={() => {
                setCursor(stack.at(-1));
                setStack(stack.slice(0, -1));
                setSelected(null);
              }}
            >
              Previous page
            </Button>
            <Button
              disabled={!q.data.next_cursor}
              onClick={() => {
                setStack([...stack, cursor]);
                setCursor(q.data!.next_cursor!);
                setSelected(null);
              }}
            >
              Next page
            </Button>
          </div>
          <Tools r={q.data} />
          <Coverage r={q.data} />
        </>
      )}
      {selected && (
        <ZoneDetail
          selected={selected}
          snapshot={d.snapshot_id}
          close={() => setSelected(null)}
        />
      )}
      {tableOnly && <Provenance d={d} />}
    </>
  );
}
function Provenance({ d }: { d: S["DatasetDetail"] }) {
  const m = Q<S["Methodology"]>(["methodology"], "/api/v1/methodology");
  return (
    <>
      <Card>
        <CardHeader>
          <CardTitle>Source provenance</CardTitle>
        </CardHeader>
        <CardContent>
          {d.releases.map((r) => (
            <details key={r.release_id}>
              <summary>
                {r.reference_dates.join(", ")} · {r.source_crs}
              </summary>
              <code className="id">{r.release_id}</code>
              {r.sources.map((s) => (
                <div key={s.archive_sha256}>
                  <p>
                    {s.publisher} · {s.attribution}
                  </p>
                  <p>Retrieved {s.retrieved_at_utc}</p>
                  <p>
                    {s.license_name} ·{" "}
                    {s.license_url.startsWith("https://") ? (
                      <a href={s.license_url} rel="noreferrer">
                        Licence
                      </a>
                    ) : (
                      <span>{s.license_url}</span>
                    )}
                  </p>
                  <p>
                    {s.url.startsWith("https://") ? (
                      <a href={s.url} rel="noreferrer">
                        Source archive
                      </a>
                    ) : (
                      <span>{s.url}</span>
                    )}
                  </p>
                  <code className="id">{s.archive_sha256}</code>
                </div>
              ))}
            </details>
          ))}
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <CardTitle>Methodology</CardTitle>
        </CardHeader>
        <CardContent>
          <Status pending={m.isPending} error={m.error} />
          {m.data && (
            <>
              <p>{m.data.cohort_policy}</p>
              <p>{m.data.rounding_policy}</p>
              {m.data.metric_definitions.map((x) => (
                <p key={x.name}>
                  <strong>{x.name}: </strong>
                  {x.description}
                </p>
              ))}
            </>
          )}
        </CardContent>
      </Card>
    </>
  );
}
function Agent() {
  const [error, setError] = useState("");
  return (
    <>
      <Heading
        title="Agent & reproducibility"
        description="The same read-only API is available to local CLI and MCP clients. No model credentials or embedded chatbot."
      />
      <Card>
        <CardHeader>
          <CardTitle>Local CLI</CardTitle>
        </CardHeader>
        <CardContent>
          <pre>bin/propmetrics datasets list --json</pre>
          <pre>bin/propmetrics aggregate --spec selection.json --json</pre>
          <p>
            Choose exact IDs from discovery. Supply a JSON selection, not a
            natural-language estimate.
          </p>
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <CardTitle>Local MCP</CardTitle>
        </CardHeader>
        <CardContent>
          <pre>.venv/bin/python -m propmetrics.mcp_server</pre>
          <p>
            Start the loopback API first. The stdio server exposes dataset
            discovery, metrics, comparisons, map zone queries and bounded
            export.
          </p>
          <a href="/openapi.json">Full API contract (OpenAPI)</a>
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <CardTitle>Reopen an analysis</CardTitle>
        </CardHeader>
        <CardContent>
          <label className="field">
            Choose an analysis artifact
            <input
              type="file"
              accept=".json,application/json"
              onChange={async (e) => {
                try {
                  const f = e.target.files?.[0];
                  if (!f) return;
                  if (f.size > 65536) throw Error("File exceeds 64 KiB.");
                  const a = parseArtifact(await f.text());
                  const s = base64url(JSON.stringify(a));
                  if (s.length > 4000) {
                    sessionStorage.setItem(
                      "propmetrics-import",
                      JSON.stringify(a),
                    );
                    go("/analysis?import=1");
                  } else go("/analysis?state=" + s);
                } catch (e) {
                  setError(String(e));
                }
              }}
            />
          </label>
          {error && <Alert variant="danger">{error}</Alert>}
        </CardContent>
      </Card>
    </>
  );
}
function Replay() {
  const [selected, setSelected] = useState<S["ZoneRecord"] | null>(null);
  let a: Artifact | undefined,
    err = "";
  try {
    const p = new URLSearchParams(location.search);
    a =
      p.get("import") === "1"
        ? parseArtifact(sessionStorage.getItem("propmetrics-import") || "")
        : decodeState(p.get("state") || "");
  } catch (e) {
    err =
      "Invalid or unsupported analysis state. Check the original link or import the artifact.";
  }
  const body =
    a?.operation === "zones"
      ? { ...a.spec, page_size: 50, include_geometry: false }
      : a?.spec;
  const q = Q<Result>(
    ["reopen", a?.analysis_id, body],
    a ? endpoint(a.operation) : "",
    !!a,
    body,
  );
  return (
    <>
      <Heading
        title="Reopen exact analysis"
        description="The pinned snapshot and specification are recomputed; a different identity is never silently accepted."
      />
      {err && <Alert variant="danger">{err}</Alert>}
      <Status pending={!!a && q.isPending} error={q.error} />
      {q.data &&
        a &&
        (q.data.analysis_id !== a.analysis_id ? (
          <Alert variant="danger">
            Analysis identity mismatch. Export disabled.
          </Alert>
        ) : (
          <>
            <Alert variant="success">
              Exact analysis identity verified.{" "}
              {q.data.data_kind === "synthetic"
                ? "Synthetic data."
                : "Official source data."}
            </Alert>
            <Tools r={q.data} />
            {q.data.operation === "aggregate" && (
              <MetricTable
                rows={q.data.rows.map((x) => ({
                  label: x.reference_date,
                  metrics: x.metrics,
                }))}
              />
            )}{" "}
            {q.data.operation === "compare" && (
              <MetricTable
                rows={[
                  { label: "A", metrics: q.data.a.metrics },
                  { label: "B", metrics: q.data.b.metrics },
                ]}
              />
            )}{" "}
            {q.data.operation === "distribution" && <Histogram a={q.data} />}{" "}
            {q.data.operation === "zones" && (
              <>
                <ZoneTable r={q.data} onSelect={setSelected} />
                {selected && (
                  <ZoneDetail
                    selected={selected}
                    snapshot={a.snapshot_id}
                    close={() => setSelected(null)}
                  />
                )}
              </>
            )}
            <Coverage r={q.data} />
          </>
        ))}
    </>
  );
}
function App() {
  const loc = useLocation(),
    path = loc.split("?")[0];
  const [mode, setMode] = useState(localStorage.getItem("pm-mode") || "light"),
    [accent, setAccent] = useState(
      localStorage.getItem("pm-accent") || "reedwater",
    );
  useEffect(() => {
    document.documentElement.dataset.marismaMode = mode;
    document.documentElement.dataset.marismaAccent = accent;
    localStorage.setItem("pm-mode", mode);
    localStorage.setItem("pm-accent", accent);
  }, [mode, accent]);
  const list = Q<S["Datasets"]>(["datasets"], "/api/v1/datasets");
  const sid =
    new URLSearchParams(location.search).get("snapshot") ||
    list.data?.active_snapshot_id ||
    "";
  const d = Q<S["DatasetDetail"]>(
    ["dataset", sid],
    "/api/v1/datasets/" + sid,
    !!sid,
  );
  useEffect(() => {
    if (
      sid &&
      !new URLSearchParams(location.search).has("snapshot") &&
      path !== "/analysis" &&
      path !== "/agent"
    ) {
      const u = new URL(location.href);
      u.searchParams.set("snapshot", sid);
      history.replaceState(null, "", u.pathname + u.search);
      window.dispatchEvent(new PopStateEvent("popstate"));
    }
  }, [sid, path]);
  return (
    <AppShell
      header={
        <AppNavbar
          brand={
            <a
              className="brand"
              href="/"
              onClick={(e) => {
                e.preventDefault();
                go("/");
              }}
            >
              <span className="mark">PM</span>PropMetrics <small>2.0</small>
            </a>
          }
          actions={
            <div className="theme-controls">
              <Button
                variant="ghost"
                onClick={() => setMode(mode === "light" ? "dark" : "light")}
                aria-label="Toggle light or dark mode"
              >
                {mode === "light" ? "Dark" : "Light"}
              </Button>
              <Button
                variant="ghost"
                onClick={() =>
                  setAccent(accent === "reedwater" ? "tidal-blue" : "reedwater")
                }
                aria-label="Switch colour theme"
              >
                {accent === "reedwater" ? "Blue" : "Green"}
              </Button>
            </div>
          }
        >
          {nav.map(([url, label]) => (
            <AppNavbarLink
              key={url}
              href={url}
              current={path === url}
              onClick={(e) => {
                e.preventDefault();
                go(url);
              }}
            >
              {label}
            </AppNavbarLink>
          ))}
        </AppNavbar>
      }
      mainClassName="workspace"
    >
      <div className="topline">
        <span>NRW / BORIS</span>
        <span>
          {d.data
            ? d.data.data_kind === "synthetic"
              ? "SYNTHETIC DEMO · NOT OFFICIAL"
              : "OFFICIAL SOURCE · REVIEWED LOCAL SNAPSHOT"
            : "LOCAL WORKSPACE"}
        </span>
      </div>
      {path === "/agent" ? (
        <Agent />
      ) : path === "/analysis" ? (
        <Replay key={loc} />
      ) : (
        <>
          <Status
            pending={list.isPending || (!!sid && d.isPending)}
            error={list.error || d.error}
            retry={() => {
              list.refetch();
              d.refetch();
            }}
          />
          {list.data && !sid && (
            <Alert variant="warning">
              No active snapshot. Prepare a local dataset first.
            </Alert>
          )}
          {d.data && (
            <>
              <div className="dataset-line">
                <span>
                  Snapshot <code>{d.data.snapshot_id.slice(0, 15)}…</code>
                </span>
                {list.data && list.data.items.length > 1 && (
                  <Select
                    label="Retained snapshot"
                    value={sid}
                    options={list.data.items.map((x) => ({
                      value: x.snapshot_id,
                      label: x.data_kind + " · " + x.snapshot_id.slice(0, 15),
                    }))}
                    onValueChange={(v) => go(path + "?snapshot=" + v)}
                  />
                )}{" "}
                <span>
                  {d.data.date_releases
                    .map((x) => x.reference_date)
                    .join(" / ")}
                </span>
                <span>EUR/m² · accepted observations</span>
              </div>
              {path === "/explore" ? (
                <Explore key={loc} d={d.data} loc={loc} />
              ) : path === "/data" ? (
                <Explore key={loc} d={d.data} loc={loc} tableOnly />
              ) : path === "/compare" ? (
                <Compare d={d.data} />
              ) : path === "/" ? (
                <Overview d={d.data} loc={loc} />
              ) : (
                <Alert variant="danger">Unknown workspace.</Alert>
              )}
            </>
          )}
        </>
      )}
      <footer>
        PropMetrics · Source attribution and methodology in Data · Local
        read-only analytics
      </footer>
    </AppShell>
  );
}
createRoot(document.getElementById("root")!).render(
  <QueryClientProvider client={new QueryClient()}>
    <App />
  </QueryClientProvider>,
);
