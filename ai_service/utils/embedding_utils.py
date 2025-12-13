import numpy as np
from collections import deque
from ai_service.utils.logger import get_logger

logger = get_logger(__name__)

class EmbeddingSmoother:

    def __init__(self, maxlen=8):
        self.track_embeddings = {}
        self.maxlen = maxlen
        logger.debug(f"EmbeddingSmoother - __init__ - Initialized with maxlen={maxlen}")
    
    def get_smoothed_embedding(self, track_id, new_embedding):
        try:
            if track_id not in self.track_embeddings:
                self.track_embeddings[track_id] = deque(maxlen=self.maxlen)
            
            self.track_embeddings[track_id].append(new_embedding.copy())
            
            if len(self.track_embeddings[track_id]) > 0:
                smoothed = np.mean(list(self.track_embeddings[track_id]), axis=0)
                norm = np.linalg.norm(smoothed)
                if norm > 1e-8:
                    smoothed = smoothed / norm
                return smoothed
            return new_embedding
        except Exception as e:
            logger.error(f"EmbeddingSmoother - get_smoothed_embedding - Error smoothing embedding for track_id={track_id}: {e}")
            return new_embedding
    
    def cleanup_inactive_tracks(self, active_track_ids):
        try:
            removed_count = 0
            for track_id in list(self.track_embeddings.keys()):
                if track_id not in active_track_ids:
                    del self.track_embeddings[track_id]
                    removed_count += 1
            
            if removed_count > 0:
                logger.debug(f"EmbeddingSmoother - cleanup_inactive_tracks - Removed {removed_count} inactive track(s), {len(self.track_embeddings)} active tracks remaining")
        except Exception as e:
            logger.error(f"EmbeddingSmoother - cleanup_inactive_tracks - Error cleaning up inactive tracks: {e}")

