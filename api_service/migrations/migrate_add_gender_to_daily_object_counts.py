"""
Migration script to add gender column to daily_object_counts table.

Run this script once to add the gender column to your existing database.
This script is idempotent - it can be run multiple times safely.
"""

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
import os
from urllib.parse import quote_plus

# Database credentials (same as in session.py)
db_user = os.getenv("DB_USER", "postgres")
db_password = os.getenv("DB_PASSWORD", "#paarvai2025")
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
    """Add gender column to daily_object_counts table"""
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
                AND column_name='gender'
            """)
            result = connection.execute(check_query)
            
            if result.fetchone() is None:
                # Column doesn't exist, add it
                alter_query = text("""
                    ALTER TABLE daily_object_counts 
                    ADD COLUMN gender VARCHAR(50)
                """)
                connection.execute(alter_query)
                print("✓ Added column: gender")
            else:
                print("⊘ Column already exists: gender")
            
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
    print("Starting migration: Adding gender column to daily_object_counts table...")
    print("=" * 70)
    migrate()
    print("=" * 70)

