// Zeichnet Aufenthalte (Kreise mit Namen) und Fahrten (Linien) eines Tages. Nachricht von der Oberfläche:
// { tiles, attribution, home: {lat, lon, zoom}, strip: [...], selected: index|null }
"use strict";
const map = L.map("map", { zoomControl: true, attributionControl: true });
let tileLayer = null;
let drawn = L.layerGroup().addTo(map);
const COLORS = ["#0f8a6a", "#2f6fed", "#7b3ff2", "#c2255c", "#0b7285", "#5c940d", "#9c36b5", "#1864ab"];

function placeColor(name) {
  if (!name) return "#7c8798";
  let h = 0;
  for (const ch of name.toLowerCase()) h = (h * 31 + ch.codePointAt(0)) >>> 0;
  return COLORS[h % COLORS.length];
}

function tooltip(text) {
  const node = document.createElement("span");   // Ortsnamen stammen auch aus Fremddaten: immer als Text
  node.textContent = text;
  return node;
}

function show(data) {
  if (!tileLayer || tileLayer._url !== data.tiles) {
    if (tileLayer) tileLayer.remove();
    tileLayer = L.tileLayer(data.tiles, { maxZoom: 19, attribution: data.attribution || "© OpenStreetMap" }).addTo(map);
  }
  drawn.clearLayers();
  const bounds = [];
  (data.strip || []).forEach((seg, i) => {
    const selected = data.selected === i;
    if (seg.kind === "trip" && Array.isArray(seg.path) && seg.path.length > 1) {
      L.polyline(seg.path, { color: "#e8890c", weight: selected ? 6 : 4, opacity: 0.9 })
        .bindTooltip(tooltip(`${seg.label} ${seg.route || ""}`.trim())).addTo(drawn);
      bounds.push(...seg.path);
    } else if (seg.kind === "stay" && typeof seg.lat === "number") {
      const marker = L.circleMarker([seg.lat, seg.lon], {
        radius: selected ? 11 : 8, color: "#fff", weight: 2, fillColor: placeColor(seg.name), fillOpacity: 1,
      }).addTo(drawn);
      marker.bindTooltip(tooltip(`${seg.label} · ${seg.start_label}–${seg.end_label}`),
        { permanent: selected, direction: "top", className: "place-label", offset: [0, -8] });
      bounds.push([seg.lat, seg.lon]);
    }
  });
  if (bounds.length) map.fitBounds(bounds, { padding: [40, 40], maxZoom: 16 });
  else map.setView([data.home.lat, data.home.lon], data.home.zoom || 6);
}

window.chrome.webview.addEventListener("message", (e) => show(e.data));
window.chrome.webview.postMessage("bereit");
