from app.db.connection import DatabaseUnavailable, check_database


def main() -> int:
    try:
        check_database()
    except DatabaseUnavailable:
        print("Database connection failed. Check your database settings.")
        return 1
    print("Database connection successful.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
