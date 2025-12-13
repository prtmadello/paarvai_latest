from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
import os
from urllib.parse import quote_plus

db_user = os.getenv("DB_USER", "postgres")
db_password = os.getenv("DB_PASSWORD", "#paarvai2023")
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
    engine = create_engine(DATABASE_URL, pool_pre_ping=True)
    
    with engine.connect() as connection:
        trans = connection.begin()
        try:
            check_query = text("""
                SELECT table_name 
                FROM information_schema.tables 
                WHERE table_name='heatmap_data'
            """)
            result = connection.execute(check_query)
            
            if result.fetchone() is None:
                create_query = text("""
                    CREATE TABLE heatmap_data (
                        id UUID PRIMARY KEY,
                        x FLOAT NOT NULL,
                        y FLOAT NOT NULL,
                        t FLOAT NOT NULL,
                        timestamp TIMESTAMP NOT NULL,
                        camera_id VARCHAR(100) NOT NULL,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL
                    )
                """)
                connection.execute(create_query)
                print("✓ Created table: heatmap_data")
                
                index_query = text("""
                    CREATE INDEX idx_heatmap_data_camera_id ON heatmap_data(camera_id);
                    CREATE INDEX idx_heatmap_data_timestamp ON heatmap_data(timestamp);
                """)
                connection.execute(index_query)
                print("Created indexes on heatmap_data")
            else:
                print("Table already exists: heatmap_data")
            
            trans.commit()
            print("\nMigration completed successfully!")
            
        except Exception as e:
            trans.rollback()
            print(f"\nMigration failed: {e}")
            raise
    
    engine.dispose()

if __name__ == "__main__":
    print("Starting migration: Creating heatmap_data table...")
    migrate()

