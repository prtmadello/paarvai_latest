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
    """Add status column to daily_object_counts table"""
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
                AND column_name='status'
            """)
            result = connection.execute(check_query)
            
            if result.fetchone() is None:
                # Column doesn't exist, add it
                alter_query = text("""
                    ALTER TABLE daily_object_counts 
                    ADD COLUMN status VARCHAR(50) DEFAULT 'known'
                """)
                connection.execute(alter_query)
                print("✓ Added column: status with default value 'known'")
                
                # Update existing records to have 'known' status
                update_query = text("""
                    UPDATE daily_object_counts 
                    SET status = 'known'
                    WHERE status IS NULL
                """)
                connection.execute(update_query)
                print("✓ Updated existing records to have status='known'")
            else:
                print("⊘ Column already exists: status")
            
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
    print("Starting migration: Adding status column to daily_object_counts table...")
    print("=" * 70)
    migrate()
    print("=" * 70)


