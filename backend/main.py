import os
import json
import secrets
import hashlib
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
from models import User, Site, EnrollmentToken, AuditLog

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
