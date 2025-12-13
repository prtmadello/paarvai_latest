"""
Migration script to add track_id column to daily_object_counts table.

Run this script once to add the track_id column to your existing database.
This script is idempotent - it can be run multiple times safely.

The track_id column links line crossing events with recognition events:
- 1 line crossing = 1 entry in daily_object_counts
- Recognition events update that entry (not create new ones)
"""

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
import os
from urllib.parse import quote_plus

# Database credentials (same as in session.py)
db_user = os.getenv("DB_USER", "prithvi")
db_password = os.getenv("DB_PASSWORD", "1nn0vent3s")
db_host = os.getenv("DB_HOST", "localhost")
db_port = os.getenv("DB_PORT", "5432")
db_name = os.getenv("DB_NAME", "paarvai_db")

encoded_user = quote_plus(db_user)
encoded_password = quote_plus(db_password)

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    f"postgresql://{encoded_user}:{encoded_password}@{db_host}:{db_port}/{db_name}"
)

def migrate():
    """Add track_id column to daily_object_counts table"""
    engine = create_engine(DATABASE_URL, pool_pre_ping=True)
    
    with engine.connect() as connection:
        # Start a transaction
        trans = connection.begin()
        try:
            # Check if column already exists
            check_query = text("""
                SELECT column_name 
                FROM information_schema.columns 
                WHERE table_name='daily_object_counts' 
                AND column_name='track_id'
            """)
            result = connection.execute(check_query)
            
            if result.fetchone() is None:
                # Column doesn't exist, add it
                alter_query = text("""
                    ALTER TABLE daily_object_counts 
                    ADD COLUMN track_id INTEGER
                """)
                connection.execute(alter_query)
                print("✓ Added column: track_id")
            else:
                print("⊘ Column already exists: track_id")
            
            # Commit the transaction
            trans.commit()
            print("\n✓ Migration completed successfully!")
            
        except Exception as e:
            # Rollback on error
            trans.rollback()
            print(f"\n✗ Migration failed: {e}")
            raise
    
    engine.dispose()

if __name__ == "__main__":
    print("Starting migration: Adding track_id column to daily_object_counts table...")
    print("=" * 70)
    migrate()
    print("=" * 70)




