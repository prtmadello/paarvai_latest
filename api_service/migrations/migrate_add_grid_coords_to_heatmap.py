from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
import os
from urllib.parse import quote_plus

# Database credentials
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
    """Add grid coordinates (gx, gy) and track_id to heatmap_data table"""
    engine = create_engine(DATABASE_URL, pool_pre_ping=True)
    
    with engine.connect() as connection:
        # Start a transaction
        trans = connection.begin()
        try:
            # Check if columns already exist and add them if they don't
            columns_to_add = [
                ("gx", "INTEGER"),
                ("gy", "INTEGER"),
                ("track_id", "INTEGER"),
            ]
            
            for column_name, column_type in columns_to_add:
                # Check if column exists
                check_query = text(f"""
                    SELECT column_name 
                    FROM information_schema.columns 
                    WHERE table_name='heatmap_data' 
                    AND column_name='{column_name}'
                """)
                result = connection.execute(check_query)
                
                if result.fetchone() is None:
                    # Column doesn't exist, add it
                    alter_query = text(f"""
                        ALTER TABLE heatmap_data 
                        ADD COLUMN {column_name} {column_type}
                    """)
                    connection.execute(alter_query)
                    print(f"✓ Added column: {column_name}")
                else:
                    print(f"⊘ Column already exists: {column_name}")
            
            # Make x and y nullable (for backward compatibility)
            # Check current nullability
            check_x_query = text("""
                SELECT is_nullable 
                FROM information_schema.columns 
                WHERE table_name='heatmap_data' 
                AND column_name='x'
            """)
            result = connection.execute(check_x_query)
            row = result.fetchone()
            
            if row and row[0] == 'NO':
                # Make x and y nullable
                alter_x_query = text("""
                    ALTER TABLE heatmap_data 
                    ALTER COLUMN x DROP NOT NULL
                """)
                connection.execute(alter_x_query)
                print("✓ Made column x nullable")
                
                alter_y_query = text("""
                    ALTER TABLE heatmap_data 
                    ALTER COLUMN y DROP NOT NULL
                """)
                connection.execute(alter_y_query)
                print("✓ Made column y nullable")
            
            # Create index on grid coordinates for faster queries
            check_gx_index = text("""
                SELECT indexname 
                FROM pg_indexes 
                WHERE tablename='heatmap_data' 
                AND indexname='idx_heatmap_data_grid_coords'
            """)
            result = connection.execute(check_gx_index)
            
            if result.fetchone() is None:
                create_index_query = text("""
                    CREATE INDEX idx_heatmap_data_grid_coords 
                    ON heatmap_data(camera_id, gx, gy)
                """)
                connection.execute(create_index_query)
                print("✓ Created index on grid coordinates")
            else:
                print("⊘ Index already exists: idx_heatmap_data_grid_coords")
            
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
    print("Starting migration: Adding grid coordinates and track_id to heatmap_data table...")
    print("=" * 70)
    migrate()
    print("=" * 70)

