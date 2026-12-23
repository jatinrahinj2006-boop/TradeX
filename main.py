import os
import psycopg

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException

# Load database settings from .env
load_dotenv()

app = FastAPI(
    title="My Backend Project",
    description="Python Backend using FastAPI and PostgreSQL",
    version="1.0.0"
)


@app.get("/")
def home():
    return {
        "message": "Welcome to my backend project!"
    }


@app.get("/health")
def health_check():
    return {
        "status": "healthy"
    }


@app.get("/db-check")
def database_check():
    try:
        with psycopg.connect(
            host=os.getenv("DB_HOST"),
            port=os.getenv("DB_PORT"),
            dbname=os.getenv("DB_NAME"),
            user=os.getenv("DB_USER"),
            password=os.getenv("DB_PASSWORD")
        ) as connection:

            with connection.cursor() as cursor:
                cursor.execute("SELECT current_database();")
                database_name = cursor.fetchone()[0]

        return {
            "status": "connected",
            "database": database_name
        }

    except psycopg.Error as error:
        print("Database connection error:", error)
        raise HTTPException(
            status_code=503,
            detail="Database connection failed. Check your database settings."
        )