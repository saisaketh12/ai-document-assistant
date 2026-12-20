
import sqlite3
from pathlib import Path

# Database location
BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "conversations.db"

if not DB_PATH.exists():
    print("Database file not found:", DB_PATH)
    raise SystemExit

conn = sqlite3.connect(DB_PATH)
cursor = conn.cursor()

# Get all table names
cursor.execute("""
    SELECT name
    FROM sqlite_master
    WHERE type = 'table'
    ORDER BY name;
""")

tables = cursor.fetchall()

print("\n========== DATABASE TABLES ==========")

for (table_name,) in tables:
    print(f"\nTable: {table_name}")

    # Display column names and data types
    cursor.execute(f'PRAGMA table_info("{table_name}")')
    columns = cursor.fetchall()

    print("Columns:")
    for column in columns:
        print(f"  {column[1]} - {column[2]}")

    # Display record count
    cursor.execute(f'SELECT COUNT(*) FROM "{table_name}"')
    count = cursor.fetchone()[0]

    print("Total records:", count)

print("\n========== INSPECTION COMPLETE ==========")

conn.close()
