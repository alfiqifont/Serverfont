"""Internal service. No public documentation."""
import base64
import logging
import os
import re
import traceback
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded

from font_functions import (
    analyze_font_py as _q1,
    get_variable_info_py as _q2,
    get_features_py as _q3,
    unfreeze_axes_py as _q4,
    list_glyphs_py as _q5,
    get_glyph_subpaths_py as _q6,
    make_solid_py as _q7,
    freeze_all_py as _q8,
)

_RELEASE = "2026.11.15-v6"
_log = logging.getLogger("svc")

def _reason() -> str:
    import sys
    e = sys.exc_info()[1]
    return ("%s: %s" % (type(e).__name__, e))[:200] if e else "unprocessable"

def _err(where: str):
    # Full traceback goes to the Render logs only; clients get an opaque error.
    _log.error("%s failed:\n%s", where, traceback.format_exc())


# ── Config ────────────────────────────────────────────────────────────────────
_ORIGINS = os.environ.get(
    "ALLOWED_ORIGINS",
    "https://alfiqi-opentype.site.je,https://alfiqi.opentype.workers.dev,http://localhost:3000,http://localhost:5173",
).split(",")
_ORIGINS_SET = set(o.rstrip("/") for o in _ORIGINS)

# Blocked user agents (scanners, crawlers, offensive tools)
_BAD_UA = re.compile(
    r"(nmap|sqlmap|nikto|masscan|zgrab|acunetix|nessus|openvas|wpscan|"
    r"dirbuster|gobuster|feroxbuster|ffuf|hydra|metasploit|burp|zap|"
    r"censys|shodan|zoomeye|binaryedge|netcraft|projectdiscovery|nuclei|"
    r"httpx|semrush|ahrefs|mj12bot|dotbot|petalbot|bytespider|megaindex|"
    r"python-requests|go-http-client|libwww-perl|wget|curl/)",
    re.IGNORECASE,
)
_MON_UA = ("UptimeRobot", "Pingdom", "StatusCake", "BetterUptime")

_z = Limiter(key_func=get_remote_address, default_limits=["200/hour"])

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, title="", description="", version="")
app.state.limiter = _z
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_ORIGINS,
    allow_methods=["POST", "OPTIONS"],
    allow_headers=["Content-Type"],
    max_age=3600,
)


# ── Stealth middleware: strip fingerprints + block scanners ───────────────────
@app.middleware("http")
async def _guard(request: Request, call_next):
    ua = request.headers.get("user-agent", "")

    # Allow monitoring bots
    is_monitor = any(b in ua for b in _MON_UA)

    # Block empty UA and known scanner tools outright
    if not is_monitor and request.url.path != "/health":
        if not ua or _BAD_UA.search(ua):
            return Response(status_code=404)

    # Hotlink protection on API POST routes
    if request.url.path.startswith("/api/") and request.method == "POST" and not is_monitor:
        origin = request.headers.get("origin", "").rstrip("/")
        referer = request.headers.get("referer", "")
        if origin:
            if origin not in _ORIGINS_SET:
                return Response(status_code=404)
        elif referer:
            if not any(referer.startswith(o) for o in _ORIGINS_SET):
                return Response(status_code=404)
        else:
            # Missing both origin and referer from a non-monitor client on API POST
            return Response(status_code=404)

    resp = await call_next(request)

    # Scrub identifying headers
    for h in ("server", "x-powered-by", "via", "x-runtime", "x-aspnet-version"):
        if h in resp.headers:
            del resp.headers[h]
    resp.headers["server"] = "-"
    resp.headers["x-content-type-options"] = "nosniff"
    resp.headers["x-frame-options"] = "DENY"
    resp.headers["referrer-policy"] = "no-referrer"
    resp.headers["cache-control"] = "no-store"
    return resp


# ── Helpers ───────────────────────────────────────────────────────────────────
_MAX = 30 * 1024 * 1024

def _dec(b: str) -> bytes:
    try:
        d = base64.b64decode(b)
    except Exception:
        raise HTTPException(status_code=400, detail="bad request")
    if len(d) > _MAX:
        raise HTTPException(status_code=413, detail="too large")
    return d

def _enc(d: Optional[bytes]) -> Optional[str]:
    return None if d is None else base64.b64encode(d).decode("ascii")


# ── Models ────────────────────────────────────────────────────────────────────
class _M1(BaseModel):
    font: str

class _M2(BaseModel):
    font: str
    glyph_name: str

class _M3(BaseModel):
    font: str
    glyph_names: List[str]
    overrides: Optional[Dict[str, Any]] = None
    strokes: Optional[Dict[str, Any]] = None

class _M4(BaseModel):
    font: str
    axis_values: Optional[Dict[str, float]] = None
    features: Optional[List[str]] = None
    all_optional: Optional[List[str]] = None
    custom_name: Optional[str] = None


# ── Routes (same paths, opaque handler names) ─────────────────────────────────
@app.get("/health")
@_z.limit("60/minute")
def _h(request: Request):
    return {"status": "ok", "release": _RELEASE}

@app.head("/health")
def _hh():
    return {}


@app.post("/api/analyze")
@_z.limit("15/minute")
def _a1(request: Request, req: _M1):
    try:
        return _q1(_dec(req.font))
    except HTTPException:
        raise
    except Exception:
        _err(__name__)
        raise HTTPException(status_code=422, detail=_reason())


@app.post("/api/variable-info")
@_z.limit("15/minute")
def _a2(request: Request, req: _M1):
    try:
        return _q2(_dec(req.font))
    except HTTPException:
        raise
    except Exception:
        _err(__name__)
        raise HTTPException(status_code=422, detail=_reason())


@app.post("/api/features")
@_z.limit("15/minute")
def _a3(request: Request, req: _M1):
    try:
        return _q3(_dec(req.font))
    except HTTPException:
        raise
    except Exception:
        _err(__name__)
        raise HTTPException(status_code=422, detail=_reason())


@app.post("/api/unfreeze-axes")
@_z.limit("15/minute")
def _a4(request: Request, req: _M1):
    try:
        r = _q4(_dec(req.font))
        if r.get("success") and r.get("bytes"):
            r["bytes"] = _enc(r["bytes"])
        return r
    except HTTPException:
        raise
    except Exception:
        _err(__name__)
        raise HTTPException(status_code=422, detail=_reason())


@app.post("/api/list-glyphs")
@_z.limit("15/minute")
def _a5(request: Request, req: _M1):
    try:
        return _q5(_dec(req.font))
    except HTTPException:
        raise
    except Exception:
        _err(__name__)
        raise HTTPException(status_code=422, detail=_reason())


@app.post("/api/glyph-subpaths")
@_z.limit("15/minute")
def _a6(request: Request, req: _M2):
    try:
        return _q6(_dec(req.font), req.glyph_name)
    except HTTPException:
        raise
    except Exception:
        _err(__name__)
        raise HTTPException(status_code=422, detail=_reason())


@app.post("/api/make-solid")
@_z.limit("15/minute")
def _a7(request: Request, req: _M3):
    try:
        r = _q7(_dec(req.font), req.glyph_names, req.overrides, req.strokes)
        if r.get("success") and r.get("bytes"):
            r["bytes"] = _enc(r["bytes"])
        return r
    except HTTPException:
        raise
    except Exception:
        _err(__name__)
        raise HTTPException(status_code=422, detail=_reason())


@app.post("/api/freeze-all")
@_z.limit("10/minute")
def _a8(request: Request, req: _M4):
    try:
        r = _q8(_dec(req.font), req.axis_values, req.features, req.all_optional, req.custom_name)
        if isinstance(r, dict) and r.get("bytes"):
            r["bytes"] = _enc(r["bytes"])
        return r
    except HTTPException:
        raise
    except Exception:
        _err(__name__)
        raise HTTPException(status_code=422, detail=_reason())


# ── Generic 404 for anything else (no route listing leaks) ────────────────────
@app.exception_handler(404)
async def _nf(request: Request, exc):
    return Response(status_code=404)

@app.exception_handler(405)
async def _nm(request: Request, exc):
    return Response(status_code=404)

@app.exception_handler(Exception)
async def _ge(request: Request, exc: Exception):
    return JSONResponse(status_code=500, content={"detail": "error"})
