from fastapi import APIRouter, HTTPException

from app.db.connection import check_database

router = APIRouter()


@router.get("/")
def home():
    return {"message": "Welcome to my backend project!"}


@router.get("/health")
def health_check():
    return {"status": "healthy"}


@router.get("/db-check")
def database_check():
    return {"status": "connected", "database": check_database()}


@router.post("/api/v1/trading/live/activate", status_code=403)
def reject_live_activation():
    raise HTTPException(status_code=403, detail="Live trading is disabled.")
