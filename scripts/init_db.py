from pathlib import Path
import sys
import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import settings


def main():
    sql = Path("app/db/schema.sql").read_text(encoding="utf-8")
    with psycopg.connect(settings.database_url) as conn:
        conn.execute(sql)
        conn.commit()
    print("Database schema initialized.")


if __name__ == "__main__":
    main()