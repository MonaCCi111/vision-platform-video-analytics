from fastapi import FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware

from .routers import auth, users, partners, analysis_modules, media, material_library, cameras, zones, admin, analytics, sources, occupancy, forecasts, routing, weather, updates
from .database import engine
from .routers import video_analytics
from .db_models import Base

# ---------------------------------------------------------------------------
# РџСЂРёР»РѕР¶РµРЅРёРµ
# ---------------------------------------------------------------------------

app = FastAPI(
    title="VidimTrack API",
    version="1.0.0",
    description="Smart Parking API вЂ” MVP",
)

# ---------------------------------------------------------------------------
# CORS
# ---------------------------------------------------------------------------

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "https://swagger.parktrack.live",
        "https://swagger.dev.parktrack.live",
        "https://labeler.parktrack.live",
        "https://admin.parktrack.live",
        "https://parktrack.live",
        "https://dev.parktrack.live",
        "https://admin.dev.parktrack.live",
        "https://m.parktrack.live",
        "http://localhost:5173",
        "http://127.0.0.1:5173"
    ],
    allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$",
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=[
        "Content-Disposition",
        "X-Detection-Run-Id",
        "X-Snapshot-Captured-At",
        "X-Snapshot-Variant",
    ],
    allow_credentials=True,
)

# ---------------------------------------------------------------------------
# Р РѕСѓС‚РµСЂС‹. Р’СЃРµ РїСѓС‚Рё РёРґСѓС‚ РїРѕРґ /api/v1 СЃРѕРіР»Р°СЃРЅРѕ РєРѕРЅС‚СЂР°РєС‚Сѓ.
# ---------------------------------------------------------------------------

PREFIX = "/api/v1"

app.include_router(auth.router,     prefix=PREFIX)
app.include_router(users.router,    prefix=PREFIX)
app.include_router(partners.router, prefix=PREFIX)
app.include_router(analysis_modules.router, prefix=PREFIX)
app.include_router(video_analytics.router, prefix=PREFIX)
app.include_router(media.registry_router, prefix=PREFIX)
app.include_router(media.router,    prefix=PREFIX)
app.include_router(material_library.router, prefix=PREFIX)
app.include_router(cameras.router,  prefix=PREFIX)
app.include_router(zones.router,    prefix=PREFIX)
app.include_router(admin.router,    prefix=PREFIX)
app.include_router(updates.router,  prefix=PREFIX)
app.include_router(analytics.router,prefix=PREFIX)
app.include_router(sources.router,  prefix=PREFIX)
app.include_router(occupancy.router,prefix=PREFIX)
app.include_router(forecasts.router,prefix=PREFIX)
app.include_router(routing.router,  prefix=PREFIX)
app.include_router(weather.router,  prefix=PREFIX)


# ---------------------------------------------------------------------------
# System СЌРЅРґРїРѕРёРЅС‚С‹ (Р±РµР· prefix вЂ” РѕРЅРё Р±С‹Р»Рё Рё СЂР°РЅСЊС€Рµ)
# ---------------------------------------------------------------------------

from .database import get_db
from sqlalchemy.orm import Session
from fastapi import Depends
from typing import Annotated


@app.get("/api/v1/health", tags=["System"])
def health(db: Annotated[Session, Depends(get_db)]):
    try:
        from sqlalchemy import text
        db.execute(text("SELECT 1"))
        db_status = "connected"
        api_status = "healthy"
    except Exception:
        db_status = "disconnected"
        api_status = "degraded"

        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"status": api_status, "database": db_status})
    return {"status": api_status, "database": db_status}


@app.get("/api/v1/version", tags=["System"])
def version():
    return {"api_version": "1.0"}
