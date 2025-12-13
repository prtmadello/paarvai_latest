import os
import numpy as np
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy import text


class DatabaseEmbeddingLoader:
    def __init__(self, database_url: str = None):
        if database_url is None:
            database_url = os.getenv(
                "DATABASE_URL",
                "postgresql://user:password@localhost:5432/paarvai_db"
            )
        self.engine = create_engine(database_url, pool_pre_ping=True)
        self.SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=self.engine)

    def load_all_embeddings(self):
        embeddings_list = []
        metadata_list = []

        db = self.SessionLocal()
        try:
            query = text("""
                SELECT 
                    pfe.id,
                    pfe.person_id,
                    pfe.embedding_vector,
                    pd.person_name,
                    pd.role,
                    pd.status
                FROM person_face_embeddings pfe
                LEFT JOIN person_details pd ON pfe.person_id = pd.id
            """)

            result = db.execute(query)

            for row in result:
                embedding = np.array(row.embedding_vector, dtype=np.float32)
                embeddings_list.append(embedding)
                metadata_list.append({
                    "name": row.person_name if row.person_name else "Unknown",
                    "person_id": str(row.person_id),
                    "role": row.role.value if hasattr(row.role, 'value') else str(row.role),
                    "status": row.status if row.status else "active"
                })

            db.close()

            if len(embeddings_list) == 0:
                return None, None

            embeddings_array = np.array(embeddings_list, dtype=np.float32)
            return embeddings_array, metadata_list

        except Exception as e:
            db.close()
            return None, None
