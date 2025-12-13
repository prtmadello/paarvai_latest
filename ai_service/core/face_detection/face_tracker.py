import numpy as np
import time
from collections import deque
from typing import Dict, Tuple, Optional
from ai_service.utils.logger import get_logger

logger = get_logger(__name__)


class FaceTracker:
    def __init__(
            self,
            similarity_threshold=0.55,  # if high = more strict match (prithvi)
            cosine_distance_threshold=0.45,  # if low = more strict match
            forget_time=8,
            embedding_history_size=6,
            recent_memory_seconds=4
    ):
        self.similarity_threshold = similarity_threshold
        self.cosine_distance_threshold = cosine_distance_threshold
        self.forget_time = forget_time
        self.embedding_history_size = embedding_history_size
        self.recent_memory_seconds = recent_memory_seconds

        self.seen_faces: Dict[str, Dict] = {}
        self.last_seen: Dict[str, float] = {}
        self.face_embeddings = None
        self.face_ids = []
        self.total_unique_faces = 0
        self.embedding_history: Dict[str, deque] = {}
        self.previous_embeddings: Dict[str, np.ndarray] = {}
        self.recent_face_cache: Dict[str, Tuple[Tuple[float, float], float]] = {}
        
        logger.info(f"FaceTracker - __init__ - Initialized with similarity_threshold={similarity_threshold}, cosine_distance_threshold={cosine_distance_threshold}, forget_time={forget_time}s")

    def _cosine_similarity(self, emb1, emb2):
        return np.dot(emb1, emb2) / (np.linalg.norm(emb1) * np.linalg.norm(emb2) + 1e-8)

    def _cosine_distance(self, emb1, emb2):
        return 1 - self._cosine_similarity(emb1, emb2)

    def _smooth_embedding(self, face_id, embedding):
        embedding = embedding.flatten()
        if face_id not in self.previous_embeddings:
            norm = np.linalg.norm(embedding)
            return embedding / (norm + 1e-8)

        prev = self.previous_embeddings[face_id]
        smoothed = prev * 0.85 + embedding * 0.15
        smoothed /= np.linalg.norm(smoothed) + 1e-8
        return smoothed

    def _find_matching_face(self, embedding):
        if self.face_embeddings is None or len(self.face_embeddings) == 0:
            logger.debug(f"FaceTracker - _find_matching_face - No known faces to match against")
            return None

        embedding = embedding.flatten()
        best_id = None
        best_distance = float("inf")

        for idx, face_id in enumerate(self.face_ids):
            known = self.face_embeddings[idx].flatten()
            dist = self._cosine_distance(embedding, known)

            if dist < best_distance:
                best_distance = dist
                best_id = face_id

        if best_distance <= self.cosine_distance_threshold:
            logger.debug(f"FaceTracker - _find_matching_face - Match found: {best_id}, distance={best_distance:.4f}, threshold={self.cosine_distance_threshold}")
            return best_id
        
        logger.debug(f"FaceTracker - _find_matching_face - No match found: best_distance={best_distance:.4f} > threshold={self.cosine_distance_threshold}")
        return None

    def process_face(
            self,
            embedding: np.ndarray,
            recognized_name: Optional[str] = None,
            face_center: Optional[Tuple[float, float]] = None,
            yaw: float = 0.0
    ) -> Tuple[Optional[str], bool]:

        now = time.time()
        embedding = embedding.flatten()

        if face_center:
            _, y = face_center
            if y < 0.18 or y > 0.82:
                logger.debug(f"FaceTracker - process_face - Face filtered out: vertical position {y:.2f} outside valid range [0.18, 0.82]")
                return None, False

        # Relaxed yaw threshold to allow faces not looking directly at camera
        if abs(yaw) > 55:
            logger.debug(f"FaceTracker - process_face - Face filtered out: yaw angle {yaw:.1f}° exceeds threshold 55°")
            return None, False

        # Remove expired faces
        expired_count = 0
        for fid in list(self.last_seen.keys()):
            if now - self.last_seen[fid] > self.forget_time:
                idx = self.face_ids.index(fid)
                self.face_ids.pop(idx)
                self.face_embeddings = np.delete(self.face_embeddings, idx, axis=0)

                del self.seen_faces[fid]
                del self.last_seen[fid]
                self.embedding_history.pop(fid, None)
                self.previous_embeddings.pop(fid, None)
                self.recent_face_cache.pop(fid, None)
                expired_count += 1
        
        if expired_count > 0:
            logger.debug(f"FaceTracker - process_face - Removed {expired_count} expired face(s) (forget_time={self.forget_time}s)")

        if face_center:
            for cached_id, (cached_cent, cached_ts) in list(self.recent_face_cache.items()):
                if now - cached_ts < self.recent_memory_seconds:
                    dist = np.linalg.norm(np.array(face_center) - np.array(cached_cent))
                    if dist < 80:
                        self.last_seen[cached_id] = now
                        return cached_id, False

        if recognized_name and recognized_name != "Unknown":
            if recognized_name in self.face_ids:
                face_id = recognized_name
                self.last_seen[face_id] = now
                self.previous_embeddings[face_id] = self._smooth_embedding(face_id, embedding)
                if face_center:
                    self.recent_face_cache[face_id] = (face_center, now)
                return face_id, False

        known_id = self._find_matching_face(embedding)
        if known_id:
            self.last_seen[known_id] = now
            self.previous_embeddings[known_id] = self._smooth_embedding(known_id, embedding)
            if face_center:
                self.recent_face_cache[known_id] = (face_center, now)
            logger.debug(f"FaceTracker - process_face - Matched existing face: {known_id}")
            return known_id, False

        new_id = recognized_name if (
                    recognized_name and recognized_name != "Unknown") else f"person_{self.total_unique_faces + 1}"
        self.total_unique_faces += 1
        logger.info(f"FaceTracker - process_face - New face created: {new_id} (total_unique_faces={self.total_unique_faces})")

        normalized = embedding / (np.linalg.norm(embedding) + 1e-8)

        self.seen_faces[new_id] = {"embedding": normalized, "created": now}
        self.last_seen[new_id] = now
        self.embedding_history[new_id] = deque([normalized], maxlen=self.embedding_history_size)
        self.previous_embeddings[new_id] = normalized.copy()

        if self.face_embeddings is None:
            self.face_embeddings = normalized.reshape(1, -1)
        else:
            self.face_embeddings = np.vstack([self.face_embeddings, normalized.reshape(1, -1)])
        self.face_ids.append(new_id)

        if face_center:
            self.recent_face_cache[new_id] = (face_center, now)

        return new_id, True
