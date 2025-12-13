import cv2
import numpy as np
import faiss
from insightface.app import FaceAnalysis
import os
from ai_service.utils.logger import get_logger

logger = get_logger(__name__)

class FaceRecognizer:
    def __init__(self, threshold=0.45, database_url=None, embeddings=None, metadata=None):
        try:
            self.threshold = threshold
            self.app = FaceAnalysis(name="buffalo_l")
            self.app.prepare(ctx_id=0, det_size=(640, 640))
            logger.info(f"FaceRecognizer - __init__ - Initialized FaceAnalysis model with threshold={threshold}")
            
            if embeddings is not None and metadata is not None:
                logger.info(f"FaceRecognizer - __init__ - Building index from provided embeddings")
                self._build_index_from_embeddings(embeddings, metadata)
            else:
                logger.info(f"FaceRecognizer - __init__ - Loading index from database or file")
                self._load_index_from_database(database_url)
        except Exception as e:
            logger.error(f"FaceRecognizer - __init__ - Failed to initialize FaceRecognizer: {e}")
            raise
    
    def _build_index_from_embeddings(self, embeddings, metadata):
        try:
            if len(embeddings) == 0:
                self.index = None
                self.metadata = None
                logger.warning(f"FaceRecognizer - _build_index_from_embeddings - No embeddings provided, index set to None")
                return
            
            dimension = embeddings[0].shape[0]
            self.index = faiss.IndexFlatL2(dimension)
            embeddings_array = np.vstack(embeddings).astype('float32')
            self.index.add(embeddings_array)
            
            self.metadata = {}
            for idx, meta in enumerate(metadata):
                self.metadata[idx] = meta
            
            logger.info(f"FaceRecognizer - _build_index_from_embeddings - Successfully built index with {len(embeddings)} embeddings")
        except Exception as e:
            logger.error(f"FaceRecognizer - _build_index_from_embeddings - Failed to build index: {e}")
            self.index = None
            self.metadata = None
            raise
    
    def _load_index_from_database(self, database_url):
        try:
            if database_url:
                from ai_service.core.support_ware.db_loader import DatabaseEmbeddingLoader
                logger.debug(f"FaceRecognizer - _load_index_from_database - Attempting to load from database: {database_url}")
                loader = DatabaseEmbeddingLoader(database_url)
                embeddings, metadata = loader.load_all_embeddings()
                if embeddings is not None and metadata is not None:
                    logger.info(f"FaceRecognizer - _load_index_from_database - Loaded {len(embeddings)} embeddings from database")
                    self._build_index_from_embeddings(embeddings, metadata)
                    return
                else:
                    logger.warning(f"FaceRecognizer - _load_index_from_database - No embeddings found in database, trying file system")
            
            BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            INDEX_PATH = os.path.join(BASE_DIR, "models/embeddings/index.faiss")
            META_PATH = os.path.join(BASE_DIR, "models/embeddings/people.npy")
            
            if os.path.exists(INDEX_PATH):
                try:
                    self.index = faiss.read_index(INDEX_PATH)
                    self.metadata = np.load(META_PATH, allow_pickle=True).item()
                    logger.info(f"FaceRecognizer - _load_index_from_database - Successfully loaded index from file: {INDEX_PATH}")
                except Exception as e:
                    logger.error(f"FaceRecognizer - _load_index_from_database - Failed to load index from file: {e}")
                    self.index = None
                    self.metadata = None
            else:
                logger.warning(f"FaceRecognizer - _load_index_from_database - Index file not found at {INDEX_PATH}, index set to None")
                self.index = None
                self.metadata = None
        except Exception as e:
            logger.error(f"FaceRecognizer - _load_index_from_database - Unexpected error loading index: {e}")
            self.index = None
            self.metadata = None
    
    def detect(self, frame):
        try:
            faces = self.app.get(frame)
            logger.debug(f"FaceRecognizer - detect - Detected {len(faces)} faces in frame")
            return faces
        except Exception as e:
            logger.error(f"FaceRecognizer - detect - Error during face detection: {e}")
            return []
    
    def get_embedding(self, face):
        return face.normed_embedding
    
    def recognize(self, face_crop):
        try:
            faces = self.app.get(face_crop)
            if len(faces) == 0:
                logger.debug(f"FaceRecognizer - recognize - No faces detected in crop")
                return "Unknown"
            
            face = faces[0]
            emb = face.normed_embedding.reshape(1, -1).astype("float32")
            name = "Unknown"
            
            if self.index is not None:
                distances, indices = self.index.search(emb, 1)
                distance = distances[0][0]
                idx = indices[0][0]
                if distance < self.threshold:
                    name = self.metadata[idx]["name"]
                    logger.debug(f"FaceRecognizer - recognize - Recognized: {name}, distance={distance:.4f}, threshold={self.threshold}")
                else:
                    logger.debug(f"FaceRecognizer - recognize - Distance {distance:.4f} exceeds threshold {self.threshold}, returning Unknown")
            else:
                logger.warning(f"FaceRecognizer - recognize - Index is None, cannot recognize face")
            
            return name
        except Exception as e:
            logger.error(f"FaceRecognizer - recognize - Error during recognition: {e}")
            return "Unknown"
    
    def detect_and_identify(self, frame):
        try:
            faces = self.app.get(frame)
            logger.debug(f"FaceRecognizer - detect_and_identify - Detected {len(faces)} faces in frame")
            results = []
            
            for face in faces:
                try:
                    x1,y1,x2,y2 = face.bbox.astype(int)
                    emb = face.normed_embedding.reshape(1, -1).astype("float32")
                    name = "Unknown"
                    person_id = None
                    
                    if self.index is not None:
                        distances, indices = self.index.search(emb, 1)
                        distance = distances[0][0]
                        idx = indices[0][0]
                        if distance < self.threshold:
                            name = self.metadata[idx]["name"]
                            person_id = self.metadata[idx].get("person_id")
                            logger.debug(f"FaceRecognizer - detect_and_identify - Recognized: {name}, person_id={person_id}, distance={distance:.4f}")
                        else:
                            logger.debug(f"FaceRecognizer - detect_and_identify - Distance {distance:.4f} exceeds threshold {self.threshold}")
                    else:
                        logger.warning(f"FaceRecognizer - detect_and_identify - Index is None, cannot identify face")
                    
                    yaw = 0.0
                    if hasattr(face, 'pose') and face.pose is not None:
                        yaw = face.pose[0]
                    
                    landmarks = None
                    if hasattr(face, 'kps') and face.kps is not None:
                        kps = face.kps
                        if len(kps) >= 5:
                            landmarks = {
                                "left_eye": kps[0],
                                "right_eye": kps[1],
                                "nose": kps[2],
                                "left_mouth": kps[3],
                                "right_mouth": kps[4],
                                "yaw": yaw
                            }
                    
                    results.append({
                        "bbox": (x1,y1,x2,y2),
                        "name": name,
                        "embedding": emb,
                        "person_id": person_id,
                        "yaw": yaw,
                        "landmarks": landmarks
                    })
                except Exception as e:
                    logger.error(f"FaceRecognizer - detect_and_identify - Error processing face: {e}")
                    continue
            
            logger.debug(f"FaceRecognizer - detect_and_identify - Returning {len(results)} results")
            return results
        except Exception as e:
            logger.error(f"FaceRecognizer - detect_and_identify - Error during detection and identification: {e}")
            return []
    
    def add_embedding_to_index(self, embedding, name, person_id=None, role=None):
        try:
            if self.index is None:
                dimension = embedding.shape[1]
                self.index = faiss.IndexFlatL2(dimension)
                self.metadata = {}
                logger.info(f"FaceRecognizer - add_embedding_to_index - Created new index with dimension={dimension}")
            
            embedding_flat = embedding.flatten().astype('float32')
            idx = self.index.ntotal
            self.index.add(embedding_flat.reshape(1, -1))
            self.metadata[idx] = {
                "name": name,
                "person_id": person_id,
                "role": role
            }
            logger.info(f"FaceRecognizer - add_embedding_to_index - Added embedding for {name} (person_id={person_id}, role={role}) at index {idx}")
        except Exception as e:
            logger.error(f"FaceRecognizer - add_embedding_to_index - Failed to add embedding for {name}: {e}")
            raise
