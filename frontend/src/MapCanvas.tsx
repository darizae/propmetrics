import { useEffect, useRef, useState } from "react";
import { Alert, Button } from "@darizae/marisma";
import maplibregl from "maplibre-gl";
import type { GeoJSONSource } from "maplibre-gl";
import type { FeatureCollection, Geometry } from "geojson";
import type { S } from "./api";
import "maplibre-gl/dist/maplibre-gl.css";
const key = (r: S["ZoneRecord"]) =>
  r.release_id + ":" + r.reference_date + ":" + r.source_zone_id;
const bands = [
  { limit: 250, color: "#d9eee8", label: "Below 250" },
  { limit: 500, color: "#94c7b9", label: "250–499.99" },
  { limit: 1000, color: "#4b9b8a", label: "500–999.99" },
  { limit: 2000, color: "#237267", label: "1,000–1,999.99" },
  { limit: Infinity, color: "#17443f", label: "2,000 or more" },
];
export default function MapCanvas({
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
