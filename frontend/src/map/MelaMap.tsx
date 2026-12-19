import { Component, useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { DoorOpen, LifeBuoy } from "lucide-react";
import { Map, MapControls, MapMarker, MapRoute, MarkerContent, MarkerLabel, MarkerPopup, type MapRef } from "@/components/ui/map";
import { config } from "../config";
import { CHECKPOINTS } from "../routes";
import { DESKS, GATES, HOTSPOTS, ZONES, type LatLng } from "../zones";
import { DrawnMap } from "./DrawnMap";
import { GATE_COLOR, type MapLayers } from "./types";

/** Amazon Location (Maps API v2) style when a key is configured; otherwise mapcn's default CARTO tiles. */
function amazonStyle(): string | null {
  if (!config.mapApiKey) return null;
  return `https://maps.geo.${config.region}.amazonaws.com/v2/styles/${encodeURIComponent(config.mapStyle)}/descriptor?key=${encodeURIComponent(config.mapApiKey)}`;
}

const ALL: LatLng[] = [...Object.values(ZONES), ...Object.values(HOTSPOTS), ...Object.values(GATES), ...Object.values(DESKS)];
const BOUNDS: [[number, number], [number, number]] = [
  [Math.min(...ALL.map((p) => p.lng)), Math.min(...ALL.map((p) => p.lat))],
  [Math.max(...ALL.map((p) => p.lng)), Math.max(...ALL.map((p) => p.lat))],
];
const STATUS_LABEL = { open: "Open", crowded: "Crowded", closed: "Closed" };

class Fallback extends Component<{ children: ReactNode; fallback: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  render() { return this.state.failed ? this.props.fallback : this.props.children; }
}

/**
 * The mela map (mapcn on MapLibre). Places come from zones.json; layers add live data.
 * Falls back to the drawn map when offline, when WebGL is missing or the basemap fails.
 */
export type PlaceExtra = (placeId: string) => ReactNode;

export function MelaMap({ layers, height = 380, placeExtra }: { layers: MapLayers; height?: number; placeExtra?: PlaceExtra }) {
  const [simple, setSimple] = useState(!navigator.onLine);
  const [why, setWhy] = useState<string | null>(null);
  const drawn = <DrawnMap layers={layers} />;
  return (
    <div className="mela-map">
      <div className="seg map-switch">
        <button className={!simple ? "on" : ""} onClick={() => { setWhy(null); setSimple(false); }}>Map</button>
        <button className={simple ? "on" : ""} onClick={() => setSimple(true)}>Simple (offline)</button>
      </div>
      {why && <p className="muted">Map unavailable ({why}); showing the simple map.</p>}
      {simple ? drawn : (
        <Fallback fallback={drawn}>
          <LiveMap layers={layers} height={height} placeExtra={placeExtra} onFail={(w) => { setWhy(w); setSimple(true); }} />
        </Fallback>
      )}
    </div>
  );
}

/**
 * "Where am I" dot. Position comes from this phone's GPS only after the person taps the locate
 * button; it is drawn here and never sent anywhere. Keeps following while the map is open.
 */
function useMyDot() {
  const [me, setMe] = useState<{ longitude: number; latitude: number } | null>(null);
  const watch = useRef<number | null>(null);
  const onLocate = useCallback((c: { longitude: number; latitude: number }) => {
    setMe(c);
    if (watch.current === null && navigator.geolocation) {
      watch.current = navigator.geolocation.watchPosition(
        (p) => setMe({ longitude: p.coords.longitude, latitude: p.coords.latitude }),
        () => undefined, { enableHighAccuracy: true, maximumAge: 10000 });
    }
  }, []);
  useEffect(() => () => { if (watch.current !== null) navigator.geolocation.clearWatch(watch.current); }, []);
  return { me, onLocate };
}

function LiveMap({ layers, height, onFail, placeExtra }: { layers: MapLayers; height: number; onFail: (why: string) => void; placeExtra?: PlaceExtra }) {
  const ref = useRef<MapRef>(null);
  const { me, onLocate } = useMyDot();
  const aws = amazonStyle();
  const styles = useMemo(() => (aws ? { light: aws, dark: aws } : undefined), [aws]);

  useEffect(() => {
    const m = ref.current;
    if (!m) return;
    let loaded = false;
    const onLoad = () => { loaded = true; };
    const onError = (e: { error?: { message?: string } }) => { if (!loaded) onFail(e.error?.message ?? "could not load the basemap"); };
    m.on("load", onLoad);
    m.on("error", onError);
    return () => { m.off("load", onLoad); m.off("error", onError); };
  });

  const searching = layers.searching ?? {};
  const everywhere = (searching.ALL ?? 0) > 0;
  const line = layers.route ?? null;
  const lineKey = line ? line.map((p) => p.join(",")).join(";") : "";
  useEffect(() => {          // zoom to the route when one is shown (retry until the map exists)
    if (!line || line.length < 2) return;
    const lngs = line.map((p) => p[0]), lats = line.map((p) => p[1]);
    let tries = 0, timer: ReturnType<typeof setTimeout> | undefined;
    const go = () => {
      const m = ref.current;
      if (!m) { if (tries++ < 20) timer = setTimeout(go, 250); return; }
      m.fitBounds([[Math.min(...lngs), Math.min(...lats)], [Math.max(...lngs), Math.max(...lats)]], { padding: 60, maxZoom: 17, duration: 600 });
    };
    go();
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [lineKey]);

  return (
    <div className="map-box" style={{ height }}>
      <Map ref={ref} theme="light" styles={styles} bounds={BOUNDS} fitBoundsOptions={{ padding: 48 }} maxZoom={18}>
        <MapControls position="bottom-right" showZoom showFullscreen showLocate onLocate={onLocate} />
        {me && (
          <MapMarker longitude={me.longitude} latitude={me.latitude}>
            <MarkerContent>
              <div className="relative flex size-5 items-center justify-center">
                <span className="absolute inline-flex size-5 animate-ping rounded-full bg-blue-500/50" />
                <span className="relative size-3.5 rounded-full border-2 border-white bg-blue-600 shadow" />
              </div>
            </MarkerContent>
            <MarkerPopup anchor="bottom"><p className="text-sm">You are here (shown on this phone only, not sent)</p></MarkerPopup>
          </MapMarker>
        )}
        {line && line.length > 1 && (
          <MapRoute key={line.map((p) => p.join(",")).join(";")} id="exit-route" coordinates={line}
            color="#1d4ed8" width={5} opacity={0.9} interactive={false} />
        )}
        {Object.entries(layers.checkpoints ?? {}).filter(([id]) => CHECKPOINTS[id]).map(([id, st]) => {
          const c = CHECKPOINTS[id], blocked = st === "blocked";
          return (
            <MapMarker key={`c-${id}-${blocked}`} longitude={c.lng} latitude={c.lat}>
              <MarkerContent>
                <div className={blocked ? "rounded-md bg-red-700 px-1.5 py-0.5 text-[11px] font-bold text-white shadow"
                  : "size-3 rounded-full border-2 border-stone-500 bg-white"}>{blocked ? "🚧 blocked" : ""}</div>
              </MarkerContent>
              <MarkerPopup anchor="bottom">
                <p className="font-semibold">{c.name}</p>
                <p className={`text-sm ${blocked ? "text-red-700" : ""}`}>{blocked ? "Blocked by the control room: routes go round it" : "Crossing: open"}</p>
              </MarkerPopup>
            </MapMarker>
          );
        })}

        {Object.entries(GATES).map(([id, g]) => {
          const st = layers.gates?.[id] ?? "open", hl = layers.highlightGate === id;
          return (
            <MapMarker key={`g-${id}-${st}-${hl}`} longitude={g.lng} latitude={g.lat}>
              <MarkerContent>
                <div className={`flex items-center gap-1 rounded-md px-2 py-1 text-xs font-bold text-white shadow-md ${hl ? "ring-4 ring-black/80" : ""}`}
                  style={{ background: GATE_COLOR[st] }}>
                  <DoorOpen className="size-3.5" /> {id}
                </div>
                <MarkerLabel position="top" className="text-[11px] font-semibold">{st === "open" ? g.name : `${g.name} · ${STATUS_LABEL[st]}`}</MarkerLabel>
              </MarkerContent>
              <MarkerPopup anchor="bottom">
                <p className="font-semibold">{g.name}</p>
                <p className="text-sm" style={{ color: GATE_COLOR[st] }}>{STATUS_LABEL[st]}</p>
              </MarkerPopup>
            </MapMarker>
          );
        })}

        {Object.entries(ZONES).map(([id, z]) => {
          const c = layers.counts?.[id], n = searching[id] ?? 0;
          const hot = n > 0 || everywhere, here = layers.highlightZone === id || layers.me === id;
          return (
            <MapMarker key={`z-${id}-${c}-${n}-${here}-${everywhere}`} longitude={z.lng} latitude={z.lat}>
              <MarkerContent>
                <div className={`relative flex size-9 items-center justify-center rounded-full border-2 text-xs font-bold shadow-md
                  ${hot ? "border-red-600 bg-red-50 text-red-800" : "border-stone-500 bg-white text-stone-900"} ${here ? "ring-4 ring-black/80" : ""}`}>
                  {id}
                  {n > 0 && <span className="absolute -top-1.5 -right-1.5 rounded-full bg-red-600 px-1.5 text-[10px] text-white">{n}</span>}
                </div>
                {c !== undefined && (
                  <MarkerLabel position="bottom" className={`text-[11px] font-semibold ${c === 0 ? "text-red-700" : ""}`}>{c} on duty</MarkerLabel>
                )}
              </MarkerContent>
              <MarkerPopup anchor="bottom">
                <p className="font-semibold">{z.name}</p>
                {c !== undefined && <p className="text-sm">{c} volunteer{c === 1 ? "" : "s"} checked in</p>}
                {hot && <p className="text-sm text-red-700">Open search reaches this zone</p>}
                <p className="text-sm text-stone-600">Exit: {GATES[z.exit]?.name}, ~{z.exit_walk_min} min</p>
                {placeExtra?.(id)}
              </MarkerPopup>
            </MapMarker>
          );
        })}

        {layers.showHotspots !== false && Object.entries(HOTSPOTS).map(([id, h]) => {
          const c = layers.counts?.[id], me = layers.me === id;
          return (
            <MapMarker key={`h-${id}-${c}-${me}`} longitude={h.lng} latitude={h.lat}>
              <MarkerContent>
                <div className={`flex size-6 rotate-45 items-center justify-center rounded-[4px] shadow ${c === 0 ? "bg-red-600" : "bg-blue-800"} ${me ? "ring-4 ring-black/80" : ""}`}>
                  <span className="-rotate-45 text-[10px] font-bold text-white">{c ?? ""}</span>
                </div>
              </MarkerContent>
              <MarkerPopup anchor="bottom">
                <p className="font-semibold">{h.name}</p>
                {c !== undefined && <p className={`text-sm ${c === 0 ? "text-red-700" : ""}`}>{c === 0 ? "Nobody here" : `${c} checked in`}</p>}
                {placeExtra?.(id)}
              </MarkerPopup>
            </MapMarker>
          );
        })}

        {layers.showDesks !== false && Object.entries(DESKS).map(([id, d]) => (
          <MapMarker key={`d-${id}`} longitude={d.lng} latitude={d.lat}>
            <MarkerContent>
              <div className="flex size-7 items-center justify-center rounded-md border-2 border-green-700 bg-white text-green-700 shadow">
                <LifeBuoy className="size-4" />
              </div>
            </MarkerContent>
            <MarkerPopup anchor="bottom">
              <p className="font-semibold">{d.name}</p>
              <p className="text-sm">Lost someone or found someone? Come here.</p>
            </MarkerPopup>
          </MapMarker>
        ))}
      </Map>
    </div>
  );
}
