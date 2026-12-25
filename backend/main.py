import os
import re
import json
import secrets
import hashlib
from urllib.parse import urlparse
from datetime import datetime, timedelta
from typing import Optional, List, Dict, Any

from fastapi import FastAPI, Request, Depends, HTTPException, Query, Form
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from sqlalchemy.orm import Session
import httpx

from database import engine, get_db, Base
from models import User, Site, EnrollmentToken, AuditLog, ManagedDevice

# Crear tablas si no existen
try:
    Base.metadata.create_all(bind=engine)
except Exception as e:
    print(f"Advertencia al inicializar tablas: {e}")

app = FastAPI(
    title="Universal Manager Network - Cloud Control Plane",
    version="1.0.0",
    description="Plano de control centralizado para la administración y monitoreo de módulos de red multi-marca"
)

templates = Jinja2Templates(directory="templates")

CHISEL_SERVER_URL = os.getenv("CHISEL_SERVER_URL", "http://manager-tunnel:8002")
CHISEL_PUBLIC_URL = os.getenv("CHISEL_PUBLIC_URL", "").strip().rstrip("/")
CHISEL_AUTH = os.getenv("CHISEL_AUTH", "secret:tunnel123").strip()
PORT_TUNNEL = int(os.getenv("PORT_TUNNEL", "8002") or 8002)
TUNNEL_PORT_MIN = int(os.getenv("TUNNEL_PORT_MIN", "18100") or 18100)
TUNNEL_PORT_MAX = int(os.getenv("TUNNEL_PORT_MAX", "18999") or 18999)


def _resolve_chisel_public_url(request: Request) -> str:
    """Determina la URL pública del servidor Chisel que deben usar los módulos remotos."""
    if CHISEL_PUBLIC_URL:
        return CHISEL_PUBLIC_URL
    host_header = request.headers.get("x-forwarded-host") or request.headers.get("host") or ""
    hostname = host_header.split(",")[0].strip()
    if hostname.startswith("[") and "]" in hostname:
        hostname = hostname.split("]")[0] + "]"
    elif ":" in hostname:
        hostname = hostname.rsplit(":", 1)[0]
    if hostname in ("", "universal_manager_web", "manager-web"):
        return CHISEL_SERVER_URL.rstrip("/")
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme or "http"
    proto = proto.split(",")[0].strip()
    if proto not in ("http", "https"):
        proto = "http"
    return f"{proto}://{hostname}:{PORT_TUNNEL}"


def _extract_tunnel_port(endpoint_url: str, info: Optional[Dict[str, Any]] = None) -> Optional[int]:
    if isinstance(info, dict) and info.get("tunnel_port"):
        try:
            return int(info["tunnel_port"])
        except (TypeError, ValueError):
            pass
    if not endpoint_url:
        return None
    try:
        parsed = urlparse(endpoint_url)
        if parsed.port:
            return int(parsed.port)
    except Exception:
        pass
    m = re.search(r":(\d{2,5})(?:/|$)", endpoint_url)
    return int(m.group(1)) if m else None


def _allocate_tunnel_port(db: Session) -> int:
    """Asigna el primer puerto remoto libre dentro del rango configurado para túneles Chisel."""
    used_ports = set()
    for dev in db.query(ManagedDevice).all():
        if dev.connection_mode == "tunnel" or "manager-tunnel" in (dev.endpoint_url or ""):
            p = _extract_tunnel_port(dev.endpoint_url, dev.device_info)
            if p is not None:
                used_ports.add(p)
    for site in db.query(Site).all():
        if site.connection_mode == "tunnel" or "manager-tunnel" in (site.endpoint_url or ""):
            p = _extract_tunnel_port(site.endpoint_url, site.config)
            if p is not None:
                used_ports.add(p)

    for port in range(TUNNEL_PORT_MIN, TUNNEL_PORT_MAX + 1):
        if port not in used_ports:
            return port

    raise HTTPException(
        status_code=507,
        detail=f"No hay puertos disponibles para túneles Chisel en el rango {TUNNEL_PORT_MIN}-{TUNNEL_PORT_MAX}.",
    )


# ----------------------------------------------------------------------------
# Esquemas Pydantic
# ----------------------------------------------------------------------------
class SiteCreatePayload(BaseModel):
    site_id: str
    name: str
    vendor: str # 'fortinet', 'watchguard', 'cisco', etc.
    description: Optional[str] = ""
    location: Optional[str] = ""
    endpoint_url: str
    connection_mode: Optional[str] = "direct"
    auth_token: Optional[str] = ""

class SiteUpdatePayload(BaseModel):
    name: Optional[str] = None
    vendor: Optional[str] = None
    description: Optional[str] = None
    location: Optional[str] = None
    endpoint_url: Optional[str] = None
    connection_mode: Optional[str] = None

class TokenCreatePayload(BaseModel):
    label: str
    vendor: Optional[str] = "all"
    max_uses: Optional[int] = 1

class AutoEnrollPayload(BaseModel):
    token: str
    site_name: str
    vendor: str
    endpoint_url: Optional[str] = ""
    description: Optional[str] = ""
    location: Optional[str] = ""

class FederatedQueryPayload(BaseModel):
    site_ids: List[str] = [] # lista de sitios o vacio para todos
    vendor: Optional[str] = "all"
    search: Optional[str] = None
    time_range: str = "1h"
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    limit: int = 50
    offset: int = 0
    filters: List[Dict[str, Any]] = []


class ManagedDeviceCreatePayload(BaseModel):
    device_id: Optional[str] = None
    name: str
    vendor: str = "fortigate"
    module_type: str = "manager_fortigate"
    description: Optional[str] = ""
    location: Optional[str] = ""
    endpoint_url: str
    connection_mode: Optional[str] = "direct"


class DeviceEnrollPayload(BaseModel):
    token: str
    device_name: str
    device_id: Optional[str] = None
    vendor: str = "fortigate"
    module_type: str = "manager_fortigate"
    connection_mode: Optional[str] = "tunnel"
    endpoint_url: Optional[str] = ""
    description: Optional[str] = ""
    location: Optional[str] = ""
    fortigate_host: Optional[str] = ""
    fortigate_serial: Optional[str] = ""
    fortigate_version: Optional[str] = ""
    vdom: Optional[str] = "root"
    local_target: Optional[str] = "api:8080"


# ----------------------------------------------------------------------------
# Utilidades Auxiliares
# ----------------------------------------------------------------------------
async def probe_site(site: Site, db: Session) -> Dict[str, Any]:
    """Prueba la conectividad con un sitio y actualiza su estado y estadísticas."""
    url = site.endpoint_url.rstrip("/")
    health_url = f"{url}/health"
    stats_url = f"{url}/api/stats"

    async with httpx.AsyncClient(timeout=4.0) as client:
        try:
            h_resp = await client.get(health_url)
            if h_resp.status_code == 200:
                site.status = "online"
                site.last_seen = datetime.utcnow()

                # Obtener estadísticas de logs
                try:
                    s_resp = await client.get(stats_url)
                    if s_resp.status_code == 200:
                        s_data = s_resp.json()
                        site.total_logs_cache = s_data.get("total_logs", site.total_logs_cache or 0)
                except Exception:
                    pass

                db.commit()
                return {"site_id": site.site_id, "status": "online", "total_logs": site.total_logs_cache}
        except Exception as e:
            site.status = "offline"
            db.commit()
            return {"site_id": site.site_id, "status": "offline", "error": str(e)}

    return {"site_id": site.site_id, "status": "offline"}


# ----------------------------------------------------------------------------
# Rutas de la Interfaz Web (HTML)
# ----------------------------------------------------------------------------
@app.get("/", response_class=HTMLResponse)
async def view_dashboard(request: Request, db: Session = Depends(get_db)):
    sites = db.query(Site).all()
    tokens = db.query(EnrollmentToken).all()

    # Conteos agregados
    total_sites = len(sites)
    online_sites = sum(1 for s in sites if s.status == "online")
    total_logs = sum(s.total_logs_cache or 0 for s in sites)
    
    vendors_count = {}
    for s in sites:
        vendors_count[s.vendor] = vendors_count.get(s.vendor, 0) + 1

    return templates.TemplateResponse(
        request=request,
        name="dashboard.html",
        context={
            "request": request,
            "total_sites": total_sites,
            "online_sites": online_sites,
            "total_logs": total_logs,
            "vendors_count": vendors_count,
            "sites": sites,
            "tokens": tokens,
            "page_title": "Dashboard Global"
        }
    )


@app.get("/sites", response_class=HTMLResponse)
async def view_sites(request: Request, db: Session = Depends(get_db)):
    sites = db.query(Site).all()
    return templates.TemplateResponse(
        request=request,
        name="sites.html",
        context={
            "request": request,
            "sites": sites,
            "page_title": "Inventario de Sitios"
        }
    )


@app.get("/logs", response_class=HTMLResponse)
async def view_logs(request: Request, db: Session = Depends(get_db)):
    sites = db.query(Site).all()
    return templates.TemplateResponse(
        request=request,
        name="logs_federated.html",
        context={
            "request": request,
            "sites": sites,
            "page_title": "Visor Federado de Logs"
        }
    )


@app.get("/tokens", response_class=HTMLResponse)
async def view_tokens(request: Request, db: Session = Depends(get_db)):
    tokens = db.query(EnrollmentToken).order_by(EnrollmentToken.created_at.desc()).all()
    return templates.TemplateResponse(
        request=request,
        name="tokens.html",
        context={
            "request": request,
            "tokens": tokens,
            "page_title": "Tokens de Enrolamiento"
        }
    )


@app.get("/devices", response_class=HTMLResponse)
async def view_devices(request: Request, db: Session = Depends(get_db)):
    devices = db.query(ManagedDevice).order_by(ManagedDevice.created_at.desc()).all()
    return templates.TemplateResponse(
        request=request,
        name="devices.html",
        context={
            "request": request,
            "devices": devices,
            "page_title": "Manager Devices"
        }
    )


@app.get("/devices/{device_id}", response_class=HTMLResponse)
async def view_device_detail(device_id: str, request: Request, db: Session = Depends(get_db)):
    device = db.query(ManagedDevice).filter(ManagedDevice.device_id == device_id).first()
    if not device:
        raise HTTPException(status_code=404, detail="Dispositivo no encontrado.")
    return templates.TemplateResponse(
        request=request,
        name="device_detail.html",
        context={
            "request": request,
            "device": device,
            "page_title": f"Manager Devices · {device.name}"
        }
    )


# ----------------------------------------------------------------------------
# Rutas API REST
# ----------------------------------------------------------------------------
@app.get("/health")
async def health():
    return {
        "status": "ok",
        "service": "universal-manager-network-cloud",
        "timestamp": datetime.utcnow().isoformat()
    }


@app.get("/api/overview")
async def get_overview(db: Session = Depends(get_db)):
    sites = db.query(Site).all()
    return {
        "total_sites": len(sites),
        "online_sites": sum(1 for s in sites if s.status == "online"),
        "total_logs_aggregated": sum(s.total_logs_cache or 0 for s in sites),
        "sites": [
            {
                "site_id": s.site_id,
                "name": s.name,
                "vendor": s.vendor,
                "location": s.location,
                "status": s.status,
                "endpoint_url": s.endpoint_url,
                "connection_mode": s.connection_mode,
                "total_logs": s.total_logs_cache,
                "last_seen": s.last_seen.isoformat() if s.last_seen else None
            } for s in sites
        ]
    }


@app.get("/api/sites")
async def list_sites(db: Session = Depends(get_db)):
    sites = db.query(Site).all()
    return [
        {
            "id": s.id,
            "site_id": s.site_id,
            "name": s.name,
            "vendor": s.vendor,
            "description": s.description,
            "location": s.location,
            "endpoint_url": s.endpoint_url,
            "connection_mode": s.connection_mode,
            "status": s.status,
            "total_logs": s.total_logs_cache,
            "last_seen": s.last_seen.isoformat() if s.last_seen else None
        } for s in sites
    ]


@app.post("/api/sites")
async def create_site(payload: SiteCreatePayload, db: Session = Depends(get_db)):
    existing = db.query(Site).filter(Site.site_id == payload.site_id).first()
    if existing:
        raise HTTPException(status_code=400, detail="El ID del sitio ya existe.")

    new_site = Site(
        site_id=payload.site_id,
        name=payload.name,
        vendor=payload.vendor.lower(),
        description=payload.description or "",
        location=payload.location or "",
        endpoint_url=payload.endpoint_url,
        connection_mode=payload.connection_mode or "direct",
        auth_token=payload.auth_token or ""
    )
    db.add(new_site)
    db.commit()
    db.refresh(new_site)

    # Probar conexión inicial
    await probe_site(new_site, db)
    return {"status": "ok", "site_id": new_site.site_id, "state": new_site.status}


@app.post("/api/sites/{site_id}/ping")
async def ping_single_site(site_id: str, db: Session = Depends(get_db)):
    site = db.query(Site).filter(Site.site_id == site_id).first()
    if not site:
        raise HTTPException(status_code=404, detail="Sitio no encontrado.")
    result = await probe_site(site, db)
    return result


@app.get("/api/sites/{site_id}/telemetry")
async def get_site_telemetry(site_id: str, db: Session = Depends(get_db)):
    """Obtiene telemetría (CPU/RAM 7d, disco e ingesta diaria) de módulos Fortinet o WatchGuard."""
    site = db.query(Site).filter(Site.site_id == site_id).first()
    if not site:
        raise HTTPException(status_code=404, detail="Sitio no encontrado.")
    if (site.vendor or "").lower() not in ("fortinet", "watchguard"):
        raise HTTPException(
            status_code=400,
            detail="Telemetría detallada disponible solo para módulos Fortinet y WatchGuard."
        )

    metrics_url = f"{site.endpoint_url.rstrip('/')}/api/system/metrics"
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(metrics_url)
            if resp.status_code != 200:
                raise HTTPException(status_code=502, detail=f"El módulo respondió HTTP {resp.status_code}")
            return resp.json()
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"No se pudo conectar con el módulo: {e}")


@app.delete("/api/sites/{site_id}")
async def delete_site(site_id: str, db: Session = Depends(get_db)):
    site = db.query(Site).filter(Site.site_id == site_id).first()
    if not site:
        raise HTTPException(status_code=404, detail="Sitio no encontrado.")
    db.delete(site)
    db.commit()
    return {"status": "ok", "deleted": site_id}


# ----------------------------------------------------------------------------
# Federación de Consultas hacia los Sitios
# ----------------------------------------------------------------------------
@app.post("/api/federated-query")
async def federated_query(payload: FederatedQueryPayload, db: Session = Depends(get_db)):
    query = db.query(Site)
    if payload.site_ids:
        query = query.filter(Site.site_id.in_(payload.site_ids))
    if payload.vendor and payload.vendor != "all":
        query = query.filter(Site.vendor == payload.vendor.lower())
    
    target_sites = query.all()
    if not target_sites:
        return {"total": 0, "logs": [], "sites_polled": 0}

    all_logs = []
    sites_status = {}

    async with httpx.AsyncClient(timeout=8.0) as client:
        for site in target_sites:
            target_url = f"{site.endpoint_url.rstrip('/')}/api/logs/query"
            site_payload = {
                "filters": payload.filters,
                "time_range": payload.time_range,
                "start_date": payload.start_date,
                "end_date": payload.end_date,
                "limit": payload.limit,
                "offset": payload.offset,
                "search": payload.search
            }

            try:
                resp = await client.post(target_url, json=site_payload)
                if resp.status_code == 200:
                    data = resp.json()
                    logs = data.get("logs", [])
                    # Inyectar metadato de sitio en cada registro
                    for log in logs:
                        log["_site_id"] = site.site_id
                        log["_site_name"] = site.name
                        log["_vendor"] = site.vendor
                    all_logs.extend(logs)
                    sites_status[site.site_id] = "ok"
                else:
                    sites_status[site.site_id] = f"error HTTP {resp.status_code}"
            except Exception as e:
                sites_status[site.site_id] = f"timeout/error: {str(e)}"

    # Ordenar por timestamp descendente si está presente
    def extract_ts(item):
        return str(item.get("ts", ""))
    
    all_logs.sort(key=extract_ts, reverse=True)
    paginated_logs = all_logs[:payload.limit]

    return {
        "total": len(all_logs),
        "limit": payload.limit,
        "offset": payload.offset,
        "logs": paginated_logs,
        "sites_polled": len(target_sites),
        "sites_status": sites_status
    }


# ----------------------------------------------------------------------------
# Gestión de Tokens y Auto-Enrolamiento
# ----------------------------------------------------------------------------
@app.get("/api/tokens")
async def list_tokens(db: Session = Depends(get_db)):
    tokens = db.query(EnrollmentToken).all()
    return tokens


@app.post("/api/tokens")
async def create_token(payload: TokenCreatePayload, db: Session = Depends(get_db)):
    random_hex = secrets.token_hex(16)
    token_str = f"umn_live_{random_hex}"
    
    token = EnrollmentToken(
        token=token_str,
        label=payload.label,
        vendor=payload.vendor or "all",
        max_uses=payload.max_uses or 1,
        uses_count=0,
        is_active=True
    )
    db.add(token)
    db.commit()
    db.refresh(token)
    return token


@app.post("/api/enroll")
async def auto_enroll_site(request: Request, payload: AutoEnrollPayload, db: Session = Depends(get_db)):
    """Permite a un módulo on-premise auto-registrarse en el Manager usando su token."""
    token = db.query(EnrollmentToken).filter(
        EnrollmentToken.token == payload.token.strip(),
        EnrollmentToken.is_active == True
    ).first()

    if not token:
        raise HTTPException(status_code=403, detail="Token de enrolamiento no válido o inactivo.")

    if token.max_uses > 0 and token.uses_count >= token.max_uses:
        token.is_active = False
        db.commit()
        raise HTTPException(status_code=403, detail="El token ha alcanzado su límite de usos.")

    # Generar site_id único
    site_slug = f"site-{payload.vendor.lower()}-{secrets.token_hex(4)}"

    # Determinar endpoint URL
    client_host = request.client.host if request.client else "localhost"
    endpoint = payload.endpoint_url.strip() if payload.endpoint_url else f"http://{client_host}:8080"

    new_site = Site(
        site_id=site_slug,
        name=payload.site_name,
        vendor=payload.vendor.lower(),
        description=payload.description or f"Enrolado automáticamente con token: {token.label}",
        location=payload.location or "",
        endpoint_url=endpoint,
        connection_mode="direct",
        auth_token=payload.token.strip(),
        status="online",
        last_seen=datetime.utcnow()
    )
    db.add(new_site)

    # Actualizar contador de usos
    token.uses_count += 1
    if token.max_uses > 0 and token.uses_count >= token.max_uses:
        token.is_active = False

    db.commit()
    db.refresh(new_site)

    # Probar conectividad con el nuevo sitio
    await probe_site(new_site, db)

    return {
        "status": "enrolled",
        "site_id": new_site.site_id,
        "site_name": new_site.name,
        "manager_url": "/sites"
    }


# ----------------------------------------------------------------------------
# Manager Devices (Módulos de Administración de Dispositivos)
# ----------------------------------------------------------------------------
ALLOWED_FORTIGATE_SECTIONS = {
    "overview",
    "policies",
    "interfaces",
    "addresses",
    "services",
    "routes",
    "dns",
    "sdwan",
    "policy-routes",
    "ospf",
    "bgp",
    "routing-objects",
    "diagnostics",
    "local-in-policies",
    "dos-policies",
    "webfilter",
    "app-control",
    "ssl-ssh",
}


async def probe_device(device: ManagedDevice, db: Session) -> Dict[str, Any]:
    """Prueba conectividad con el módulo Manager Device y actualiza su metadata."""
    url = device.endpoint_url.rstrip("/")
    async with httpx.AsyncClient(timeout=5.0) as client:
        try:
            h_resp = await client.get(f"{url}/health")
            if h_resp.status_code == 200:
                device.status = "online"
                device.last_seen = datetime.utcnow()
                try:
                    info_resp = await client.get(f"{url}/api/info")
                    if info_resp.status_code == 200:
                        info = info_resp.json()
                        system = info.get("system", {})
                        device.fortigate_host = info.get("fortigate_host", device.fortigate_host)
                        device.fortigate_serial = system.get("serial", device.fortigate_serial)
                        device.fortigate_version = system.get("version", device.fortigate_version)
                        device.vdom = info.get("vdom", device.vdom)
                        merged_info = dict(device.device_info or {})
                        merged_info.update(info)
                        device.device_info = merged_info
                except Exception:
                    pass
                db.commit()
                return {"device_id": device.device_id, "status": "online", "connection_mode": device.connection_mode}
        except Exception as e:
            device.status = "offline"
            db.commit()
            prefix = "Túnel Chisel no disponible: " if device.connection_mode == "tunnel" else ""
            return {
                "device_id": device.device_id,
                "status": "offline",
                "connection_mode": device.connection_mode,
                "error": f"{prefix}{e}",
            }

    device.status = "offline"
    db.commit()
    return {"device_id": device.device_id, "status": "offline", "connection_mode": device.connection_mode}


@app.get("/api/devices")
async def list_devices(db: Session = Depends(get_db)):
    devices = db.query(ManagedDevice).order_by(ManagedDevice.created_at.desc()).all()
    return [
        {
            "device_id": d.device_id,
            "name": d.name,
            "vendor": d.vendor,
            "module_type": d.module_type,
            "description": d.description,
            "location": d.location,
            "endpoint_url": d.endpoint_url,
            "connection_mode": d.connection_mode,
            "tunnel_port": _extract_tunnel_port(d.endpoint_url, d.device_info) if d.connection_mode == "tunnel" else None,
            "status": d.status,
            "fortigate_host": d.fortigate_host,
            "fortigate_serial": d.fortigate_serial,
            "fortigate_version": d.fortigate_version,
            "vdom": d.vdom,
            "last_seen": d.last_seen.isoformat() if d.last_seen else None,
        }
        for d in devices
    ]


@app.post("/api/devices")
async def create_device(payload: ManagedDeviceCreatePayload, db: Session = Depends(get_db)):
    dev_id = (payload.device_id or f"dev-{payload.vendor.lower()}-{secrets.token_hex(4)}").strip()
    existing = db.query(ManagedDevice).filter(ManagedDevice.device_id == dev_id).first()
    if existing:
        raise HTTPException(status_code=400, detail="El ID del dispositivo ya existe.")

    device = ManagedDevice(
        device_id=dev_id,
        name=payload.name.strip(),
        vendor=payload.vendor.lower(),
        module_type=payload.module_type,
        description=payload.description or "",
        location=payload.location or "",
        endpoint_url=payload.endpoint_url.strip().rstrip("/"),
        connection_mode=payload.connection_mode or "direct",
    )
    db.add(device)
    db.commit()
    db.refresh(device)
    await probe_device(device, db)
    return {"status": "ok", "device_id": device.device_id, "state": device.status}


@app.post("/api/devices/enroll")
async def auto_enroll_device(request: Request, payload: DeviceEnrollPayload, db: Session = Depends(get_db)):
    token = db.query(EnrollmentToken).filter(
        EnrollmentToken.token == payload.token.strip(),
        EnrollmentToken.is_active == True
    ).first()

    if not token:
        raise HTTPException(status_code=403, detail="Token de enrolamiento no válido o inactivo.")

    mode = (payload.connection_mode or "tunnel").strip().lower()
    if mode not in ("tunnel", "direct"):
        raise HTTPException(status_code=400, detail="connection_mode inválido. Use 'tunnel' o 'direct'.")

    existing_device = None
    if payload.device_id and payload.device_id.strip():
        existing_device = db.query(ManagedDevice).filter(
            ManagedDevice.device_id == payload.device_id.strip()
        ).first()

    if not existing_device and token.max_uses > 0 and token.uses_count >= token.max_uses:
        token.is_active = False
        db.commit()
        raise HTTPException(status_code=403, detail="El token ha alcanzado su límite de usos.")

    tunnel_config: Optional[Dict[str, Any]] = None
    tunnel_port: Optional[int] = None

    if mode == "tunnel":
        if existing_device and existing_device.connection_mode == "tunnel":
            tunnel_port = _extract_tunnel_port(existing_device.endpoint_url, existing_device.device_info)
        if tunnel_port is None:
            tunnel_port = _allocate_tunnel_port(db)
        endpoint = f"http://manager-tunnel:{tunnel_port}"
        local_target = (payload.local_target or "api:8080").strip()
        chisel_server_url = _resolve_chisel_public_url(request)
        tunnel_config = {
            "enabled": True,
            "server_url": chisel_server_url,
            "auth": CHISEL_AUTH,
            "remote_port": tunnel_port,
            "local_target": local_target,
            "remote_spec": f"R:0.0.0.0:{tunnel_port}:{local_target}",
            "endpoint_url": endpoint,
            "keepalive": "25s",
        }
    else:
        client_host = request.client.host if request.client else "localhost"
        endpoint = payload.endpoint_url.strip().rstrip("/") if payload.endpoint_url else f"http://{client_host}:8080"

    if existing_device:
        device = existing_device
        device.name = payload.device_name
        device.vendor = payload.vendor.lower()
        device.module_type = payload.module_type
        device.description = payload.description or device.description
        device.location = payload.location or device.location
        device.endpoint_url = endpoint
        device.connection_mode = mode
        device.auth_token = payload.token.strip()
        device.fortigate_host = payload.fortigate_host or device.fortigate_host
        device.fortigate_serial = payload.fortigate_serial or device.fortigate_serial
        device.fortigate_version = payload.fortigate_version or device.fortigate_version
        device.vdom = payload.vdom or device.vdom
        merged_info = dict(device.device_info or {})
        if tunnel_port is not None:
            merged_info["tunnel_port"] = tunnel_port
        else:
            merged_info.pop("tunnel_port", None)
        device.device_info = merged_info
        if mode == "tunnel":
            device.status = "offline"
        db.commit()
        db.refresh(device)
    else:
        dev_id = f"dev-{payload.vendor.lower()}-{secrets.token_hex(4)}"
        initial_info = {"tunnel_port": tunnel_port} if tunnel_port is not None else {}
        device = ManagedDevice(
            device_id=dev_id,
            name=payload.device_name,
            vendor=payload.vendor.lower(),
            module_type=payload.module_type,
            description=payload.description or f"Enrolado automáticamente con token: {token.label}",
            location=payload.location or "",
            endpoint_url=endpoint,
            connection_mode=mode,
            auth_token=payload.token.strip(),
            fortigate_host=payload.fortigate_host or "",
            fortigate_serial=payload.fortigate_serial or "",
            fortigate_version=payload.fortigate_version or "",
            vdom=payload.vdom or "root",
            device_info=initial_info,
            status="offline" if mode == "tunnel" else "online",
            last_seen=None if mode == "tunnel" else datetime.utcnow(),
        )
        db.add(device)

        token.uses_count += 1
        if token.max_uses > 0 and token.uses_count >= token.max_uses:
            token.is_active = False

        db.commit()
        db.refresh(device)

    # En modo directo probamos de inmediato; en modo túnel el cliente Chisel aún va a levantar.
    if mode == "direct":
        await probe_device(device, db)

    response_data: Dict[str, Any] = {
        "status": "enrolled",
        "device_id": device.device_id,
        "device_name": device.name,
        "connection_mode": mode,
        "endpoint_url": device.endpoint_url,
        "manager_url": "/devices",
    }
    if tunnel_config:
        response_data["tunnel"] = tunnel_config
    return response_data


@app.post("/api/devices/{device_id}/ping")
async def ping_device(device_id: str, db: Session = Depends(get_db)):
    device = db.query(ManagedDevice).filter(ManagedDevice.device_id == device_id).first()
    if not device:
        raise HTTPException(status_code=404, detail="Dispositivo no encontrado.")
    return await probe_device(device, db)


@app.delete("/api/devices/{device_id}")
async def delete_device(device_id: str, db: Session = Depends(get_db)):
    device = db.query(ManagedDevice).filter(ManagedDevice.device_id == device_id).first()
    if not device:
        raise HTTPException(status_code=404, detail="Dispositivo no encontrado.")
    db.delete(device)
    db.commit()
    return {"status": "ok", "deleted": device_id}


@app.get("/api/devices/{device_id}/fortigate/{section}")
async def proxy_fortigate_readonly(device_id: str, section: str, db: Session = Depends(get_db)):
    """Proxy de solo lectura hacia el módulo Manager Fortigate."""
    if section not in ALLOWED_FORTIGATE_SECTIONS:
        raise HTTPException(status_code=400, detail=f"Sección no permitida: {section}")

    device = db.query(ManagedDevice).filter(ManagedDevice.device_id == device_id).first()
    if not device:
        raise HTTPException(status_code=404, detail="Dispositivo no encontrado.")

    target_url = f"{device.endpoint_url.rstrip('/')}/api/fortigate/{section}"
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.get(target_url)
            if resp.status_code != 200:
                raise HTTPException(status_code=502, detail=f"El módulo respondió HTTP {resp.status_code}: {resp.text}")
            return resp.json()
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"No se pudo conectar con el módulo Manager Fortigate: {e}")
