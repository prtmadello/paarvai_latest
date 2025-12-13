import numpy as np
import faiss
import json
import os
from typing import Tuple, Optional, Dict, List
from datetime import datetime, timedelta, time as dt_time
import threading
import time
from collections import deque
from ai_service.utils.logger import get_logger

logger = get_logger(__name__)

class IdentityManager:
    def __init__(self, database_url: str, registered_threshold: float = 0.45, 
                 unknown_threshold: float = 0.6, storage_dir: str = None):
        self.database_url = database_url
        self.registered_threshold = registered_threshold
        self.unknown_threshold = unknown_threshold
        
        if storage_dir is None:
            ai_service_dir = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
            storage_dir = os.path.join(ai_service_dir, "storage")
        self.storage_dir = storage_dir
        os.makedirs(self.storage_dir, exist_ok=True)
        
        self.visitor_map_path = os.path.join(self.storage_dir, "visitor_map.json")
        self.faiss_index_path = os.path.join(self.storage_dir, "faiss_index.bin")
        
        self.registered_embeddings = None
        self.registered_metadata = []
        self.visitor_faiss_index = None
        self.visitor_map = {}
        self.next_visitor_id = 1
        self.seen_identities = {}
        
        # Recent faces cache for matching
        self.recent_faces = []
        self.similarity_threshold = 0.43
        
        # Blocked persons cache
        self.blocked_persons_cache = {}
        
        self._load_registered_persons()
        self._load_visitor_index()
        self._start_daily_reset_thread()
    
    def _load_registered_persons(self):
        if not self.database_url:
            return
        
        try:
            from ai_service.core.support_ware.db_loader import DatabaseEmbeddingLoader
            loader = DatabaseEmbeddingLoader(self.database_url)
            embeddings, metadata = loader.load_all_embeddings()
            
            if embeddings is not None and metadata is not None and len(embeddings) > 0:
                self.registered_embeddings = embeddings.astype('float32')
                self.registered_metadata = metadata
                logger.info(f"Loaded {len(embeddings)} registered persons from database")
            else:
                self.registered_embeddings = np.array([], dtype=np.float32).reshape(0, 512)
                logger.info("No registered persons found in database")
        except Exception as e:
            logger.error(f"Error loading registered persons: {e}")
            self.registered_embeddings = np.array([], dtype=np.float32).reshape(0, 512)
    
    def _load_visitor_index(self):
        if os.path.exists(self.faiss_index_path):
            try:
                self.visitor_faiss_index = faiss.read_index(self.faiss_index_path)
                logger.info(f"Loaded visitor FAISS index with {self.visitor_faiss_index.ntotal} entries")
            except Exception as e:
                logger.error(f"Error loading visitor FAISS index: {e}")
                self._init_visitor_index()
        else:
            self._init_visitor_index()
            logger.info("Created new visitor FAISS index (empty)")
        
        if os.path.exists(self.visitor_map_path):
            try:
                with open(self.visitor_map_path, 'r') as f:
                    self.visitor_map = json.load(f)
                if self.visitor_map:
                    visitor_ids = [int(k.split('_')[1]) for k in self.visitor_map.values() if k.startswith('visitor_')]
                    if visitor_ids:
                        max_id = max(visitor_ids)
                        self.next_visitor_id = max_id + 1
                logger.info(f"Loaded visitor map with {len(self.visitor_map)} entries")
            except Exception as e:
                logger.error(f"Error loading visitor map: {e}")
                self.visitor_map = {}
        else:
            logger.info("No existing visitor map found, starting fresh")
    
    def _init_visitor_index(self):
        dimension = 512
        self.visitor_faiss_index = faiss.IndexFlatL2(dimension)
        self.visitor_map = {}
        self.next_visitor_id = 1
    
    def _save_visitor_index(self):
        try:
            if self.visitor_faiss_index and self.visitor_faiss_index.ntotal > 0:
                faiss.write_index(self.visitor_faiss_index, self.faiss_index_path)
            if self.visitor_map:
                with open(self.visitor_map_path, 'w') as f:
                    json.dump(self.visitor_map, f)
        except Exception as e:
            logger.error(f"Error saving visitor index: {e}")
    
    def _cosine_similarity(self, emb1: np.ndarray, emb2: np.ndarray) -> float:
        emb1_norm = emb1 / (np.linalg.norm(emb1) + 1e-8)
        emb2_norm = emb2 / (np.linalg.norm(emb2) + 1e-8)
        return np.dot(emb1_norm, emb2_norm)
    
    def match_registered(self, embedding: np.ndarray) -> Optional[Tuple[str, str, str]]:
        if self.registered_embeddings is None or len(self.registered_embeddings) == 0:
            return None
        
        embedding = embedding.flatten().astype('float32')
        embedding_norm = embedding / (np.linalg.norm(embedding) + 1e-8)
        
        registered_norms = self.registered_embeddings / (np.linalg.norm(self.registered_embeddings, axis=1, keepdims=True) + 1e-8)
        similarities = np.dot(registered_norms, embedding_norm)
        best_idx = np.argmax(similarities)
        best_similarity = float(similarities[best_idx])
        
        if best_similarity > self.registered_threshold:
            metadata = self.registered_metadata[best_idx]
            person_id = metadata.get("person_id", "")
            name = metadata.get("name", "Unknown")
            role = metadata.get("role", "unknown")
            status = metadata.get("status", "active")
            category = "blocked" if status == "blocked" else role
            return (person_id, name, category)
        
        return None
    
    def match_unknown(self, embedding: np.ndarray) -> Optional[str]:
        if self.visitor_faiss_index is None or self.visitor_faiss_index.ntotal == 0:
            logger.debug(f"FAISS index empty or None (ntotal={self.visitor_faiss_index.ntotal if self.visitor_faiss_index else 'None'})")
            return None
        
        embedding = embedding.flatten().astype('float32')
        embedding_norm = embedding / (np.linalg.norm(embedding) + 1e-8)
        
        distances, indices = self.visitor_faiss_index.search(embedding_norm.reshape(1, -1), 1)
        distance = float(distances[0][0])
        faiss_idx = int(indices[0][0])
        
        logger.debug(f"FAISS Search: distance={distance:.6f}, faiss_idx={faiss_idx}, threshold={self.unknown_threshold}, total_entries={self.visitor_faiss_index.ntotal}")
        
        if distance < self.unknown_threshold:
            visitor_id = self.visitor_map.get(str(faiss_idx))
            if visitor_id:
                if distance < 0.001:
                    logger.debug(f"FAISS Exact Match: distance={distance:.6f}, matched visitor_id={visitor_id} (same embedding)")
                else:
                    logger.debug(f"FAISS Match: distance={distance:.6f} < threshold={self.unknown_threshold}, matched visitor_id={visitor_id}")
                return visitor_id
            else:
                logger.warning(f"FAISS Match found but visitor_id not in map: faiss_idx={faiss_idx}, map_keys={list(self.visitor_map.keys())[:5]}")
        else:
            logger.debug(f"FAISS No Match: distance={distance:.6f} >= threshold={self.unknown_threshold}")
        
        return None
    
    def add_unknown(self, embedding: np.ndarray) -> str:
        embedding = embedding.flatten().astype('float32')
        embedding_norm = embedding / (np.linalg.norm(embedding) + 1e-8)
        
        visitor_id = f"visitor_{self.next_visitor_id}"
        self.next_visitor_id += 1
        
        if self.visitor_faiss_index is None:
            self._init_visitor_index()
        
        faiss_idx = self.visitor_faiss_index.ntotal
        self.visitor_faiss_index.add(embedding_norm.reshape(1, -1))
        self.visitor_map[str(faiss_idx)] = visitor_id
        
        self._save_visitor_index()
        
        logger.info(f"New Visitor Added: visitor_id={visitor_id}, faiss_idx={faiss_idx}, total_visitors={self.visitor_faiss_index.ntotal}")
        
        return visitor_id
    
    def _check_similarity_to_seen(self, embedding: np.ndarray, seen_identities: dict, seen_embeddings: dict, threshold: float = 0.5) -> Optional[str]:
        if not seen_identities or not seen_embeddings:
            return None
        
        embedding_norm = embedding / (np.linalg.norm(embedding) + 1e-8)
        
        for identity_id, stored_embedding in seen_embeddings.items():
            stored_norm = stored_embedding / (np.linalg.norm(stored_embedding) + 1e-8)
            distance = np.linalg.norm(embedding_norm - stored_norm)
            
            if distance < threshold:
                return identity_id
        
        return None
    
    def get_identity(self, embedding: np.ndarray, seen_identities: dict = None, seen_embeddings: dict = None) -> Tuple[str, str, str, bool]:
        embedding = embedding.flatten().astype('float32')
        
        registered_match = self.match_registered(embedding)
        if registered_match:
            person_id, name, category = registered_match
            identity_id = person_id
            is_new_in_session = identity_id not in seen_identities if seen_identities else True
            return (identity_id, name, category, is_new_in_session)
        
        unknown_match = self.match_unknown(embedding)
        if unknown_match:
            similar_identity = self._check_similarity_to_seen(embedding, seen_identities, seen_embeddings, threshold=0.5)
            
            if similar_identity and similar_identity != unknown_match:
                logger.debug(f"Same person detected: {unknown_match} is similar to already-seen {similar_identity}, using {similar_identity}")
                is_new_in_session = False
                return (similar_identity, "Unknown", "visitor", is_new_in_session)
            
            is_new_in_session = unknown_match not in seen_identities if seen_identities else True
            if is_new_in_session:
                logger.debug(f"Matched existing visitor {unknown_match} - FIRST TIME in this session (will count)")
            else:
                logger.debug(f"Matched existing visitor {unknown_match} - ALREADY SEEN in this session (not counting)")
            return (unknown_match, "Unknown", "visitor", is_new_in_session)
        
        similar_identity = self._check_similarity_to_seen(embedding, seen_identities, seen_embeddings, threshold=0.5)
        if similar_identity:
            logger.debug(f"New embedding is similar to already-seen {similar_identity}, using {similar_identity}")
            is_new_in_session = False
            return (similar_identity, "Unknown", "visitor", is_new_in_session)
        
        visitor_id = self.add_unknown(embedding)
        is_new_in_session = visitor_id not in seen_identities if seen_identities else True
        return (visitor_id, "Unknown", "visitor", is_new_in_session)
    
    def _reset_visitor_data(self):
        logger.info("Resetting visitor data (daily reset)")
        self.visitor_faiss_index = None
        self.visitor_map = {}
        self.next_visitor_id = 1
        self.seen_identities = {}
        self._init_visitor_index()
        
        if os.path.exists(self.faiss_index_path):
            try:
                os.remove(self.faiss_index_path)
            except:
                pass
        
        if os.path.exists(self.visitor_map_path):
            try:
                os.remove(self.visitor_map_path)
            except:
                pass
        
        logger.info("Visitor data reset complete")
    
    def _start_daily_reset_thread(self):
        def reset_at_midnight():
            while True:
                now = datetime.now()
                midnight = datetime.combine(now.date() + timedelta(days=1), dt_time(0, 0, 0))
                seconds_until_midnight = (midnight - now).total_seconds()
                
                time.sleep(seconds_until_midnight)
                self._reset_visitor_data()
        
        thread = threading.Thread(target=reset_at_midnight, daemon=True)
        thread.start()
    
    def is_person_blocked(self, person_id: str, recognized_name: str = None) -> bool:

        if not self.database_url:
            return False
        
        cache_key = person_id if person_id else recognized_name
        if cache_key in self.blocked_persons_cache:
            return self.blocked_persons_cache[cache_key]
        
        try:
            from sqlalchemy import create_engine, text
            from sqlalchemy.orm import sessionmaker
            
            engine = create_engine(self.database_url, pool_pre_ping=True)
            SessionLocal = sessionmaker(bind=engine)
            db = SessionLocal()
            
            try:
                if person_id and person_id.startswith("person_"):
                    is_blocked = False
                else:
                    if person_id:
                        # Try to convert to UUID
                        try:
                            import uuid as uuid_lib
                            person_uuid = uuid_lib.UUID(person_id) if isinstance(person_id, str) else person_id
                            query = text("""
                                SELECT status, metadata 
                                FROM person_details 
                                WHERE id = :person_id
                            """)
                            result = db.execute(query, {"person_id": person_uuid})
                        except (ValueError, TypeError):
                            # Invalid UUID format, try by name instead
                            is_blocked = False
                            self.blocked_persons_cache[cache_key] = False
                            return False
                    elif recognized_name:
                        query = text("""
                            SELECT status, metadata 
                            FROM person_details 
                            WHERE person_name = :name
                        """)
                        result = db.execute(query, {"name": recognized_name})
                    else:
                        is_blocked = False
                        self.blocked_persons_cache[cache_key] = False
                        return False
                    
                    row = result.fetchone()
                    if row:
                        status = row[0]
                        metadata = row[1] if row[1] else {}
                        
                        # Check status field or metadata
                        is_blocked = (
                            status == "blocked" or 
                            (isinstance(metadata, dict) and metadata.get("is_blocked") == True)
                        )
                    else:
                        is_blocked = False
                
                # Cache the result
                self.blocked_persons_cache[cache_key] = is_blocked
                return is_blocked
                
            finally:
                db.close()
        except Exception as e:
            logger.error(f"Error checking blocked status: {e}")
            return False
    
    def match_recent_face(self, embedding: np.ndarray, centroid: Tuple[float, float], 
                         current_time: datetime, similarity_threshold: float = None) -> Optional[str]:

        if similarity_threshold is None:
            similarity_threshold = self.similarity_threshold
        
        embedding_norm = embedding / (np.linalg.norm(embedding) + 1e-8)
        cx, cy = centroid
        
        for recent in self.recent_faces:
            if (current_time - recent["last_seen"]).total_seconds() >= 3.0:
                continue
            
            recent_emb_norm = recent["embedding"] / (np.linalg.norm(recent["embedding"]) + 1e-8)
            similarity = np.dot(embedding_norm, recent_emb_norm)
            
            if similarity <= similarity_threshold:
                continue
            
            recent_cx, recent_cy = recent["centroid"]
            distance = np.sqrt((cx - recent_cx)**2 + (cy - recent_cy)**2)
            
            if distance < 80:
                return recent["identity_id"]
        
        return None
    
    def update_recent_faces(self, embedding: np.ndarray, centroid: Tuple[float, float], 
                           current_time: datetime, identity_id: str):

        embedding_norm = embedding / (np.linalg.norm(embedding) + 1e-8)
        
        for i, recent in enumerate(self.recent_faces):
            if recent["identity_id"] == identity_id:
                self.recent_faces[i] = {
                    "embedding": embedding_norm,
                    "centroid": centroid,
                    "last_seen": current_time,
                    "identity_id": identity_id
                }
                return
        
        self.recent_faces.append({
            "embedding": embedding_norm,
            "centroid": centroid,
            "last_seen": current_time,
            "identity_id": identity_id
        })
        
        cutoff_time = current_time - timedelta(seconds=3)
        self.recent_faces[:] = [rf for rf in self.recent_faces if rf["last_seen"] > cutoff_time]

