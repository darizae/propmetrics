import type { components } from "./schema";
export type S = components["schemas"];
export type Operation = "aggregate" | "distribution" | "compare" | "zones";
export type Result =
  | S["AggregateResult"]
  | S["DistributionResult"]
  | S["CompareResult"]
  | S["ZonesResult"];
export type Spec =
  | S["AggregateSpec"]
  | S["HistogramSpec"]
  | S["CompareSpec"]
  | S["ZoneSpec"];
export const endpoint = (op: Operation) =>
  "/api/v1/" + (op === "zones" ? "zones/query" : op);
export class ApiError extends Error {
  code: string;
  constructor(code: string, message: string) {
    super(message);
    this.code = code;
  }
}
// Keep browser fan-out within the server's four-query concurrency guard.
let running = 0;
const waiting: Array<() => void> = [];
async function bounded<T>(
  fn: () => Promise<T>,
  signal?: AbortSignal,
): Promise<T> {
  if (signal?.aborted) throw new DOMException("Aborted", "AbortError");
  if (running >= 3) {
    if (waiting.length >= 32) throw Error("Too many queued requests.");
    await new Promise<void>((resolve, reject) => {
      const next = () => {
        signal?.removeEventListener("abort", abort);
        resolve();
      };
      const abort = () => {
        const i = waiting.indexOf(next);
        if (i >= 0) waiting.splice(i, 1);
        reject(new DOMException("Aborted", "AbortError"));
      };
      waiting.push(next);
      signal?.addEventListener("abort", abort, { once: true });
    });
  } else running++;
  try {
    if (signal?.aborted) throw new DOMException("Aborted", "AbortError");
    return await fn();
  } finally {
    const next = waiting.shift();
    if (next) next();
    else running--;
  }
}
export async function request<T>(
  path: string,
  signal?: AbortSignal,
  body?: unknown,
): Promise<T> {
  return bounded(async () => {
    const response = await fetch(path, {
      signal,
      credentials: "same-origin",
      redirect: "error",
      ...(body === undefined
        ? {}
        : {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
          }),
    });
    if (!response.ok) {
      const data = await response.json().catch(() => null);
      throw new ApiError(
        data?.error?.code || "http_error",
        data?.error?.message || "HTTP " + response.status,
      );
    }
    return response.json();
  }, signal);
}
export const dictPath = (kind: string, sid: string, date: string) =>
  "/api/v1/" +
  kind +
  "?" +
  new URLSearchParams({
    snapshot_id: sid,
    reference_date: date,
    page_size: "500",
  });
export function artifact(r: Result, sha: string | null = null) {
  return {
    artifact_version: "1",
    contract_version: r.contract_version,
    metric_version: r.metric_version,
    operation: r.operation,
    snapshot_id: r.snapshot_id,
    data_kind: r.data_kind,
    analysis_id: r.analysis_id,
    releases: r.releases,
    resolved_cohorts: r.resolved_cohorts,
    coverage: r.coverage,
    limitations: r.limitations,
    spec: r.normalized_spec,
    manifest_path: "/api/v1/datasets/" + r.snapshot_id,
    csv_sha256: sha,
  };
}
export type Artifact = ReturnType<typeof artifact>;
export function base64url(value: string) {
  return btoa(String.fromCharCode(...new TextEncoder().encode(value)))
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/, "");
}
export function parseArtifact(raw: string): Artifact {
  if (raw.length > 65536) throw Error("Artifact exceeds 64 KiB.");
  const a = JSON.parse(raw);
  if (
    !a ||
    typeof a !== "object" ||
    a.artifact_version !== "1" ||
    a.contract_version !== "v1" ||
    a.metric_version !== "brw-unweighted-v1" ||
    !["aggregate", "distribution", "compare", "zones"].includes(a.operation) ||
    !/^s1-[a-f0-9]{64}$/.test(a.snapshot_id) ||
    !/^a1-[a-f0-9]{64}$/.test(a.analysis_id) ||
    !a.spec ||
    a.spec.snapshot_id !== a.snapshot_id
  )
    throw Error("Invalid or unsupported analysis artifact.");
  return a;
}
export function decodeState(state: string) {
  if (state.length > 4096 || !/^[A-Za-z0-9_-]+$/.test(state))
    throw Error("Invalid or oversized share state.");
  return parseArtifact(
    new TextDecoder("utf-8", { fatal: true }).decode(
      Uint8Array.from(atob(state.replace(/-/g, "+").replace(/_/g, "/")), (c) =>
        c.charCodeAt(0),
      ),
    ),
  );
}
export function saveFile(content: Blob, name: string) {
  const url = URL.createObjectURL(content);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}
export async function exportResult(r: Result) {
  const response = await fetch("/api/v1/export", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      operation: r.operation,
      spec: r.normalized_spec,
      format: "csv",
    }),
    redirect: "error",
  });
  if (!response.ok) {
    const d = await response.json();
    throw Error(d.error.message);
  }
  const bytes = await response.arrayBuffer();
  const sha = Array.from(
    new Uint8Array(await crypto.subtle.digest("SHA-256", bytes)),
  )
    .map((x) => x.toString(16).padStart(2, "0"))
    .join("");
  if (
    response.headers.get("X-CSV-SHA256") !== sha ||
    response.headers.get("X-Analysis-Id") !== r.analysis_id ||
    response.headers.get("X-Snapshot-Id") !== r.snapshot_id ||
    response.headers.get("X-Contract-Version") !== r.contract_version ||
    response.headers.get("X-Metric-Version") !== r.metric_version ||
    Number(response.headers.get("Content-Length")) !== bytes.byteLength
  )
    throw Error("Export identity or checksum mismatch; nothing saved.");
  saveFile(
    new Blob([bytes], { type: "text/csv" }),
    "propmetrics-" + r.analysis_id + ".csv",
  );
  saveFile(
    new Blob([JSON.stringify(artifact(r, sha), null, 2)], {
      type: "application/json",
    }),
    "propmetrics-" + r.analysis_id + ".json",
  );
}
