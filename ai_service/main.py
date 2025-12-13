#!/usr/bin/env python3
"""
Unified ai_service entrypoint — merged and reconciled from camera_main.py and main.py.

Features:
- Supports multiple source modes concurrently: camera (RTSP/NVR), video file, CSV, generic stream.
- Spawns one SourceProcessor thread per source (multi-camera, multi-video, multi-csv).
- Retains common logic from both originals: human/vehicle/face detection, tracking, embedding smoothing,
  CSV export, video export, DB updates, Kafka publishing, obstruction checks and reconnection logic.
- Backwards-compatible config usage: camera list from camera_config, single-mode sources via config general.input_mode.
- Graceful shutdown handling and per-source restart on thread death.
- Uses existing ai_service utilities (config_loader, detectors, identity manager, kafka producer, obstruction detector).
"""

import os
import time
import threading
import traceback
from datetime import datetime
from typing import Dict, List, Optional

import cv2
import numpy as np

# Core AI components (existing codebase)
from ai_service.core.face_detection.video_stream import VideoStream
from ai_service.core.face_detection.face_recognition import FaceRecognizer
from ai_service.core.face_detection.gender_classifier import GenderClassifier
from ai_service.core.identity_manager import IdentityManager

from ai_service.core.human_detection.human_detector import HumanDetector
from ai_service.core.human_detection.human_tracker import HumanTracker
from ai_service.core.vehicle_detection.vehicle_detector import VehicleDetector

from ai_service.core.support_ware.camera_obstruction import CameraObstructionDetector, monitor_all_cameras

from ai_service.utils.config_loader import load_config, load_database_config, load_camera_config, get_camera_source
from ai_service.utils.embedding_utils import EmbeddingSmoother
from ai_service.utils.face_validation import is_face_valid_for_recognition, are_landmarks_visible
from ai_service.utils.face_track_matcher import match_face_to_track
from ai_service.utils.logger import get_logger
from ai_service.utils.csv_manager import get_shared_csv_manager, close_shared_csv_manager

from ai_service.kafka.producer import EventProducer

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
logger = get_logger(__name__)

# Load configs
config = load_config()
db_config = load_database_config()
camera_config = load_camera_config()

FRAME_SKIP = config.get("frame_skip", 1)
SIMILARITY_THRESHOLD = config.get("similarity_threshold", 0.43)

# Default camera task mapping (preserved from camera_main)
HUMAN_DETECTION_CAMERAS = config.get("human_detection_cameras", ["camera_2", "camera_3", "camera_4", "camera_5"])
VEHICLE_DETECTION_CAMERAS = config.get("vehicle_detection_cameras", ["camera_6"])
FACE_RECOGNITION_CAMERAS = config.get("face_recognition_cameras", ["camera_7", "camera_8"])
FACE_RECOGNITION_EXIT_CAMERAS = config.get("face_recognition_exit_cameras", ["camera_8"])


# Shared heavy components per-process will be created per SourceProcessor to keep isolation if needed.

# Utility helpers
def make_output_dirs():
    out = os.path.join(BASE_DIR, "output")
    os.makedirs(out, exist_ok=True)
    face_dir = os.path.join(out, "face_images")
    return out, face_dir


# SourceProcessor: unified processor for a single input source (camera/video/csv/nvr)
class SourceProcessor:
    def __init__(self,
                 source_id: str,
                 source_url: str,
                 source_location: str = "Unknown",
                 task: Optional[str] = None,
                 store_face: bool = False,
                 frame_skip: int = FRAME_SKIP,
                 vehicle_detection_interval_seconds: float = 0):
        """
        source_id: logical id (e.g., camera_7 or video_01)
        source_url: RTSP, file path, or any VideoStream source understood by VideoStream
        task: optional explicit task: one of "human_detection", "vehicle_detection", "face_recognition", or "none"
        """
        self.source_id = source_id
        self.source_url = source_url
        self.location = source_location
        self.task = task or self._infer_task_from_id(source_id)
        self.store_face = store_face
        self.frame_skip = frame_skip
        self.vehicle_detection_interval_seconds = vehicle_detection_interval_seconds
        self.last_vehicle_detection_time = None  # Track last time vehicle detection ran
        logger.info(f"{self.source_id}: Initialized with frame_skip={self.frame_skip}, task={self.task}, vehicle_detection_interval={self.vehicle_detection_interval_seconds}s")
        
        # Detect if source is a video file (not RTSP/camera stream)
        self.is_video_file = False
        if not source_url.startswith(("rtsp://", "http://", "https://")):
            # Try to resolve path (absolute or relative to BASE_DIR)
            if os.path.isabs(source_url):
                abs_path = source_url
            else:
                abs_path = os.path.join(BASE_DIR, source_url)
            if os.path.isfile(abs_path):
                self.is_video_file = True
                # Update source_url to use absolute path so VideoStream can find it
                self.source_url = abs_path

        # State
        self.running = False
        self.thread: Optional[threading.Thread] = None
        self.frame_count = 0
        self.fps = config.get("default_fps", 30)  # Will be updated when video is opened
        self.reconnect_delay = config.get("reconnect_delay", 5)

        # Per-source caches/state
        self.seen_identities: Dict[str, dict] = {}
        self.seen_embeddings: Dict[str, np.ndarray] = {}
        self.track_identity_map: Dict[int, str] = {}
        self.recognized_tracks: set = set()  # Track IDs that have been recognized (in track mode)
        self.seen_vehicles: Dict[str, dict] = {}
        self.embedding_smoother = EmbeddingSmoother(maxlen=8)
        
        # Latest detection counts for video display
        self.latest_tracked_humans_count = 0
        self.latest_vehicle_detections_count = 0
        # Store latest detections for video annotation
        self.latest_tracked_humans = []
        self.latest_face_results = []
        self.latest_face_annotations = []  # Store face info with name and gender for drawing
        self.latest_vehicle_detections = []

        # Vehicle dedup constants
        self.VEHICLE_DEDUP_DISTANCE = config.get("vehicle_dedup_distance", 100)
        self.VEHICLE_DEDUP_TIME = config.get("vehicle_dedup_time", 5.0)

        # Failure counters
        self.consecutive_frame_failures = 0
        self.max_consecutive_failures = config.get("max_consecutive_frame_failures", 10)
        self.consecutive_connection_failures = 0
        self.max_consecutive_connection_failures = config.get("max_consecutive_connection_failures", 3)

        # Exports
        self.video_export = config.get("video_export", False)
        self.face_csv_export = config.get("face_csv_export", False)
        self.human_csv_export = config.get("human_csv_export", False)
        self.video_writer = None
        self.csv_manager = None

        # Producer and obstruction detector (per-source)
        self.producer = EventProducer()
        obstruction_threshold = config.get("obstruction_threshold", 0.70)  # Default to 0.70 to reduce false positives
        self.obstruction_detector = CameraObstructionDetector(obstruction_threshold=obstruction_threshold, enabled=True)
        self.obstruction_check_interval = config.get("obstruction_check_interval", 30)

        # Setup output dirs if needed
        out_dir, face_dir = make_output_dirs()
        if self.store_face:
            os.makedirs(face_dir, exist_ok=True)
            self.face_images_dir = face_dir
            logger.info(f"{self.source_id}: face storage enabled -> {self.face_images_dir}")

        # Use shared CSV manager for day-based files (initialize before detectors to read max track_id)
        if self.face_csv_export or self.human_csv_export:
            self.csv_manager = get_shared_csv_manager(out_dir)
            if self.face_csv_export:
                logger.info(f"{self.source_id}: face CSV enabled (shared day-based file)")
            if self.human_csv_export:
                logger.info(f"{self.source_id}: human CSV enabled (shared day-based file)")

        # Initialize line crossing state for camera_7
        self.line_crossing_enabled = False
        self.line_a = None
        self.line_b = None
        self.previous_side = {}  # track_id -> side (1 or -1)
        self.person_state = {}  # track_id -> is_inside (True/False)
        self.entry_count = 0
        self.exit_count = 0
        self._init_line_crossing_config()
        
        # Initialize detectors based on task (after CSV manager is ready)
        self._init_detectors_and_models()

    def _infer_task_from_id(self, source_id: str) -> str:
        if source_id in HUMAN_DETECTION_CAMERAS:
            return "human_detection"
        if source_id in VEHICLE_DETECTION_CAMERAS:
            return "vehicle_detection"
        if source_id in FACE_RECOGNITION_CAMERAS:
            return "face_recognition"
        return "none"
    
    def _init_line_crossing_config(self):
        """Initialize line crossing configuration for camera_7"""
        if self.source_id == "camera_7":
            # Try to get line config from sources list (for video mode)
            sources = config.get("sources", [])
            line_config = None
            for source in sources:
                if source.get("id") == "camera_7":
                    line_config = source.get("line_crossing", {})
                    break
            
            # If not found in sources list, try cameras.yml (for camera mode)
            if not line_config or not line_config.get("enabled", False):
                camera_list = camera_config.get("cameras", camera_config.get("camera", []))
                for cam in camera_list:
                    if cam.get("id") == "camera_7":
                        line_config = cam.get("line_crossing", {})
                        break
            
            # Apply line crossing config if enabled
            if line_config and line_config.get("enabled", False):
                self.line_crossing_enabled = True
                line_a = line_config.get("line_a", [854, 861])  # Default from log
                line_b = line_config.get("line_b", [1167, 769])   # Default from log
                self.line_a = tuple(line_a)
                self.line_b = tuple(line_b)
                logger.info(f"{self.source_id}: Line crossing enabled - Line A: {self.line_a}, Line B: {self.line_b}")
    
    def _line_side(self, A, B, P):
        """Calculate which side of line AB point P is on
        Returns: positive if P is on one side, negative if on the other
        """
        return (B[0] - A[0]) * (P[1] - A[1]) - (B[1] - A[1]) * (P[0] - A[0])

    def _init_detectors_and_models(self):
        # Create per-processor models to avoid global cross-talk
        database_url = db_config.get("database_url") or os.getenv("DATABASE_URL")
        self.fr = None
        self.identity_manager = None
        self.gender_model = None
        self.human_detector = None
        self.human_tracker = None
        self.vehicle_detector = None

        if self.task == "human_detection":
            self.human_detector = HumanDetector(conf_threshold=config.get("human_conf_threshold", 0.45))
            # Get max track_id from CSV to continue from where we left off
            initial_next_id = 1
            if self.csv_manager:
                max_track_id = self.csv_manager.get_max_track_id()
                if max_track_id > 0:
                    initial_next_id = max_track_id + 1
                    logger.info(f"{self.source_id}: Resuming from track_id {initial_next_id} (max from CSV: {max_track_id})")
            self.human_tracker = HumanTracker(
                iou_threshold=0.3,
                max_disappeared=30,
                max_distance=0.5,
                feature_history_size=5,
                initial_next_id=initial_next_id
            )
            # For video files, also initialize face recognition if face CSV export is enabled
            if self.is_video_file and self.face_csv_export:
                database_url = db_config.get("database_url") or os.getenv("DATABASE_URL")
                self.fr = FaceRecognizer(threshold=config.get("fr_threshold", 0.45), database_url=database_url)
                self.identity_manager = IdentityManager(
                    database_url=database_url,
                    registered_threshold=config.get("registered_threshold", 0.45),
                    unknown_threshold=config.get("unknown_threshold", 0.85)
                )
                gender_model_path = os.path.join(BASE_DIR, "models", "genderage.onnx")
                self.gender_model = GenderClassifier(os.path.abspath(gender_model_path))
                # Initialize caches for face recognition
                self.seen_identities: Dict[str, dict] = {}
                self.seen_embeddings: Dict[str, np.ndarray] = {}
                self.track_identity_map: Dict[int, str] = {}
                self.embedding_smoother = EmbeddingSmoother(maxlen=8)
                # Update human tracker with max track_id if available
                if self.csv_manager:
                    max_track_id = self.csv_manager.get_max_track_id()
                    if max_track_id > 0:
                        self.human_tracker.next_id = max_track_id + 1
                        logger.info(f"{self.source_id}: Resuming from track_id {self.human_tracker.next_id} (max from CSV: {max_track_id})")
        elif self.task == "vehicle_detection":
            self.vehicle_detector = VehicleDetector(conf_threshold=config.get("vehicle_conf_threshold", 0.50))
        elif self.task == "face_recognition":
            self.fr = FaceRecognizer(threshold=config.get("fr_threshold", 0.45), database_url=database_url)
            self.identity_manager = IdentityManager(
                database_url=database_url,
                registered_threshold=config.get("registered_threshold", 0.45),
                unknown_threshold=config.get("unknown_threshold", 0.85)
            )
            gender_model_path = os.path.join(BASE_DIR, "models", "genderage.onnx")
            self.gender_model = GenderClassifier(os.path.abspath(gender_model_path))
            # face_recognition also benefits from human detector/tracker for tracking
            self.human_detector = HumanDetector(conf_threshold=config.get("human_conf_threshold", 0.45))
            # Get max track_id from CSV to continue from where we left off
            initial_next_id = 1
            if self.csv_manager:
                max_track_id = self.csv_manager.get_max_track_id()
                if max_track_id > 0:
                    initial_next_id = max_track_id + 1
                    logger.info(f"{self.source_id}: Resuming from track_id {initial_next_id} (max from CSV: {max_track_id})")
            self.human_tracker = HumanTracker(
                iou_threshold=0.3,
                max_disappeared=30,
                max_distance=0.5,
                feature_history_size=5,
                initial_next_id=initial_next_id
            )

    def start(self):
        if self.running:
            return
        self.running = True
        self.thread = threading.Thread(target=self._run_loop, daemon=True)
        self.thread.start()
        logger.info(f"{self.source_id}: processor started (task={self.task})")

    def stop(self):
        self.running = False
        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=5)
        # Note: CSV files are managed by shared CSV manager, don't close here
        try:
            if self.video_writer:
                self.video_writer.release()
        except Exception:
            pass
        self.producer.close()
        logger.info(f"{self.source_id}: processor stopped")

    def _open_video_writer_if_needed(self, fps, width, height):
        if not self.video_export or self.video_writer is not None:
            return
        out_dir = os.path.join(BASE_DIR, "output")
        os.makedirs(out_dir, exist_ok=True)
        timestamp_str = datetime.now().strftime("%Y%m%d_%H%M%S")
        video_output_path = os.path.join(out_dir, f"processed_{self.source_id}_{timestamp_str}.mp4")
        fourcc = cv2.VideoWriter_fourcc(*'avc1')
        self.video_writer = cv2.VideoWriter(video_output_path, fourcc, fps, (width, height))
        if not self.video_writer.isOpened():
            fourcc = cv2.VideoWriter_fourcc(*'mp4v')
            self.video_writer = cv2.VideoWriter(video_output_path, fourcc, fps, (width, height))
        logger.info(f"{self.source_id}: Video export enabled -> {video_output_path}")

    def _process_face_recognition(self, frame):
        try:
            human_detections = self.human_detector.detect(frame)
            tracked_humans = self.human_tracker.update(frame, human_detections)
            self.latest_tracked_humans_count = len(tracked_humans)
            self.latest_tracked_humans = tracked_humans  # Store for video annotation

            # Process line crossing for camera_7 (before face recognition)
            if self.line_crossing_enabled and self.line_a and self.line_b:
                self._process_line_crossing(tracked_humans, frame)

            # Write human CSV data if enabled and processing video file
            if self.is_video_file and self.csv_manager and self.human_csv_export:
                for tracked in tracked_humans:
                    track_id = tracked["track_id"]
                    bbox = tracked["bbox"]
                    confidence = tracked["confidence"]
                    x1, y1, x2, y2 = bbox
                    self.csv_manager.write_human_row([
                        datetime.utcnow().isoformat(),
                        self.frame_count,
                        self.source_id,
                        track_id,
                        confidence,
                        x1, y1, x2, y2
                    ])

            # First, detect faces without running FAISS recognition (faster)
            # This allows us to match faces to tracks and skip FAISS for already-recognized tracks
            detected_faces = self.fr.detect(frame)
            
            frame_h, frame_w = frame.shape[:2]
            current_time = datetime.utcnow()

            active_track_ids = {tracked["track_id"] for tracked in tracked_humans}
            self.embedding_smoother.cleanup_inactive_tracks(active_track_ids)
            for track_id in list(self.track_identity_map.keys()):
                if track_id not in active_track_ids:
                    del self.track_identity_map[track_id]
                    # Also remove from recognized_tracks when track is lost
                    self.recognized_tracks.discard(track_id)

            # Process detected faces - match to tracks first, then decide if FAISS is needed
            results = []
            self.latest_face_annotations = []  # Reset face annotations for this frame

            for face in detected_faces:
                try:
                    x1, y1, x2, y2 = face.bbox.astype(int)
                    emb = face.normed_embedding
                    embedding = emb.reshape(1, -1).astype("float32")[0] if emb.shape[0] == 1 else emb.flatten()
                    
                    yaw = 0.0
                    if hasattr(face, 'pose') and face.pose is not None:
                        yaw = face.pose[0]
                    
                    landmarks = None
                    if hasattr(face, 'kps') and face.kps is not None:
                        kps = face.kps
                        if len(kps) >= 5:
                            landmarks = {
                                "left_eye": (int(kps[0][0]), int(kps[0][1])),
                                "right_eye": (int(kps[1][0]), int(kps[1][1])),
                                "nose": (int(kps[2][0]), int(kps[2][1])),
                                "mouth_left": (int(kps[3][0]), int(kps[3][1])),
                                "mouth_right": (int(kps[4][0]), int(kps[4][1]))
                            }

                    is_valid = is_face_valid_for_recognition(x1, y1, x2, y2, frame_w, frame_h, landmarks=landmarks, yaw=yaw)
                    if not is_valid:
                        continue

                    centroid = ((x1 + x2) / 2, (y1 + y2) / 2)
                    track_id = match_face_to_track((x1, y1, x2, y2), tracked_humans)
                    
                    # OPTIMIZATION: Check if track is already recognized BEFORE running expensive FAISS
                    # This prevents re-recognition of the same face, reducing delay significantly
                    is_track_recognized = (track_id is not None and track_id in self.recognized_tracks)

                    if track_id is not None:
                        smoothed_embedding = self.embedding_smoother.get_smoothed_embedding(track_id, embedding)
                    else:
                        recent_match_id = self.identity_manager.match_recent_face(embedding, centroid, current_time,
                                                                                  SIMILARITY_THRESHOLD)
                        if recent_match_id:
                            for rf in self.identity_manager.recent_faces:
                                if rf["identity_id"] == recent_match_id:
                                    smoothed_embedding = rf["embedding"]
                                    break
                            else:
                                smoothed_embedding = embedding.copy()
                                norm = np.linalg.norm(smoothed_embedding)
                                if norm > 1e-8:
                                    smoothed_embedding = smoothed_embedding / norm
                        else:
                            smoothed_embedding = embedding.copy()
                            norm = np.linalg.norm(smoothed_embedding)
                            if norm > 1e-8:
                                smoothed_embedding = smoothed_embedding / norm

                    # Identity resolution with track mode optimization
                    # Once a track_id is recognized (gone through FAISS), skip recognition for subsequent frames
                    identity_id, name, category, is_new_identity = None, "Unknown", "visitor", False
                    
                    if track_id is not None:
                        # Check if this track_id is already in track mode (recognized)
                        if track_id in self.recognized_tracks:
                            # Track is in track mode - skip FAISS recognition, use cached identity
                            if track_id in self.track_identity_map:
                                identity_id = self.track_identity_map[track_id]
                                if identity_id in self.seen_identities:
                                    name = self.seen_identities[identity_id]["name"]
                                    category = self.seen_identities[identity_id]["category"]
                                    is_new_identity = False
                                else:
                                    # Identity not in cache but track is recognized - use identity_id as name
                                    name = "Unknown"
                                    category = "visitor"
                                    is_new_identity = False
                            else:
                                # Track was recognized but lost from map - try to recover from recent faces
                                matched_identity_id = self.identity_manager.match_recent_face(smoothed_embedding, centroid,
                                                                                              current_time,
                                                                                              SIMILARITY_THRESHOLD)
                                if matched_identity_id:
                                    identity_id = matched_identity_id
                                    self.track_identity_map[track_id] = identity_id
                                    if identity_id in self.seen_identities:
                                        name = self.seen_identities[identity_id]["name"]
                                        category = self.seen_identities[identity_id]["category"]
                                    else:
                                        name = "Unknown"
                                        category = "visitor"
                                    is_new_identity = False
                                else:
                                    # Can't recover - create temporary identity but don't run FAISS
                                    identity_id = f"person_{track_id}"
                                    name = "Unknown"
                                    category = "visitor"
                                    is_new_identity = False
                                    self.track_identity_map[track_id] = identity_id
                        elif track_id in self.track_identity_map:
                            # Track has identity but not yet recognized - use cached identity
                            identity_id = self.track_identity_map[track_id]
                            if identity_id in self.seen_identities:
                                name = self.seen_identities[identity_id]["name"]
                                category = self.seen_identities[identity_id]["category"]
                                is_new_identity = False
                                # Mark as recognized since we're using cached identity
                                self.recognized_tracks.add(track_id)
                            else:
                                # First time seeing this identity - run recognition
                                identity_id, name, category, is_new_identity = self.identity_manager.get_identity(
                                    smoothed_embedding, self.seen_identities, self.seen_embeddings)
                                self.track_identity_map[track_id] = identity_id
                                self.recognized_tracks.add(track_id)  # Mark as recognized after FAISS
                        else:
                            # New track_id - run recognition (FAISS comparison)
                            matched_identity_id = self.identity_manager.match_recent_face(smoothed_embedding, centroid,
                                                                                          current_time,
                                                                                          SIMILARITY_THRESHOLD)
                            if matched_identity_id:
                                identity_id = matched_identity_id
                                self.track_identity_map[track_id] = identity_id
                                if identity_id in self.seen_identities:
                                    name = self.seen_identities[identity_id]["name"]
                                    category = self.seen_identities[identity_id]["category"]
                                else:
                                    name = "Unknown"
                                    category = "visitor"
                                is_new_identity = False
                                self.recognized_tracks.add(track_id)  # Mark as recognized
                            else:
                                # No recent match - run full FAISS recognition
                                identity_id, name, category, is_new_identity = self.identity_manager.get_identity(
                                    smoothed_embedding, self.seen_identities, self.seen_embeddings)
                                self.track_identity_map[track_id] = identity_id
                                self.recognized_tracks.add(track_id)  # Mark as recognized after FAISS
                    else:
                        # No track_id - face not matched to human track
                        # Still try to recognize but don't mark as "recognized" since no track_id
                        matched_identity_id = self.identity_manager.match_recent_face(smoothed_embedding, centroid,
                                                                                      current_time,
                                                                                      SIMILARITY_THRESHOLD)
                        if matched_identity_id:
                            identity_id = matched_identity_id
                            if identity_id in self.seen_identities:
                                name = self.seen_identities[identity_id]["name"]
                                category = self.seen_identities[identity_id]["category"]
                            is_new_identity = False
                        else:
                            identity_id, name, category, is_new_identity = self.identity_manager.get_identity(
                                smoothed_embedding, self.seen_identities, self.seen_embeddings)

                    self.identity_manager.update_recent_faces(embedding, centroid, datetime.utcnow(), identity_id)

                    # Build result dict for this face (similar to detect_and_identify format)
                    result_dict = {
                        "bbox": (int(x1), int(y1), int(x2), int(y2)),
                        "embedding": embedding,
                        "landmarks": landmarks,
                        "yaw": yaw,
                        "name": name,
                        "person_id": identity_id if not identity_id.startswith("visitor_") else None,
                        "track_id": track_id
                    }
                    results.append(result_dict)

                    # Gender prediction and alerting
                    bbox = np.array([x1, y1, x2, y2], dtype=np.float32)
                    gender, _age = self.gender_model.predict(frame, bbox)
                    gender_text = "Male" if gender == 1 else "Female"
                    is_blocked = self.identity_manager.is_person_blocked(identity_id, name) or (category == "blocked")
                    
                    # Store face annotation for video drawing
                    self.latest_face_annotations.append({
                        "bbox": (int(x1), int(y1), int(x2), int(y2)),
                        "name": name,
                        "gender": gender_text,
                        "identity_id": identity_id
                    })

                    # Save face image if configured and not exit camera
                    # NOTE: camera_8 exit processing is disabled - only line crossing handles entry/exit for camera_7
                    is_exit = False  # Disabled: self.source_id in FACE_RECOGNITION_EXIT_CAMERAS
                    face_image_path = None
                    # Save face image for new identities, or update for existing identities if we have a better image
                    # For existing identities, save periodically (every 10th recognition) to keep image fresh
                    should_save_face = False
                    if is_new_identity:
                        should_save_face = True
                    elif not is_new_identity and identity_id in self.seen_identities:
                        # For existing identities, save image periodically to ensure it's available
                        # Check if we should update (e.g., every 10th recognition or if no path exists)
                        recognition_count = self.seen_identities[identity_id].get("recognition_count", 0)
                        recognition_count += 1
                        self.seen_identities[identity_id]["recognition_count"] = recognition_count
                        # Save every 10th recognition or if no face_image_path in cache
                        if recognition_count % 10 == 0 or not self.seen_identities[identity_id].get("face_image_path"):
                            should_save_face = True
                    
                    if should_save_face and self.store_face and not is_exit:
                        try:
                            face_roi = frame[int(y1):int(y2), int(x1):int(x2)]
                            if face_roi.size > 0:
                                timestamp_str = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
                                safe_name = name.replace(" ", "_").replace("/", "_") if name != "Unknown" else "Unknown"
                                filename = f"{identity_id}_{safe_name}_{timestamp_str}.jpg"
                                abs_path = os.path.join(self.face_images_dir, filename)
                                cv2.imwrite(abs_path, face_roi)
                                face_image_path = os.path.join("face_images", filename)
                                logger.info(f"{self.source_id}: saved face image {abs_path} (is_new={is_new_identity})")
                        except Exception as e:
                            logger.error(f"{self.source_id}: error saving face image: {e}")

                    # Update seen caches and DB publish
                    if is_new_identity:
                        self.seen_identities[identity_id] = {
                            "first_seen": datetime.utcnow(),
                            "last_seen": datetime.utcnow(),
                            "name": name,
                            "category": category,
                            "gender": gender_text,
                            "person_id": identity_id if not identity_id.startswith("visitor_") else None,
                            "face_image_path": face_image_path,
                            "recognition_count": 1
                        }
                        self.seen_embeddings[identity_id] = smoothed_embedding.copy()
                    else:
                        # Update last_seen for existing identity
                        if identity_id in self.seen_identities:
                            self.seen_identities[identity_id]["last_seen"] = datetime.utcnow()
                            # Update category/gender if changed
                            if category:
                                self.seen_identities[identity_id]["category"] = category
                            if gender_text:
                                self.seen_identities[identity_id]["gender"] = gender_text
                            # Update face_image_path if a new one was saved
                            if face_image_path:
                                self.seen_identities[identity_id]["face_image_path"] = face_image_path
                            # Initialize recognition_count if not exists
                            if "recognition_count" not in self.seen_identities[identity_id]:
                                self.seen_identities[identity_id]["recognition_count"] = 0
                    
                    # For camera_7: Always publish face recognition events for stats (known/unknown, employee, gender)
                    # Entry/exit is handled by line crossing logic, not face recognition
                    # Publish for both new and existing identities to update stats
                    if self.source_id == "camera_7":
                        # Camera_7: Publish recognition stats (for both new and existing identities)
                        # Entry/exit is handled by line crossing
                        logger.info(f"{self.source_id}: FACE RECOGNIZED: identity_id={identity_id}, name={name}, category={category}, gender={gender_text}, is_new={is_new_identity}, track_id={track_id}")
                        # Publish recognition event without entry/exit type - this is just for stats
                        self.producer.publish_event(
                            person_id=identity_id,
                            recognized_name=name,
                            camera_id=self.source_id,
                            gender=gender_text,
                            event_type="recognition",  # Special type for recognition stats only
                            timestamp=datetime.utcnow(),
                            category=category,
                            face_image_path=face_image_path,
                            track_id=track_id  # Include track_id for unique entry tracking
                        )
                    elif is_new_identity:
                        # Other cameras: publish entry events as before (only for new identities)
                        # Determine event type based on camera type
                        event_type = "exit" if is_exit else "entry"
                        
                        if is_exit:
                            logger.info(f"{self.source_id}: PERSON EXIT DETECTED: identity_id={identity_id}, name={name}")
                        else:
                            logger.info(f"{self.source_id}: NEW UNIQUE PERSON COUNTED: identity_id={identity_id}, name={name}, total_count={len(self.seen_identities)}")
                        
                        self.producer.publish_event(
                            person_id=identity_id,
                            recognized_name=name,
                            camera_id=self.source_id,
                            gender=gender_text,
                            event_type=event_type,
                            timestamp=datetime.utcnow(),
                            category=category,
                            face_image_path=face_image_path
                        )
                    else:
                        # update last_seen and embeddings
                        self.seen_identities.get(identity_id, {})["last_seen"] = datetime.utcnow()
                        if identity_id in self.seen_embeddings:
                            stored = self.seen_embeddings[identity_id]
                            updated = stored * 0.85 + smoothed_embedding * 0.15
                            norm = np.linalg.norm(updated)
                            if norm > 1e-8:
                                updated = updated / norm
                            self.seen_embeddings[identity_id] = updated
                        else:
                            self.seen_embeddings[identity_id] = smoothed_embedding.copy()

                    # Alert if blocked
                    if is_blocked:
                        logger.warning(f"{self.source_id}: ALERT blocked person {identity_id} {name}")
                        # Calculate frame_time for video files (time position in video)
                        frame_time = None
                        if self.is_video_file and self.fps > 0:
                            frame_time = self.frame_count / self.fps
                            logger.debug(f"{self.source_id}: Video file mode - frame_time={frame_time:.2f}s (frame={self.frame_count}, fps={self.fps})")
                        
                        self.producer.publish_alert_event(
                            person_id=identity_id,
                            recognized_name=name,
                            camera_id=self.source_id,
                            gender=gender_text,
                            face_id=identity_id,
                            timestamp=datetime.utcnow(),
                            frame_time=frame_time  # Pass frame_time for video files
                        )

                    # Write face CSV row if enabled
                    if self.csv_manager and self.face_csv_export:
                        self.csv_manager.write_face_row([
                            datetime.utcnow().isoformat(),
                            self.frame_count,
                            self.source_id,
                            identity_id,
                            name,
                            category,
                            gender_text,
                            x1, y1, x2, y2,
                            is_new_identity
                        ])
                except Exception as e:
                    logger.exception(f"{self.source_id}: error processing face in loop: {e}")
                    continue
            
            # Store results for video annotation
            self.latest_face_results = results
        except Exception as e:
            logger.exception(f"{self.source_id}: error in _process_face_recognition: {e}")

    def _process_line_crossing(self, tracked_humans, frame):
        """Process line crossing logic for camera_7 - tracks entry/exit based on line crossing"""
        try:
            for tracked in tracked_humans:
                track_id = tracked.get("track_id")
                if track_id is None:
                    continue
                
                bbox = tracked["bbox"]
                x1, y1, x2, y2 = bbox
                cx = (x1 + x2) // 2
                cy = int(y2)  # Use bottom of bounding box (feet position)
                
                # Calculate which side of the line the person is on
                curr_side = 1 if self._line_side(self.line_a, self.line_b, (cx, cy)) > 0 else -1
                
                if track_id not in self.previous_side:
                    # First time seeing this track - initialize
                    self.previous_side[track_id] = curr_side
                    self.person_state[track_id] = (curr_side < 0)  # True if inside (negative side)
                else:
                    prev_side = self.previous_side[track_id]
                    if prev_side != curr_side:
                        # Person crossed the line
                        was_inside = self.person_state[track_id]
                        
                        if not was_inside and curr_side < 0:
                            # Entry: was outside, now inside (negative side)
                            self.entry_count += 1
                            self.person_state[track_id] = True
                            logger.info(f"{self.source_id}: LINE CROSSING ENTRY | Track ID={track_id}, Entry Count={self.entry_count}")
                            
                            # Publish line crossing entry event
                            self.producer.publish_line_crossing_event(
                                track_id=track_id,
                                camera_id=self.source_id,
                                direction="entry",
                                timestamp=datetime.utcnow()
                            )
                            
                        elif was_inside and curr_side > 0:
                            # Exit: was inside, now outside (positive side)
                            self.exit_count += 1
                            self.person_state[track_id] = False
                            logger.info(f"{self.source_id}: LINE CROSSING EXIT | Track ID={track_id}, Exit Count={self.exit_count}")
                            
                            # Publish line crossing exit event
                            self.producer.publish_line_crossing_event(
                                track_id=track_id,
                                camera_id=self.source_id,
                                direction="exit",
                                timestamp=datetime.utcnow()
                            )
                    
                    # Update previous side
                    self.previous_side[track_id] = curr_side
            
            # Clean up tracking for people who are no longer visible
            active_track_ids = {tracked.get("track_id") for tracked in tracked_humans if tracked.get("track_id") is not None}
            for track_id in list(self.previous_side.keys()):
                if track_id not in active_track_ids:
                    del self.previous_side[track_id]
                    if track_id in self.person_state:
                        del self.person_state[track_id]
                        
        except Exception as e:
            logger.exception(f"{self.source_id}: error in _process_line_crossing: {e}")

    def _process_human_detection(self, frame):
        try:
            human_detections = self.human_detector.detect(frame)
            tracked_humans = self.human_tracker.update(frame, human_detections)
            self.latest_tracked_humans_count = len(tracked_humans)
            self.latest_tracked_humans = tracked_humans  # Store for video annotation
            for tracked in tracked_humans:
                track_id = tracked.get("track_id")
                # Matching reference: skip if track_id is None (must have track_id)
                if track_id is None:
                    continue
                
                bbox = tracked["bbox"]
                confidence = tracked["confidence"]
                x1, y1, x2, y2 = bbox
                if self.csv_manager and self.human_csv_export:
                    self.csv_manager.write_human_row([
                        datetime.utcnow().isoformat(),
                        self.frame_count,
                        self.source_id,
                        track_id,
                        confidence,
                        x1, y1, x2, y2
                    ])
                self.producer.publish_human_tracking(
                    frame_id=self.frame_count,
                    camera_id=self.source_id,
                    track_id=track_id,
                    confidence=confidence,
                    bbox_x1=x1,
                    bbox_y1=y1,
                    bbox_x2=x2,
                    bbox_y2=y2,
                    timestamp=datetime.utcnow()
                )
            
            # For video files, also process face recognition if face CSV export is enabled
            if self.is_video_file and hasattr(self, 'fr') and self.fr and self.csv_manager and self.face_csv_export:
                try:
                    results = self.fr.detect_and_identify(frame)
                    self.latest_face_results = results  # Store for video annotation
                    self.latest_face_annotations = []  # Reset face annotations for this frame
                    frame_h, frame_w = frame.shape[:2]
                    current_time = datetime.utcnow()
                    
                    for r in results:
                        (x1, y1, x2, y2) = r["bbox"]
                        landmarks = r.get("landmarks")
                        yaw = r.get("yaw")
                        
                        is_valid = is_face_valid_for_recognition(x1, y1, x2, y2, frame_w, frame_h, landmarks=landmarks, yaw=yaw)
                        if not is_valid:
                            continue
                        
                        embedding = r["embedding"]
                        if embedding.shape[0] == 1:
                            embedding = embedding[0]
                        
                        centroid = ((x1 + x2) / 2, (y1 + y2) / 2)
                        track_id = match_face_to_track((x1, y1, x2, y2), tracked_humans)
                        
                        # Simplified identity resolution for video mode
                        identity_id, name, category, is_new_identity = self.identity_manager.get_identity(
                            embedding, self.seen_identities, self.seen_embeddings)
                        
                        if track_id is not None:
                            self.track_identity_map[track_id] = identity_id
                        
                        # Gender prediction
                        bbox_arr = np.array([x1, y1, x2, y2], dtype=np.float32)
                        gender, _age = self.gender_model.predict(frame, bbox_arr)
                        gender_text = "Male" if gender == 1 else "Female"
                        
                        # Store face annotation for video drawing
                        self.latest_face_annotations.append({
                            "bbox": (int(x1), int(y1), int(x2), int(y2)),
                            "name": name,
                            "gender": gender_text,
                            "identity_id": identity_id
                        })
                        
                        if is_new_identity:
                            self.seen_identities[identity_id] = {
                                "first_seen": datetime.utcnow(),
                                "last_seen": datetime.utcnow(),
                                "name": name,
                                "category": category,
                                "gender": gender_text
                            }
                            self.seen_embeddings[identity_id] = embedding.copy()
                        
                        # Write face CSV row
                        self.csv_manager.write_face_row([
                            datetime.utcnow().isoformat(),
                            self.frame_count,
                            self.source_id,
                            identity_id,
                            name,
                            category,
                            gender_text,
                            x1, y1, x2, y2,
                            is_new_identity
                        ])
                except Exception as e:
                    logger.debug(f"{self.source_id}: error processing face in human_detection mode: {e}")
                    
        except Exception as e:
            logger.exception(f"{self.source_id}: error in _process_human_detection: {e}")

    def _draw_counts_on_frame(self, frame, tracked_humans_count=0, vehicle_detections_count=0):
        """Draw count overlays and annotations on frame for video export"""
        if not self.video_export:
            return frame
        
        display_frame = frame.copy()
        y_offset = 40
        line_height = 40
        
        # Draw face bounding boxes with name and gender (if available)
        if self.latest_face_annotations:
            for face_ann in self.latest_face_annotations:
                x1, y1, x2, y2 = face_ann["bbox"]
                name = face_ann.get("name", "Unknown")
                gender = face_ann.get("gender", "")
                
                # Draw face bounding box (blue for faces)
                cv2.rectangle(display_frame, (x1, y1), (x2, y2), (255, 0, 0), 2)
                
                # Prepare label text with name and gender
                if name != "Unknown":
                    label = f"{name} ({gender})"
                else:
                    label = f"Unknown ({gender})" if gender else "Unknown"
                
                # Calculate label position above the face box
                label_size, _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.6, 2)
                label_y = max(y1 - 10, label_size[1] + 10)
                
                # Draw label background (blue to match face box)
                cv2.rectangle(display_frame, (x1, label_y - label_size[1] - 5), 
                            (x1 + label_size[0] + 5, label_y + 5), (255, 0, 0), -1)
                # Draw label text
                cv2.putText(display_frame, label, (x1 + 2, label_y), 
                           cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)
        
        # Draw human bounding boxes and labels
        if self.latest_tracked_humans:
            for tracked in self.latest_tracked_humans:
                track_id = tracked["track_id"]
                bbox = tracked["bbox"]
                confidence = tracked["confidence"]
                x1, y1, x2, y2 = [int(coord) for coord in bbox]
                
                # Draw bounding box (green for humans)
                cv2.rectangle(display_frame, (x1, y1), (x2, y2), (0, 255, 0), 2)
                
                # Draw label with track_id and confidence
                label = f"ID:{track_id} ({confidence:.2f})"
                label_size, _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.6, 2)
                label_y = max(y1 - 10, label_size[1] + 10)
                
                # Draw label background
                cv2.rectangle(display_frame, (x1, label_y - label_size[1] - 5), 
                            (x1 + label_size[0] + 5, label_y + 5), (0, 255, 0), -1)
                # Draw label text
                cv2.putText(display_frame, label, (x1 + 2, label_y), 
                           cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 0), 2)
        
        
        # Task-specific counts (text overlay)
        if self.task == "face_recognition":
            # Draw line if line crossing is enabled
            if self.line_crossing_enabled and self.line_a and self.line_b:
                cv2.line(display_frame, self.line_a, self.line_b, (255, 0, 0), 2)
                # Show line crossing counts
                inside_count = self.entry_count - self.exit_count
                if inside_count < 0:
                    inside_count = 0
                cv2.putText(display_frame, f"Line Entry: {self.entry_count}", 
                           (20, y_offset), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 255, 0), 2)
                y_offset += line_height
                cv2.putText(display_frame, f"Line Exit: {self.exit_count}", 
                           (20, y_offset), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 0, 255), 2)
                y_offset += line_height
                cv2.putText(display_frame, f"Live Inside: {inside_count}", 
                           (20, y_offset), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (255, 255, 0), 2)
                y_offset += line_height
            
            customer_count = sum(1 for identity in self.seen_identities.values() 
                                if identity.get("category") in ["customer", "visitor"])
            employee_count = sum(1 for identity in self.seen_identities.values() 
                               if identity.get("category") == "employee")
            total_walkin = customer_count + employee_count
            
            cv2.putText(display_frame, f"Total Walkin: {total_walkin}", 
                       (20, y_offset), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 255, 255), 2)
            y_offset += line_height
            cv2.putText(display_frame, f"Customer: {customer_count} (customer + unknown)", 
                       (20, y_offset), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 255, 255), 2)
            y_offset += line_height
            cv2.putText(display_frame, f"Employee: {employee_count}", 
                       (20, y_offset), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 255, 255), 2)
            y_offset += line_height
        
        if self.task == "vehicle_detection" or self.vehicle_detector:
            vehicle_total = len(self.seen_vehicles)
            cv2.putText(display_frame, f"Vehicles: Total={vehicle_total} | Live={vehicle_detections_count}", 
                       (20, y_offset), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (255, 0, 255), 2)
            y_offset += line_height
        
        if self.task == "human_detection":
            cv2.putText(display_frame, f"Tracked Humans: {tracked_humans_count}", 
                       (20, y_offset), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 255, 255), 2)
            y_offset += line_height
        
        # Frame info
        skip_info = f"Frame: {self.frame_count} | Skip: {self.frame_skip}x" if self.frame_skip > 1 else f"Frame: {self.frame_count}"
        cv2.putText(display_frame, skip_info, 
                   (20, y_offset), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2)
        
        return display_frame

    def _process_vehicle_detection(self, frame):
        try:
            vehicle_detections = self.vehicle_detector.detect(frame)
            self.latest_vehicle_detections_count = len(vehicle_detections)
            self.latest_vehicle_detections = vehicle_detections  # Store for video annotation
            current_time_utc = datetime.utcnow()
            if self.frame_count % 10 == 0:
                # update live vehicle count to DB
                try:
                    from api_service.app.db.session import SessionLocal
                    from api_service.app.services.daily_count_service import DailyCountService
                    db = SessionLocal()
                    try:
                        daily_count_service = DailyCountService(db)
                        daily_count_service.update_vehicle_live_count(len(vehicle_detections))
                    finally:
                        db.close()
                except Exception as e:
                    if self.frame_count % 100 == 0:
                        logger.error(f"{self.source_id}: error updating vehicle live count: {e}")

            for det in vehicle_detections:
                x1, y1, x2, y2 = det["bbox"]
                confidence = det["confidence"]
                vehicle_type = det.get("vehicle_type", "vehicle")
                cx = (x1 + x2) / 2
                cy = (y1 + y2) / 2
                centroid = (cx, cy)
                is_new_vehicle = True
                vehicle_id = None
                current_ts = current_time_utc.timestamp()
                for vid, vdata in list(self.seen_vehicles.items()):
                    if current_ts - vdata["last_seen"] > self.VEHICLE_DEDUP_TIME:
                        del self.seen_vehicles[vid]
                for vid, vdata in self.seen_vehicles.items():
                    prev = vdata["centroid"]
                    dist = np.sqrt((cx - prev[0]) ** 2 + (cy - prev[1]) ** 2)
                    if dist < self.VEHICLE_DEDUP_DISTANCE:
                        is_new_vehicle = False
                        vehicle_id = vid
                        vdata["last_seen"] = current_ts
                        vdata["centroid"] = centroid
                        break
                if is_new_vehicle:
                    vehicle_id = f"vehicle_{len(self.seen_vehicles) + 1}"
                    self.seen_vehicles[vehicle_id] = {"centroid": centroid, "first_seen": current_ts,
                                                      "last_seen": current_ts}
                    try:
                        from api_service.app.db.session import SessionLocal
                        from api_service.app.services.daily_count_service import DailyCountService
                        db = SessionLocal()
                        try:
                            daily_count_service = DailyCountService(db)
                            daily_count_service.increment_vehicle_entry()
                            logger.info(f"{self.source_id}: NEW VEHICLE {vehicle_id}")
                        finally:
                            db.close()
                    except Exception as e:
                        logger.error(f"{self.source_id}: error incrementing vehicle count: {e}")
        except Exception as e:
            logger.exception(f"{self.source_id}: error in _process_vehicle_detection: {e}")

    def _run_loop(self):
        stream = None
        while self.running:
            try:
                logger.info(f"{self.source_id}: connecting to {self.source_url}")
                stream = VideoStream(self.source_url, resize=None)
                # reset failure counters
                self.consecutive_frame_failures = 0
                self.consecutive_connection_failures = 0

                # probe stream for size/fps for video export if needed
                cap = cv2.VideoCapture(self.source_url)
                fps = int(cap.get(cv2.CAP_PROP_FPS)) if cap.isOpened() and cap.get(
                    cv2.CAP_PROP_FPS) > 0 else config.get("default_fps", 30)
                self.fps = fps  # Store fps for frame_time calculation
                width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)) if cap.isOpened() else config.get("default_width", 1280)
                height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)) if cap.isOpened() else config.get("default_height",
                                                                                                   720)
                cap.release()
                self._open_video_writer_if_needed(fps, width, height)

                while self.running:
                    frame = stream.read()
                    if frame is None:
                        # For video files, when video ends, exit completely
                        if self.is_video_file:
                            logger.info(f"{self.source_id}: video file ended after {self.frame_count} frames")
                            # Close video writer if open
                            if self.video_writer is not None:
                                try:
                                    self.video_writer.release()
                                    logger.info(f"{self.source_id}: video writer closed")
                                except Exception:
                                    pass
                                self.video_writer = None
                            # Break from inner loop, then outer loop will also exit
                            break
                        
                        # For live streams (RTSP/camera), handle frame failures
                        self.consecutive_frame_failures += 1
                        logger.warning(f"{self.source_id}: frame read failed ({self.consecutive_frame_failures})")
                        if self.consecutive_frame_failures >= self.max_consecutive_failures:
                            logger.error(
                                f"{self.source_id}: treating as obstruction after {self.consecutive_frame_failures} failures")
                            self.obstruction_detector.check_and_alert_obstruction(
                                camera_id=self.source_id,
                                camera_url=self.source_url,
                                camera_location=self.location,
                                frame=None,
                                error_message=f"Failed to read {self.consecutive_frame_failures} consecutive frames"
                            )
                        break

                    self.consecutive_frame_failures = 0
                    self.frame_count += 1

                    # periodic obstruction check (only if frame is valid)
                    if self.frame_count % self.obstruction_check_interval == 0 and frame is not None:
                        try:
                            self.obstruction_detector.check_and_alert_obstruction(
                                camera_id=self.source_id,
                                camera_url=self.source_url,
                                camera_location=self.location,
                                frame=frame
                            )
                        except Exception as e:
                            logger.debug(f"{self.source_id}: obstruction check error: {e}")

                    should_process = (self.frame_count % self.frame_skip == 0) or (self.frame_skip == 1)

                    # Run vehicle detection if vehicle detector exists and interval has passed
                    if self.vehicle_detector:
                        current_time = time.time()
                        should_run_vehicle_detection = False
                        
                        if self.vehicle_detection_interval_seconds <= 0:
                            # Interval <= 0 means run every frame
                            should_run_vehicle_detection = True
                        elif self.last_vehicle_detection_time is None:
                            # First run, always execute
                            should_run_vehicle_detection = True
                            self.last_vehicle_detection_time = current_time
                        else:
                            # Check if interval has passed
                            time_since_last = current_time - self.last_vehicle_detection_time
                            if time_since_last >= self.vehicle_detection_interval_seconds:
                                should_run_vehicle_detection = True
                                self.last_vehicle_detection_time = current_time
                        
                        if should_run_vehicle_detection:
                            try:
                                self._process_vehicle_detection(frame)
                            except Exception:
                                logger.exception(f"{self.source_id}: vehicle detection error")

                    if should_process:
                        if self.task == "human_detection":
                            self._process_human_detection(frame)
                        elif self.task == "vehicle_detection":
                            # vehicle already processed above
                            pass
                        elif self.task == "face_recognition":
                            self._process_face_recognition(frame)

                    # write video frame if enabled (with count overlays)
                    if self.video_writer is not None:
                        try:
                            display_frame = self._draw_counts_on_frame(
                                frame, 
                                tracked_humans_count=self.latest_tracked_humans_count,
                                vehicle_detections_count=self.latest_vehicle_detections_count
                            )
                            self.video_writer.write(display_frame)
                        except Exception:
                            logger.debug(f"{self.source_id}: error writing video frame")

                    # small sleep to yield
                    time.sleep(0.001)

                # cleanup per-connection
                try:
                    stream.release()
                except Exception:
                    pass
                stream = None
                
                # For video files, exit completely when video ends (don't reconnect)
                if self.is_video_file:
                    logger.info(f"{self.source_id}: video processing completed, exiting")
                    break

            except Exception as e:
                logger.error(f"{self.source_id}: fatal stream error: {e}")
                traceback.print_exc()
                is_conn_err = isinstance(e, ValueError) or "Unable to open video source" in str(
                    e) or "Connection" in str(e)
                if is_conn_err:
                    self.consecutive_connection_failures += 1
                    logger.warning(f"{self.source_id}: connection failures {self.consecutive_connection_failures}")
                    if self.consecutive_connection_failures >= self.max_consecutive_connection_failures:
                        logger.error(
                            f"{self.source_id}: reached consecutive connection failure threshold -> obstruction alert")
                        self.obstruction_detector.check_and_alert_obstruction(
                            camera_id=self.source_id,
                            camera_url=self.source_url,
                            camera_location=self.location,
                            frame=None,
                            error_message=f"Connection failed: {e} ({self.consecutive_connection_failures} consecutive failures)"
                        )
            # reconnect delay before retrying (only for live streams, not video files)
            if self.running and not self.is_video_file:
                logger.info(f"{self.source_id}: reconnecting in {self.reconnect_delay}s")
                time.sleep(self.reconnect_delay)
            elif self.is_video_file:
                # Video file ended, exit the loop
                break

        # end while running
        logger.info(f"{self.source_id}: exiting run loop")


# Manager: create processors based on config and run them
class ProcessorManager:
    def __init__(self):
        self.processors: Dict[str, SourceProcessor] = {}
        self.monitor_thread = None
        self._stop = threading.Event()

    def prepare_processors(self):
        # Resolve input modes. Accept string or list
        input_mode_cfg = config.get("input_mode", "video")
        if isinstance(input_mode_cfg, str):
            modes = [input_mode_cfg]
        elif isinstance(input_mode_cfg, (list, tuple)):
            modes = list(input_mode_cfg)
        else:
            modes = ["video"]

        # Clear separation: camera mode vs video mode
        if "camera" in modes:
            # INPUT_MODE = "camera" → Use cameras from cameras.yml (RTSP streams)
            logger.info("Input mode is 'camera' - loading cameras from cameras.yml")
            camera_list = camera_config.get("cameras", camera_config.get("camera", []))
            for cam in camera_list:
                cid = cam.get("id")
                url = cam.get("url")
                loc = cam.get("location", cam.get("name", "Unknown"))
                if not cid or not url:
                    logger.warning(f"Skipping invalid camera config: {cam}")
                    continue
                store_face = config.get("store_face", False)
                # Get frame_skip from camera config, fallback to global config, then default
                camera_frame_skip = cam.get("frame_skip", config.get("frame_skip", FRAME_SKIP))
                # Get vehicle_detection_interval_seconds from camera config, fallback to global config, then default (0 = every frame)
                camera_vehicle_interval = cam.get("vehicle_detection_interval_seconds", config.get("vehicle_detection_interval_seconds", 0))
                logger.info(f"Camera {cid}: Using frame_skip={camera_frame_skip}, vehicle_detection_interval={camera_vehicle_interval}s")
                p = SourceProcessor(source_id=cid, source_url=url, source_location=loc, store_face=store_face, frame_skip=camera_frame_skip, vehicle_detection_interval_seconds=camera_vehicle_interval)
                self.processors[cid] = p
            # Skip sources list when in camera mode
            other_sources = config.get("sources", [])
            if other_sources:
                logger.info(f"Input mode is 'camera' - skipping {len(other_sources)} source(s) from general.yml sources list (using cameras.yml instead)")
        
        elif "video" in modes:
            # INPUT_MODE = "video" → Use sources list from general.yml (video files)
            logger.info("Input mode is 'video' - loading sources from general.yml sources list")
            other_sources = config.get("sources", [])  # expect list of dicts: {id:, url:, type: video|csv|nvr, task: optional}
            if not other_sources:
                logger.warning("Input mode is 'video' but no sources found in general.yml sources list")
            for s in other_sources:
                sid = s.get("id") or s.get("name") or s.get("url")
                url = s.get("url")
                typ = s.get("type", "video")
                task = s.get("task")
                loc = s.get("location", "Unknown")
                if not sid or not url:
                    logger.warning(f"Skipping invalid source config: {s}")
                    continue
                store_face = s.get("store_face", config.get("store_face", False))
                # Get vehicle_detection_interval_seconds from source config, fallback to global config, then default (0 = every frame)
                source_vehicle_interval = s.get("vehicle_detection_interval_seconds", config.get("vehicle_detection_interval_seconds", 0))
                p = SourceProcessor(source_id=sid, source_url=url, source_location=loc, task=task, store_face=store_face, vehicle_detection_interval_seconds=source_vehicle_interval)
                self.processors[sid] = p

        # Back-compat: if no explicit sources and mode is video/csv/nvr, create a single processor using get_camera_source()
        if not self.processors:
            # fallback single source
            try:
                url = get_camera_source()
            except Exception:
                url = config.get("video_path", "")
                # Resolve relative path to absolute path relative to ai_service directory
                if url and not os.path.isabs(url):
                    url = os.path.join(BASE_DIR, url)
            sid = config.get("camera_id", "camera_3")
            vehicle_interval = config.get("vehicle_detection_interval_seconds", 0)
            p = SourceProcessor(source_id=sid, source_url=url, source_location="single",
                                store_face=config.get("store_face", False), vehicle_detection_interval_seconds=vehicle_interval)
            self.processors[sid] = p

    def start_obstruction_monitor(self):
        def loop():
            logger.info("Global obstruction monitor started")
            while not self._stop.is_set():
                try:
                    # Use higher threshold for global monitor to reduce false positives
                    # Global monitor opens separate streams, so be more conservative
                    monitor_all_cameras(
                        obstruction_threshold=config.get("obstruction_threshold", 0.70),  # Default to 0.70 to reduce false positives
                        duration_seconds=config.get("obstruction_monitor_duration_seconds", 60),
                        check_interval=config.get("obstruction_check_interval_seconds", 1.0)
                    )
                except Exception as e:
                    logger.debug(f"Global obstruction monitor error: {e}")
                # configurable sleep between cycles
                time.sleep(config.get("obstruction_global_cycle_sleep", 30))
            logger.info("Global obstruction monitor stopping")

        self.monitor_thread = threading.Thread(target=loop, daemon=True)
        self.monitor_thread.start()

    def start_all(self):
        for p in self.processors.values():
            p.start()
            time.sleep(0.5)
        self.start_obstruction_monitor()
        # Monitor threads and restart simple watchdog
        threading.Thread(target=self._watchdog_loop, daemon=True).start()

    def _watchdog_loop(self):
        while not self._stop.is_set():
            for sid, p in list(self.processors.items()):
                if p.thread and not p.thread.is_alive() and p.running:
                    logger.warning(f"Watchdog: processor {sid} thread died; attempting restart")
                    try:
                        p.running = False
                        time.sleep(0.5)
                        p.start()
                    except Exception:
                        logger.exception(f"Watchdog: failed to restart {sid}")
            time.sleep(2)

    def stop_all(self):
        self._stop.set()
        for p in self.processors.values():
            try:
                p.stop()
            except Exception:
                logger.exception(f"Error stopping processor {p.source_id}")
        # Close shared CSV manager
        close_shared_csv_manager()
        logger.info("All processors requested to stop")


def main():
    mgr = ProcessorManager()
    mgr.prepare_processors()
    if not mgr.processors:
        logger.error("No processors configured — check camera config or config.general.sources")
        return

    logger.info(f"Prepared {len(mgr.processors)} processors: {list(mgr.processors.keys())}")
    mgr.start_all()

    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        logger.info("Shutdown requested")
    finally:
        mgr.stop_all()
        logger.info("Shutdown complete")


if __name__ == "__main__":
    main()
