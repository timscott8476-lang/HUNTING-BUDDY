import datetime
import json
import math
import os
import re
from pathlib import Path
from typing import Annotated, Any, Dict, List, Optional
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
import psutil
import requests

import astronomy_calc
from mobile_api import router as mobile_router
from weather_provider import fetch_accuweather, lookup_accuweather_location

app = FastAPI(
    title="HUNTING BUDDY PLANNER API",
    description="REST API for the Hunting Buddy Planner, including weather, maps, property-group mobile data, and field records.",
    version="2.0.0",
)

# Enable CORS for desktop and web clients
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(mobile_router)

# Weather and Gemini AI configuration
ACCUWEATHER_API_KEY = os.getenv("ACCUWEATHER_API_KEY", "")
WEATHER_API_KEY = os.getenv("WEATHER_API_KEY", "")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")

BASE_DIR = Path(__file__).resolve().parent
BOUNDARIES_FILE = BASE_DIR / "property_boundaries.json"
MARKERS_FILE = BASE_DIR / "saved_markers.json"
GEMINI_CONFIG_FILE = BASE_DIR / "gemini_config.json"

_zip_coord_cache: Dict[str, Dict[str, Any]] = {
    "40202": {"lat": 38.2507, "lon": -85.7476, "city": "Louisville"}
}

# In-memory storage for to-do items
todos_db: List[dict] = [
    {"id": 1, "task": "Check wind direction & stand location", "completed": False},
    {"id": 2, "task": "Verify legal shooting light & moon transit", "completed": False},
]


# ================= DATA MODELS =================

class TodoCreate(BaseModel):
    task: str = Field(..., min_length=1, description="Task description")


class TodoItem(BaseModel):
    id: int
    task: str
    completed: bool = False


class BoundaryCreate(BaseModel):
    name: str = Field(..., min_length=1, description="Property / parcel name")
    coordinates: List[List[float]] = Field(..., min_length=3, description="List of [lat, lon] points")
    color: str = Field(default="#ff9800", description="Hex boundary color")
    notes: str = Field(default="", description="Optional hunting stand or property notes")


class BoundaryItem(BaseModel):
    id: int
    name: str
    coordinates: List[List[float]]
    acres: float
    color: str
    notes: str = ""


class MarkerCreate(BaseModel):
    name: str = Field(..., min_length=1, description="Marker name (e.g. Oak Ridge Stand)")
    lat: float = Field(..., description="Latitude")
    lon: float = Field(..., description="Longitude")
    category: str = Field(default="Tree Stand", description="Marker category")
    notes: str = Field(default="", description="Optional marker notes")


class MarkerItem(BaseModel):
    id: int
    name: str
    lat: float
    lon: float
    category: str = "Tree Stand"
    notes: str = ""
    created_at: str = ""


class AIChatRequest(BaseModel):
    prompt: str = Field(..., min_length=1, description="User prompt or question")
    zip_code: Optional[str] = Field(default="40202", description="Current hunting area ZIP code for context")
    api_key: Optional[str] = Field(default=None, description="Optional Gemini API key override")
    model: Optional[str] = Field(default=None, description="Optional Gemini model override")


class AIChatResponse(BaseModel):
    prompt: str
    response: str
    engine: str = "gemini"
    timestamp: str


class GeminiConfigRequest(BaseModel):
    api_key: str = Field(..., min_length=1, description="Google Gemini API key")
    model: str = Field(default="gemini-2.5-flash", description="Gemini model name")


def deg_to_cardinal(deg: float) -> str:
    """Converts wind degrees to a cardinal compass direction."""
    directions = [
        "N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
        "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"
    ]
    ix = int((deg + 11.25) / 22.5)
    return directions[ix % 16]


def classify_pressure(pressure_inhg: float) -> str:
    """Classifies barometric pressure in inHg for hunting/weather context."""
    if pressure_inhg >= 30.20:
        return "High (Clear / Prime Deer Movement)"
    if pressure_inhg >= 29.80:
        return "Normal / Steady"
    return "Low (Storm / Front Approaching)"


def polygon_area_acres(coords: List[List[float]]) -> float:
    """Approximates polygon area in acres from [lat, lon] vertices using spherical excess / equirectangular projection."""
    if len(coords) < 3:
        return 0.0
    lat_avg = sum(p[0] for p in coords) / len(coords)
    meters_per_deg_lat = 111132.92 - 559.82 * math.cos(2 * math.radians(lat_avg))
    meters_per_deg_lon = 111412.84 * math.cos(math.radians(lat_avg))

    pts = [(p[1] * meters_per_deg_lon, p[0] * meters_per_deg_lat) for p in coords]
    area_sq_m = 0.0
    for i in range(len(pts)):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % len(pts)]
        area_sq_m += (x1 * y2) - (x2 * y1)
    area_sq_m = abs(area_sq_m) * 0.5
    return round(area_sq_m / 4046.8564224, 2)


def load_boundaries() -> List[dict]:
    """Loads persisted property boundaries from JSON file."""
    if BOUNDARIES_FILE.exists():
        try:
            data = json.loads(BOUNDARIES_FILE.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data
        except Exception:
            pass
    # Seed with a sample boundary near default coordinates so users can see it immediately
    sample_coords = [
        [38.2545, -85.7520],
        [38.2545, -85.7440],
        [38.2485, -85.7440],
        [38.2485, -85.7520],
    ]
    default_boundaries = [
        {
            "id": 1,
            "name": "Sample Timber Parcel",
            "coordinates": sample_coords,
            "acres": polygon_area_acres(sample_coords),
            "color": "#ff9800",
            "notes": "Sample property boundary - replace or draw your own parcel.",
        }
    ]
    save_boundaries(default_boundaries)
    return default_boundaries


def save_boundaries(items: List[dict]) -> None:
    """Persists property boundaries to JSON file."""
    BOUNDARIES_FILE.write_text(json.dumps(items, indent=2), encoding="utf-8")


def load_markers() -> List[dict]:
    """Loads persisted hunting markers from JSON file."""
    if MARKERS_FILE.exists():
        try:
            data = json.loads(MARKERS_FILE.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data
        except Exception:
            pass
    default_markers = [
        {
            "id": 1,
            "name": "Oak Ridge Stand",
            "lat": 38.2520,
            "lon": -85.7480,
            "category": "Tree Stand",
            "notes": "Sample stand overlooking oak ridge.",
            "created_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        }
    ]
    save_markers(default_markers)
    return default_markers


def save_markers(items: List[dict]) -> None:
    """Persists hunting markers to JSON file."""
    MARKERS_FILE.write_text(json.dumps(items, indent=2), encoding="utf-8")


def get_gemini_settings() -> Dict[str, str]:
    """Returns configured Gemini API key and model from env or local config file."""
    key = GEMINI_API_KEY or ""
    model = GEMINI_MODEL
    if GEMINI_CONFIG_FILE.exists():
        try:
            cfg = json.loads(GEMINI_CONFIG_FILE.read_text(encoding="utf-8"))
            if not key and cfg.get("api_key"):
                key = str(cfg["api_key"]).strip()
            if cfg.get("model"):
                model = str(cfg["model"]).strip()
        except Exception:
            pass
    return {"api_key": key, "model": model}


def save_gemini_settings(api_key: str, model: str) -> None:
    """Saves Gemini API key and model locally."""
    GEMINI_CONFIG_FILE.write_text(
        json.dumps({"api_key": api_key.strip(), "model": model.strip()}, indent=2),
        encoding="utf-8",
    )


def resolve_zip_coords(zip_code: str, api_key: Optional[str] = None) -> Dict[str, Any]:
    """Resolves a US ZIP code to latitude, longitude, and city name."""
    z = zip_code.strip()
    if ACCUWEATHER_API_KEY:
        try:
            location = lookup_accuweather_location(z, ACCUWEATHER_API_KEY)
            geo = location.get("GeoPosition", {})
            if geo.get("Latitude") is not None and geo.get("Longitude") is not None:
                info = {
                    "lat": geo["Latitude"],
                    "lon": geo["Longitude"],
                    "city": location.get("LocalizedName", z),
                }
                _zip_coord_cache[z] = info
                return info
        except RuntimeError:
            pass
    if z in _zip_coord_cache:
        return _zip_coord_cache[z]
    key = api_key or WEATHER_API_KEY
    if key and key != "YOUR_OPENWEATHERMAP_API_KEY":
        try:
            geo_url = f"http://api.openweathermap.org/geo/1.0/zip?zip={z},US&appid={key}"
            res = requests.get(geo_url, timeout=4)
            if res.status_code == 200:
                g = res.json()
                info = {"lat": g["lat"], "lon": g["lon"], "city": g.get("name", z)}
                _zip_coord_cache[z] = info
                return info
        except Exception:
            pass
    return {"lat": 38.2507, "lon": -85.7476, "city": f"ZIP {z}"}


# ================= ROOT & GENERAL ENDPOINTS =================

@app.get("/")
def read_root():
    """Root endpoint welcoming users to the Hunting Buddy Planner API."""
    return {
        "message": "🦌 Welcome to the HUNTING BUDDY PLANNER API",
        "docs_url": "/docs",
        "endpoints": [
            "/hello/{name}",
            "/clock",
            "/weather",
            "/astronomy",
            "/boundaries",
            "/markers",
            "/map",
            "/app",
            "/mobile/groups",
            "/system/stats",
            "/todos",
            "/ai/chat",
            "/ai/config"
        ]
    }


@app.get("/hello/{name}")
def say_hello(name: str):
    """Greeting endpoint."""
    return {"message": f"Hello {name}"}


# ================= MODULE 1: CLOCK & DATE =================

@app.get("/clock")
def get_current_time():
    """Returns the current server date and time."""
    now = datetime.datetime.now()
    return {
        "timestamp": now.isoformat(),
        "formatted": now.strftime("%A, %B %d, %Y | %I:%M:%S %p"),
        "date": now.strftime("%Y-%m-%d"),
        "time": now.strftime("%H:%M:%S")
    }


# ================= MODULE 2: WEATHER, WIND & BAROMETRIC PRESSURE =================

@app.get("/weather")
def get_weather(
    zip_code: Annotated[str, Query(description="5-digit US ZIP code, e.g., '40202'")] = "40202",
    api_key: Annotated[Optional[str], Query(description="Optional AccuWeather API key override")] = None
):
    """Fetches real-time weather, temperature, wind speed/direction, and barometric pressure for a US ZIP code."""
    accuweather_key = api_key or ACCUWEATHER_API_KEY
    if accuweather_key:
        try:
            return fetch_accuweather(zip_code, accuweather_key)
        except RuntimeError as exc:
            raise HTTPException(status_code=502, detail=str(exc))

    key = WEATHER_API_KEY
    if not key:
        demo_inhg = 30.18
        return {
            "zip_code": zip_code,
            "status": "demo_mode",
            "message": "Set ACCUWEATHER_API_KEY for AccuWeather or WEATHER_API_KEY for OpenWeatherMap live weather.",
            "lat": 38.2507,
            "lon": -85.7476,
            "demo_data": {
                "temperature": 48.5,
                "feels_like": 45.0,
                "temp_units": "°F",
                "condition": "Clear Sky",
                "wind_speed_mph": 6.5,
                "wind_direction": "NNW",
                "wind_degrees": 330,
                "pressure_hpa": 1022,
                "pressure_inhg": demo_inhg,
                "pressure_status": classify_pressure(demo_inhg),
                "humidity": 68,
            }
        }

    url = f"https://api.openweathermap.org/data/2.5/weather?zip={zip_code},us&units=imperial&appid={key}"
    try:
        response = requests.get(url, timeout=5)
        data = response.json()
    except requests.RequestException as exc:
        raise HTTPException(status_code=502, detail=f"Failed to connect to weather service: {exc}")

    if response.status_code != 200:
        error_msg = data.get("message", "Could not fetch weather data")
        raise HTTPException(status_code=response.status_code, detail=error_msg)

    coord = data.get("coord", {})
    lat = coord.get("lat")
    lon = coord.get("lon")
    if lat is not None and lon is not None:
        _zip_coord_cache[zip_code.strip()] = {
            "lat": lat,
            "lon": lon,
            "city": data.get("name", zip_code),
        }

    wind = data.get("wind", {})
    wind_deg = wind.get("deg", 0)
    main_block = data.get("main", {})
    pressure_hpa = main_block.get("pressure", 1013)
    pressure_inhg = round(pressure_hpa * 0.02953, 2)
    visibility_m = data.get("visibility")
    visibility_miles = round(visibility_m / 1609.34, 1) if visibility_m is not None else None

    tomorrow_temp = None
    tomorrow_condition = None
    if lat is not None and lon is not None:
        try:
            fc_url = f"https://api.openweathermap.org/data/2.5/forecast?lat={lat}&lon={lon}&units=imperial&appid={key}"
            fc_res = requests.get(fc_url, timeout=4)
            if fc_res.status_code == 200:
                fc_list = fc_res.json().get("list", [])
                if len(fc_list) > 8:
                    tomorrow_temp = fc_list[8]["main"]["temp"]
                    tomorrow_condition = fc_list[8]["weather"][0]["description"].capitalize()
        except Exception:
            pass

    return {
        "source": "OpenWeatherMap",
        "zip_code": zip_code,
        "city": data.get("name"),
        "lat": lat,
        "lon": lon,
        "temperature": main_block.get("temp"),
        "feels_like": main_block.get("feels_like"),
        "temp_min": main_block.get("temp_min"),
        "temp_max": main_block.get("temp_max"),
        "temp_units": "°F",
        "condition": data["weather"][0]["description"].capitalize(),
        "wind_speed_mph": wind.get("speed"),
        "wind_gust_mph": wind.get("gust"),
        "wind_degrees": wind_deg,
        "wind_direction": deg_to_cardinal(wind_deg),
        "pressure_hpa": pressure_hpa,
        "pressure_inhg": pressure_inhg,
        "pressure_status": classify_pressure(pressure_inhg),
        "humidity": main_block.get("humidity"),
        "visibility_miles": visibility_miles,
        "tomorrow_temp": tomorrow_temp,
        "tomorrow_condition": tomorrow_condition,
        "raw": data
    }


# ================= MODULE 3: ASTRONOMY (SUN & MOON TRANSITS + PHASE) =================

@app.get("/astronomy")
def get_astronomy_outlook(
    zip_code: Annotated[Optional[str], Query(description="Optional 5-digit US ZIP code")] = None,
    lat: Annotated[Optional[float], Query(description="Optional latitude")] = None,
    lon: Annotated[Optional[float], Query(description="Optional longitude")] = None,
    date: Annotated[Optional[str], Query(description="Optional date (YYYY-MM-DD)")] = None,
):
    """Returns sun transits (civil dawn, sunrise, solar noon/transit, sunset, civil dusk) and moon transits & phase."""
    city_label = "Default Location"
    if lat is None or lon is None:
        resolved = resolve_zip_coords(zip_code or "40202")
        lat = resolved["lat"]
        lon = resolved["lon"]
        city_label = resolved["city"]
    else:
        city_label = f"{lat:.4f}, {lon:.4f}"

    target_date = None
    if date:
        try:
            target_date = datetime.date.fromisoformat(date)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD.")

    astro = astronomy_calc.compute_astronomy(lat=lat, lon=lon, target_date=target_date)
    astro["location"] = city_label
    if zip_code:
        astro["zip_code"] = zip_code
    return {
        "status": "success",
        "data": astro
    }


# ================= MODULE 3B: PROPERTY BOUNDARIES & INTERACTIVE MAP =================

@app.get("/boundaries", response_model=List[BoundaryItem])
def get_boundaries():
    """Lists all saved hunting property boundaries."""
    return load_boundaries()


@app.post("/boundaries", response_model=BoundaryItem, status_code=201)
def create_boundary(boundary: BoundaryCreate):
    """Creates and saves a property boundary polygon with calculated acreage."""
    items = load_boundaries()
    next_id = max([b.get("id", 0) for b in items], default=0) + 1
    new_item = {
        "id": next_id,
        "name": boundary.name.strip(),
        "coordinates": boundary.coordinates,
        "acres": polygon_area_acres(boundary.coordinates),
        "color": boundary.color,
        "notes": boundary.notes.strip(),
    }
    items.append(new_item)
    save_boundaries(items)
    return new_item


@app.delete("/boundaries/{boundary_id}")
def delete_boundary(boundary_id: int):
    """Deletes a property boundary by ID."""
    items = load_boundaries()
    for idx, item in enumerate(items):
        if item.get("id") == boundary_id:
            removed = items.pop(idx)
            save_boundaries(items)
            return {"message": "Property boundary deleted", "item": removed}
    raise HTTPException(status_code=404, detail="Property boundary not found")


# ================= MODULE 3C: SAVED HUNTING MARKERS =================

@app.get("/markers", response_model=List[MarkerItem])
def get_markers():
    """Lists all saved hunting markers."""
    return load_markers()


@app.post("/markers", response_model=MarkerItem, status_code=201)
def create_marker(marker: MarkerCreate):
    """Creates and persists a hunting marker for map recall."""
    items = load_markers()
    next_id = max([m.get("id", 0) for m in items], default=0) + 1
    new_item = {
        "id": next_id,
        "name": marker.name.strip(),
        "lat": round(float(marker.lat), 6),
        "lon": round(float(marker.lon), 6),
        "category": marker.category.strip() or "Tree Stand",
        "notes": marker.notes.strip(),
        "created_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
    }
    items.append(new_item)
    save_markers(items)
    return new_item


@app.delete("/markers/{marker_id}")
def delete_marker(marker_id: int):
    """Deletes a saved hunting marker by ID."""
    items = load_markers()
    for idx, item in enumerate(items):
        if item.get("id") == marker_id:
            removed = items.pop(idx)
            save_markers(items)
            return {"message": "Marker deleted", "item": removed}
    raise HTTPException(status_code=404, detail="Marker not found")


@app.get("/map", response_class=HTMLResponse)
def get_interactive_map(
    lat: float = 38.2507,
    lon: float = -85.7476,
    zoom: int = 14,
):
    """Serves an interactive Leaflet.js map with Google Maps, Satellite, Topographic, Weather Radar, Property Boundaries, and Saved Markers."""
    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>HUNTING BUDDY PLANNER - Interactive Map</title>
  <link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css" />
  <link rel="stylesheet" href="https://unpkg.com/leaflet-draw@1.0.4/dist/leaflet.draw.css" />
  <style>
    html, body, #map {{ height: 100%; margin: 0; padding: 0; font-family: system-ui, sans-serif; }}
    .hud-banner {{
      position: absolute; top: 10px; left: 55px; z-index: 1000;
      background: rgba(52, 58, 22, 0.92); color: #ffffff;
      padding: 8px 14px; border-radius: 8px; border: 1px solid #000000;
      box-shadow: 0 2px 10px rgba(0,0,0,0.45); font-size: 13px;
    }}
    .hud-banner strong {{ color: #e4ead0; }}
  </style>
</head>
<body>
  <div class="hud-banner">
    <strong>HUNTING BUDDY PLANNER</strong> &mdash; Google Maps / Satellite / Topographic / Weather + Property Boundaries &amp; Saved Markers
  </div>
  <div id="map"></div>
  <script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
  <script src="https://unpkg.com/leaflet-draw@1.0.4/dist/leaflet.draw.js"></script>
  <script>
    const map = L.map('map').setView([{lat}, {lon}], {zoom});

    const googleMaps = L.tileLayer('https://mt0.google.com/vt/lyrs=m&hl=en&x={{x}}&y={{y}}&z={{z}}', {{
      maxZoom: 20, attribution: 'Google Maps'
    }});
    const googleHybrid = L.tileLayer('https://mt0.google.com/vt/lyrs=y&hl=en&x={{x}}&y={{y}}&z={{z}}', {{
      maxZoom: 20, attribution: 'Google Hybrid'
    }});
    const googleSatellite = L.tileLayer('https://mt0.google.com/vt/lyrs=s&hl=en&x={{x}}&y={{y}}&z={{z}}', {{
      maxZoom: 20, attribution: 'Google Satellite'
    }});
    const usgsTopo = L.tileLayer('https://basemap.nationalmap.gov/arcgis/rest/services/USGSTopo/MapServer/tile/{{z}}/{{y}}/{{x}}', {{
      maxZoom: 16, attribution: 'USGS Topographic'
    }});
    const openTopo = L.tileLayer('https://{{s}}.tile.opentopomap.org/{{z}}/{{x}}/{{y}}.png', {{
      maxZoom: 17, attribution: 'OpenTopoMap'
    }});

    googleHybrid.addTo(map);

    const owmPrecip = L.tileLayer('https://tile.openweathermap.org/map/precipitation_new/{{z}}/{{x}}/{{y}}.png?appid={WEATHER_API_KEY}', {{
      maxZoom: 18, opacity: 0.65, attribution: 'OpenWeatherMap Precip'
    }});
    const owmWind = L.tileLayer('https://tile.openweathermap.org/map/wind_new/{{z}}/{{x}}/{{y}}.png?appid={WEATHER_API_KEY}', {{
      maxZoom: 18, opacity: 0.55, attribution: 'OpenWeatherMap Wind'
    }});
    const owmClouds = L.tileLayer('https://tile.openweathermap.org/map/clouds_new/{{z}}/{{x}}/{{y}}.png?appid={WEATHER_API_KEY}', {{
      maxZoom: 18, opacity: 0.55, attribution: 'OpenWeatherMap Clouds'
    }});

    const boundariesGroup = new L.FeatureGroup().addTo(map);
    const markersGroup = new L.FeatureGroup().addTo(map);

    const baseLayers = {{
      "Google Hybrid (Maps + Satellite)": googleHybrid,
      "Google Maps (Road)": googleMaps,
      "Satellite": googleSatellite,
      "Topographic (USGS Topo)": usgsTopo,
      "Topographic (OpenTopoMap)": openTopo
    }};
    const overlays = {{
      "Property Boundaries": boundariesGroup,
      "Saved Markers": markersGroup,
      "Weather: Precipitation Radar": owmPrecip,
      "Weather: Wind Overlay": owmWind,
      "Weather: Cloud Cover": owmClouds
    }};
    L.control.layers(baseLayers, overlays, {{ collapsed: false }}).addTo(map);

    // Load saved property boundaries from FastAPI
    fetch('/boundaries')
      .then(r => r.json())
      .then(list => {{
        list.forEach(b => {{
          const poly = L.polygon(b.coordinates, {{
            color: b.color || '#ff9800', weight: 3, fillOpacity: 0.12
          }}).bindPopup(`<b>${{b.name}}</b><br/>Area: ${{b.acres}} acres<br/>${{b.notes || ''}}`);
          boundariesGroup.addLayer(poly);
        }});
      }});

    // Load saved hunting markers from FastAPI
    fetch('/markers')
      .then(r => r.json())
      .then(list => {{
        list.forEach(m => {{
          const mk = L.marker([m.lat, m.lon])
            .bindPopup(`<b>[${{m.category}}] ${{m.name}}</b><br/>${{m.lat}}, ${{m.lon}}<br/>${{m.notes || ''}}`);
          markersGroup.addLayer(mk);
        }});
      }});

    // Enable drawing new property boundaries or markers directly on the map
    const drawControl = new L.Control.Draw({{
      draw: {{ polygon: true, polyline: false, rectangle: true, circle: false, marker: true, circlemarker: false }},
      edit: {{ featureGroup: boundariesGroup, edit: false, remove: false }}
    }});
    map.addControl(drawControl);

    map.on(L.Draw.Event.CREATED, function (e) {{
      const layer = e.layer;
      if (e.layerType === 'marker') {{
        const ll = layer.getLatLng();
        const name = prompt("Enter Marker Name:", "Tree Stand");
        if (!name) return;
        fetch('/markers', {{
          method: 'POST',
          headers: {{ 'Content-Type': 'application/json' }},
          body: JSON.stringify({{ name: name, lat: ll.lat, lon: ll.lng, category: 'Tree Stand' }})
        }}).then(r => r.json()).then(saved => {{
          layer.bindPopup(`<b>[${{saved.category}}] ${{saved.name}}</b>`);
          markersGroup.addLayer(layer);
        }});
        return;
      }}
      const latlngs = layer.getLatLngs()[0].map(ll => [ll.lat, ll.lng]);
      const name = prompt("Enter Property Boundary Name:", "Hunting Parcel");
      if (!name) return;
      fetch('/boundaries', {{
        method: 'POST',
        headers: {{ 'Content-Type': 'application/json' }},
        body: JSON.stringify({{ name: name, coordinates: latlngs, color: '#ff9800' }})
      }}).then(r => r.json()).then(saved => {{
        layer.bindPopup(`<b>${{saved.name}}</b><br/>Area: ${{saved.acres}} acres`);
        boundariesGroup.addLayer(layer);
      }});
    }});
  </script>
</body>
</html>"""
    return HTMLResponse(content=html)



# ================= MODULE 4: SYSTEM RESOURCE MONITOR =================

@app.get("/system/stats")
def get_system_stats():
    """Returns real-time CPU, RAM, and system resource metrics using psutil."""
    cpu_percent = psutil.cpu_percent(interval=0.1)
    virtual_mem = psutil.virtual_memory()
    disk_usage = psutil.disk_usage("/")

    return {
        "cpu": {
            "usage_percent": cpu_percent,
            "core_count": psutil.cpu_count(logical=True)
        },
        "ram": {
            "usage_percent": virtual_mem.percent,
            "total_gb": round(virtual_mem.total / (1024 ** 3), 2),
            "available_gb": round(virtual_mem.available / (1024 ** 3), 2),
            "used_gb": round(virtual_mem.used / (1024 ** 3), 2)
        },
        "disk": {
            "usage_percent": disk_usage.percent,
            "total_gb": round(disk_usage.total / (1024 ** 3), 2),
            "free_gb": round(disk_usage.free / (1024 ** 3), 2)
        }
    }


# ================= MODULE 5: TO-DO LIST =================

@app.get("/todos", response_model=List[TodoItem])
def get_todos():
    """Lists all current to-do items."""
    return todos_db


@app.post("/todos", response_model=TodoItem, status_code=201)
def add_todo(todo: TodoCreate):
    """Creates a new to-do task."""
    next_id = max([item["id"] for item in todos_db], default=0) + 1
    new_item = {"id": next_id, "task": todo.task.strip(), "completed": False}
    todos_db.append(new_item)
    return new_item


@app.delete("/todos/{todo_id}")
def delete_todo(todo_id: int):
    """Deletes a to-do item by its ID."""
    global todos_db
    for idx, item in enumerate(todos_db):
        if item["id"] == todo_id:
            removed = todos_db.pop(idx)
            return {"message": "To-do item deleted successfully", "item": removed}
    raise HTTPException(status_code=404, detail="To-do item not found")


# ================= MODULE 6: GEMINI AI BUDDY ASSISTANT =================

def build_hunting_context(zip_code: str = "40202") -> str:
    """Builds live hunting context (time, weather, transits, markers, boundaries) for Gemini."""
    now = datetime.datetime.now().strftime("%A, %B %d, %Y %I:%M:%S %p")
    parts = [f"Current Time: {now}", f"Area ZIP: {zip_code}"]
    try:
        w = get_weather(zip_code=zip_code)
        if w.get("status") == "demo_mode":
            d = w.get("demo_data", {})
            parts.append(
                f"Weather: {d.get('temperature')}°F, {d.get('condition')}, "
                f"Wind {d.get('wind_speed_mph')} mph {d.get('wind_direction')}, "
                f"Pressure {d.get('pressure_inhg')} inHg"
            )
        else:
            parts.append(
                f"Weather ({w.get('city')}): {w.get('temperature')}°F, {w.get('condition')}, "
                f"Wind {w.get('wind_speed_mph')} mph {w.get('wind_direction')} ({w.get('wind_degrees')}°), "
                f"Barometric Pressure {w.get('pressure_inhg')} inHg ({w.get('pressure_hpa')} hPa - {w.get('pressure_status')})"
            )
    except Exception:
        pass
    try:
        a = get_astronomy_outlook(zip_code=zip_code)["data"]
        s = a["sun_transits"]
        m = a["moon_transits"]
        p = a["moon_phase"]
        parts.append(
            f"Sun Transits: Civil Dawn {s['civil_dawn']}, Sunrise {s['sunrise']}, Solar Transit {s['solar_transit']}, "
            f"Sunset {s['sunset']}, Civil Dusk {s['civil_dusk']}"
        )
        parts.append(
            f"Moon Transits & Phase: {p['phase_name']} ({p['illumination_pct']}%), "
            f"Moonrise {m['moonrise']}, Overhead {m['moon_transit']}, Moonset {m['moonset']}, Underfoot {m['moon_underfoot']}"
        )
    except Exception:
        pass
    try:
        markers = load_markers()
        if markers:
            m_str = ", ".join([f"{m['name']} [{m['category']}] ({m['lat']}, {m['lon']})" for m in markers[:15]])
            parts.append(f"Saved Markers: {m_str}")
    except Exception:
        pass
    return "\n".join(parts)


def call_gemini_api(prompt: str, api_key: str, model: str = "gemini-2.5-flash", zip_code: str = "40202") -> str:
    """Calls Google Gemini generateContent REST API with live hunting planner context."""
    context = build_hunting_context(zip_code)
    system_text = (
        "You are Gemini, the AI Hunting Buddy inside the HUNTING BUDDY PLANNER desktop app. "
        "Help the user plan hunts, analyze wind direction, barometric pressure, sun/moon transits, "
        "scent control, stand selection, and saved map markers concisely and practically.\n\n"
        f"Live Field Data:\n{context}"
    )
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    payload = {
        "system_instruction": {"parts": [{"text": system_text}]},
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.7, "maxOutputTokens": 512},
    }
    res = requests.post(url, json=payload, timeout=15)
    if res.status_code != 200:
        err = res.json().get("error", {}).get("message", f"HTTP {res.status_code}")
        raise RuntimeError(f"Gemini API error: {err}")
    data = res.json()
    candidates = data.get("candidates", [])
    if not candidates:
        raise RuntimeError("Gemini returned no candidates.")
    parts = candidates[0].get("content", {}).get("parts", [])
    text = "".join(p.get("text", "") for p in parts).strip()
    return text or "Gemini returned an empty response."


def generate_ai_response(
    prompt: str,
    zip_code: str = "40202",
    api_key_override: Optional[str] = None,
    model_override: Optional[str] = None,
) -> tuple[str, str]:
    """Generates a response via Google Gemini, falling back to local hunting companion data if no key is configured."""
    settings = get_gemini_settings()
    api_key = (api_key_override or settings.get("api_key") or "").strip()
    model = (model_override or settings.get("model") or "gemini-2.5-flash").strip()

    if api_key:
        try:
            reply = call_gemini_api(prompt, api_key=api_key, model=model, zip_code=zip_code)
            return reply, f"gemini ({model})"
        except Exception as exc:
            return f"Gemini error: {exc}", f"gemini ({model}) - error"

    # Built-in fallback when Gemini API key has not been provided yet
    prompt_lower = prompt.lower().strip()

    if any(k in prompt_lower for k in ["time", "clock", "date", "day is it", "current time"]):
        now = datetime.datetime.now()
        return f"Current date and time is {now.strftime('%A, %B %d, %Y at %I:%M:%S %p')}.", "local-fallback"

    if any(k in prompt_lower for k in ["weather", "forecast", "temp", "temperature", "rain", "snow", "wind", "pressure", "barometer", "barometric"]):
        zip_match = re.search(r"\b\d{5}\b", prompt)
        target_zip = zip_match.group(0) if zip_match else (zip_code or "40202")
        try:
            w = get_weather(zip_code=target_zip)
            if w.get("status") == "demo_mode":
                demo = w.get("demo_data", {})
                return (
                    f"Weather for {target_zip} (Demo Mode): {demo.get('temperature')}°F, {demo.get('condition')}, "
                    f"Wind {demo.get('wind_speed_mph')} mph {demo.get('wind_direction')}, "
                    f"Barometric Pressure {demo.get('pressure_inhg')} inHg ({demo.get('pressure_hpa')} hPa)."
                ), "local-fallback"
            return (
                f"Weather for {w.get('city', 'ZIP ' + target_zip)}: {w.get('temperature')}°F (Feels like {w.get('feels_like')}°F), "
                f"{w.get('condition')}, Wind {w.get('wind_speed_mph')} mph {w.get('wind_direction')} ({w.get('wind_degrees')}°), "
                f"Barometric Pressure {w.get('pressure_inhg')} inHg ({w.get('pressure_hpa')} hPa - {w.get('pressure_status')}), "
                f"Humidity {w.get('humidity')}%."
            ), "local-fallback"
        except Exception as e:
            return f"Unable to fetch weather right now ({e}).", "local-fallback"

    if any(k in prompt_lower for k in ["marker", "markers", "stand", "cam", "pins", "saved"]):
        markers = load_markers()
        if not markers:
            return "You have no saved map markers yet.", "local-fallback"
        m_list = "; ".join([f"#{m['id']} {m['name']} [{m['category']}] ({m['lat']}, {m['lon']})" for m in markers])
        return f"Saved Markers ({len(markers)}): {m_list}.", "local-fallback"

    if any(k in prompt_lower for k in ["sun", "sunrise", "sunset", "moon", "astronomy", "lunar", "transit", "phase", "shooting"]):
        zip_match = re.search(r"\b\d{5}\b", prompt)
        target_zip = zip_match.group(0) if zip_match else (zip_code or "40202")
        astro = get_astronomy_outlook(zip_code=target_zip)["data"]
        sun = astro["sun_transits"]
        moon = astro["moon_transits"]
        phase = astro["moon_phase"]
        return (
            f"Sun Transits ({astro['location']}): Civil Dawn {sun['civil_dawn']}, Sunrise {sun['sunrise']}, "
            f"Solar Transit {sun['solar_transit']}, Sunset {sun['sunset']}, Civil Dusk {sun['civil_dusk']}. "
            f"Moon Transits: Moonrise {moon['moonrise']}, Overhead Transit {moon['moon_transit']}, "
            f"Moonset {moon['moonset']}, Underfoot {moon['moon_underfoot']}. "
            f"Moon Phase: {phase['phase_name']} ({phase['illumination_pct']}% illuminated)."
        ), "local-fallback"

    if any(k in prompt_lower for k in ["todo", "to-do", "task", "tasks", "checklist"]):
        if not todos_db:
            return "You have no active tasks on your hunt checklist.", "local-fallback"
        items_str = ", ".join([f"#{t['id']} {t['task']}" for t in todos_db])
        return f"Your hunt checklist ({len(todos_db)}): {items_str}.", "local-fallback"

    return (
        "Gemini AI Buddy is ready — please enter your Google Gemini API key in the AI Buddy tab "
        "(or set GEMINI_API_KEY) for full Gemini responses. Meanwhile, you can ask me about local "
        "weather, wind, barometric pressure, sun/moon transits, saved markers, or your hunt checklist."
    ), "gemini-key-needed"


@app.get("/ai/config")
def get_ai_config():
    """Returns whether a Gemini API key is configured (without exposing the full secret)."""
    settings = get_gemini_settings()
    key = settings["api_key"]
    return {
        "configured": bool(key),
        "model": settings["model"],
        "key_preview": f"...{key[-4:]}" if len(key) >= 4 else "",
    }


@app.post("/ai/config")
def set_ai_config(cfg: GeminiConfigRequest):
    """Saves the Google Gemini API key and model for AI Buddy."""
    save_gemini_settings(cfg.api_key, cfg.model)
    return {"status": "saved", "configured": True, "model": cfg.model}


@app.post("/ai/chat", response_model=AIChatResponse)
def chat_ai(req: AIChatRequest):
    """Processes prompts sent to the Gemini AI Buddy."""
    prompt = req.prompt.strip()
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    ai_response, engine = generate_ai_response(
        prompt,
        zip_code=req.zip_code or "40202",
        api_key_override=req.api_key,
        model_override=req.model,
    )

    return AIChatResponse(
        prompt=prompt,
        response=ai_response,
        engine=engine,
        timestamp=now_str,
    )


@app.get("/app", include_in_schema=False)
def mobile_app():
    """Serves the installable Android and iOS Progressive Web App."""
    return FileResponse(BASE_DIR / "mobile_app" / "index.html")


@app.get("/service-worker.js", include_in_schema=False)
def mobile_service_worker():
    """Serves the PWA service worker with permission to cache the app route."""
    return FileResponse(
        BASE_DIR / "mobile_app" / "service-worker.js",
        media_type="application/javascript",
        headers={"Service-Worker-Allowed": "/"},
    )


app.mount(
    "/mobile/static",
    StaticFiles(directory=BASE_DIR / "mobile_app"),
    name="mobile-static",
)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=True)
