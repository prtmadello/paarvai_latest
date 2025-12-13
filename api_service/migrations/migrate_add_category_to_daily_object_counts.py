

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
    """Add category column to daily_object_counts table and populate it"""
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
                AND column_name='category'
            """)
            result = connection.execute(check_query)
            
            if result.fetchone() is None:
                # Column doesn't exist, add it
                alter_query = text("""
                    ALTER TABLE daily_object_counts 
                    ADD COLUMN category VARCHAR(50)
                """)
                connection.execute(alter_query)
                print("✓ Added column: category")
                
                # Populate category based on person_details.role
                # If person_id is NULL or role is customer/unknown, set to "customer"
                # If role is employee, set to "employee"
                populate_query = text("""
                    UPDATE daily_object_counts doc
                    SET category = CASE 
                        WHEN pd.role = 'employee' THEN 'employee'
                        ELSE 'customer'
                    END
                    FROM person_details pd
                    WHERE doc.person_id = pd.id
                """)
                connection.execute(populate_query)
                
                # Set category to 'customer' for entries with NULL person_id
                populate_null_query = text("""
                    UPDATE daily_object_counts
                    SET category = 'customer'
                    WHERE person_id IS NULL
                """)
                connection.execute(populate_null_query)
                print("✓ Populated category column based on person role")
                
                # Set default value for future inserts
                default_query = text("""
                    ALTER TABLE daily_object_counts 
                    ALTER COLUMN category SET DEFAULT 'customer'
                """)
                connection.execute(default_query)
                print("✓ Set default value for category column")
            else:
                print("⊘ Column already exists: category")
            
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
    print("Starting migration: Adding category column to daily_object_counts table...")
    print("=" * 70)
    migrate()
    print("=" * 70)

