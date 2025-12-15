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
    """Add gender-specific columns to daily_people_counts table"""
    engine = create_engine(DATABASE_URL, pool_pre_ping=True)
    
    with engine.connect() as connection:
        # Start a transaction
        trans = connection.begin()
        try:
            # Check if columns already exist and add them if they don't
            columns_to_add = [
                ("customer_known_male", "INTEGER DEFAULT 0 NOT NULL"),
                ("customer_known_female", "INTEGER DEFAULT 0 NOT NULL"),
                ("customer_unknown_male", "INTEGER DEFAULT 0 NOT NULL"),
                ("customer_unknown_female", "INTEGER DEFAULT 0 NOT NULL"),
            ]
            
            for column_name, column_def in columns_to_add:
                # Check if column exists
                check_query = text(f"""
                    SELECT column_name 
                    FROM information_schema.columns 
                    WHERE table_name='daily_people_counts' 
                    AND column_name='{column_name}'
                """)
                result = connection.execute(check_query)
                
                if result.fetchone() is None:
                    # Column doesn't exist, add it
                    alter_query = text(f"""
                        ALTER TABLE daily_people_counts 
                        ADD COLUMN {column_name} {column_def}
                    """)
                    connection.execute(alter_query)
                    print(f"✓ Added column: {column_name}")
                else:
                    print(f"⊘ Column already exists: {column_name}")
            
            # Update existing rows to set default values (in case there are any)
            update_query = text("""
                UPDATE daily_people_counts
                SET 
                    customer_known_male = COALESCE(customer_known_male, 0),
                    customer_known_female = COALESCE(customer_known_female, 0),
                    customer_unknown_male = COALESCE(customer_unknown_male, 0),
                    customer_unknown_female = COALESCE(customer_unknown_female, 0)
                WHERE 
                    customer_known_male IS NULL 
                    OR customer_known_female IS NULL 
                    OR customer_unknown_male IS NULL 
                    OR customer_unknown_female IS NULL
            """)
            connection.execute(update_query)
            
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
    print("Starting migration: Adding gender-specific columns to daily_people_counts table...")
    print("=" * 70)
    migrate()
    print("=" * 70)

