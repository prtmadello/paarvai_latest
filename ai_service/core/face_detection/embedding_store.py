import faiss
import numpy as np
from ai_service.utils.logger import get_logger

logger = get_logger(__name__)


class EmbeddingStore:
    def __init__(self, index_path, metadata_path):
        try:
            self.index = faiss.read_index(index_path)
            logger.info(f"EmbeddingStore - __init__ - Successfully loaded FAISS index from {index_path}")
        except Exception as e:
            logger.error(f"EmbeddingStore - __init__ - Failed to load FAISS index from {index_path}: {e}")
            raise
        
        try:
            self.metadata = np.load(metadata_path, allow_pickle=True).item()
            logger.info(f"EmbeddingStore - __init__ - Successfully loaded metadata from {metadata_path}")
        except Exception as e:
            logger.error(f"EmbeddingStore - __init__ - Failed to load metadata from {metadata_path}: {e}")
            raise

    def search(self, embedding, k=1):
        try:
            D, I = self.index.search(np.array([embedding]).astype('float32'), k)
            distance = D[0][0]
            
            if distance > 0.6:
                logger.warning(f"EmbeddingStore - search - Distance threshold exceeded: {distance:.4f} > 0.6, no match found")
                return None
            
            person_id = list(self.metadata.keys())[I[0][0]]
            result = self.metadata[person_id]
            logger.debug(f"EmbeddingStore - search - Match found: person_id={person_id}, distance={distance:.4f}")
            return result
        except IndexError as e:
            logger.error(f"EmbeddingStore - search - Index error during search: {e}")
            return None
        except KeyError as e:
            logger.error(f"EmbeddingStore - search - Key error accessing metadata: {e}")
            return None
        except Exception as e:
            logger.error(f"EmbeddingStore - search - Unexpected error during search: {e}")
            return None
