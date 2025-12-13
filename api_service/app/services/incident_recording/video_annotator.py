import os
import subprocess
import cv2
import numpy as np
from typing import Optional
from api_service.app.utils.logger import get_logger
from api_service.app.utils.path_utils import get_workspace_root, get_ai_service_dir

logger = get_logger(__name__)


def load_person_embedding(person_id: str) -> Optional[np.ndarray]:
    """Load person's face embedding from database"""
    try:
        from api_service.app.db.session import SessionLocal
        from api_service.app.db.models import PersonFaceEmbeddings
        import uuid as uuid_lib
        
        db = SessionLocal()
        try:
            person_uuid = uuid_lib.UUID(person_id) if isinstance(person_id, str) else person_id
            embeddings = db.query(PersonFaceEmbeddings).filter(
                PersonFaceEmbeddings.person_id == person_uuid
            ).all()
            
            if embeddings:
                embedding_vector = np.array(embeddings[0].embedding_vector, dtype=np.float32)
                # Normalize embedding
                norm = np.linalg.norm(embedding_vector)
                if norm > 1e-8:
                    return embedding_vector / norm
                else:
                    return embedding_vector
        finally:
            db.close()
    except Exception as e:
        logger.error(f"video_annotator - load_person_embedding - Error loading embedding: {e}")
    
    return None


def annotate_blocked_person_video(
    video_path: str,
    person_id: Optional[str] = None,
    face_id: Optional[str] = None,
    recognized_name: Optional[str] = None,
    gender: Optional[str] = None
) -> Optional[str]:
    """
    Annotate video to highlight ONLY the blocked person's face.
    
    Args:
        video_path: Path to the video file (relative or absolute)
        person_id: Person ID from database (UUID string)
        face_id: Face ID (identity_id string)
        recognized_name: Name of the blocked person
        gender: Gender of the blocked person
    
    Returns:
        Path to annotated video (same location, replaces original), or None if failed
    """
    try:
        workspace_root = get_workspace_root()
        ai_service_dir = get_ai_service_dir()
        
        # Resolve video path - handle both absolute and relative paths
        if os.path.isabs(video_path):
            input_video_path = video_path
        else:
            # Try multiple resolution strategies
            # Strategy 1: Join with ai_service_dir (most common case)
            input_video_path = os.path.join(ai_service_dir, video_path)
            
            # Strategy 2: If not found, try as-is (in case it's already a full path stored as relative)
            if not os.path.exists(input_video_path):
                # Try joining with workspace root
                alt_path = os.path.join(workspace_root, video_path)
                if os.path.exists(alt_path):
                    input_video_path = alt_path
                # Try as absolute path (in case path was stored incorrectly)
                elif os.path.exists(video_path):
                    input_video_path = video_path
        
        if not os.path.exists(input_video_path):
            logger.error(f"video_annotator - annotate_blocked_person_video - Video file not found: {input_video_path}")
            logger.error(f"video_annotator - annotate_blocked_person_video - Tried paths: {os.path.join(ai_service_dir, video_path)}, {os.path.join(workspace_root, video_path) if not os.path.isabs(video_path) else 'N/A'}")
            return None
        
        logger.info(f"video_annotator - annotate_blocked_person_video - Starting annotation for video: {input_video_path}")
        logger.info(f"video_annotator - annotate_blocked_person_video - Person ID: {person_id}, Face ID: {face_id}, Name: {recognized_name}")
        
        # Get blocked person's embedding from database
        target_embedding = None
        similarity_threshold = 0.45
        
        if person_id:
            target_embedding = load_person_embedding(person_id)
            if target_embedding is not None:
                logger.info(f"video_annotator - annotate_blocked_person_video - Loaded embedding for person_id: {person_id}")
            else:
                logger.warning(f"video_annotator - annotate_blocked_person_video - No embeddings found for person_id: {person_id}")
        else:
            logger.warning(f"video_annotator - annotate_blocked_person_video - No person_id provided, cannot match by embedding")
            return None
        
        # Initialize face recognition model
        try:
            from insightface.app import FaceAnalysis
            face_app = FaceAnalysis(name="buffalo_l")
            face_app.prepare(ctx_id=-1, det_size=(640, 640))
            logger.info(f"video_annotator - annotate_blocked_person_video - FaceAnalysis model initialized")
        except Exception as e:
            logger.error(f"video_annotator - annotate_blocked_person_video - Failed to initialize FaceAnalysis: {e}")
            return None
        
        # Open video
        cap = cv2.VideoCapture(input_video_path)
        if not cap.isOpened():
            logger.error(f"video_annotator - annotate_blocked_person_video - Failed to open video: {input_video_path}")
            return None
        
        # Get video properties
        fps = int(cap.get(cv2.CAP_PROP_FPS)) or 30
        width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        
        logger.info(f"video_annotator - annotate_blocked_person_video - Video properties: {width}x{height}, {fps}fps, {total_frames} frames")
        
        # Create temporary output path
        temp_output_path = input_video_path.replace('.mp4', '_annotated_temp.mp4')
        
        # Video writer
        fourcc = cv2.VideoWriter_fourcc(*'mp4v')
        out = cv2.VideoWriter(temp_output_path, fourcc, fps, (width, height))
        
        if not out.isOpened():
            logger.error(f"video_annotator - annotate_blocked_person_video - Failed to create video writer")
            cap.release()
            return None
        
        frame_count = 0
        annotated_frames = 0
        processed_frames = 0
        frame_skip = 10  # Process every 10th frame
        last_bbox = None  # (x1, y1, x2, y2)
        last_label = None
        
        logger.info(f"video_annotator - annotate_blocked_person_video - Using frame skip: {frame_skip}")
        
        # Process each frame
        while True:
            ret, frame = cap.read()
            if not ret:
                break
            
            frame_count += 1
            annotated_frame = frame.copy()
            should_process_frame = (frame_count % (frame_skip + 1) == 0) or (frame_count == 1)
            
            if should_process_frame:
                processed_frames += 1
                try:
                    faces = face_app.get(frame)
                    
                    if len(faces) > 0 and target_embedding is not None:
                        blocked_person_face = None
                        best_match_distance = float('inf')
                        
                        for face in faces:
                            face_embedding = face.normed_embedding
                            similarity = np.dot(face_embedding, target_embedding)
                            distance = 1 - similarity
                            
                            if distance < similarity_threshold and distance < best_match_distance:
                                best_match_distance = distance
                                blocked_person_face = face
                        
                        if blocked_person_face is not None:
                            x1, y1, x2, y2 = blocked_person_face.bbox.astype(int)
                            x1 = max(0, min(x1, width - 1))
                            y1 = max(0, min(y1, height - 1))
                            x2 = max(0, min(x2, width - 1))
                            y2 = max(0, min(y2, height - 1))
                            
                            last_bbox = (x1, y1, x2, y2)
                            
                            label_parts = []
                            if recognized_name and recognized_name != "Unknown":
                                label_parts.append(recognized_name)
                            else:
                                label_parts.append("Blocked Person")
                            
                            if gender:
                                label_parts.append(f"({gender})")
                            
                            last_label = " ".join(label_parts)
                        else:
                            last_bbox = None
                            last_label = None
                except Exception as e:
                    logger.debug(f"video_annotator - annotate_blocked_person_video - Error processing frame {frame_count}: {e}")
            
            # Draw annotation using last known position
            if last_bbox is not None:
                x1, y1, x2, y2 = last_bbox
                cv2.rectangle(annotated_frame, (x1, y1), (x2, y2), (0, 0, 255), 3)
                
                if last_label:
                    font = cv2.FONT_HERSHEY_SIMPLEX
                    font_scale = 0.7
                    thickness = 2
                    (label_width, label_height), baseline = cv2.getTextSize(last_label, font, font_scale, thickness)
                    label_y = max(y1 - 10, label_height + 10)
                    label_x = x1
                    
                    cv2.rectangle(annotated_frame,
                                (label_x - 2, label_y - label_height - 5),
                                (label_x + label_width + 2, label_y + baseline + 2),
                                (0, 0, 255), -1)
                    cv2.putText(annotated_frame, last_label, (label_x, label_y),
                              font, font_scale, (255, 255, 255), thickness)
                
                annotated_frames += 1
            
            out.write(annotated_frame)
            
            if frame_count % 100 == 0:
                progress = (frame_count / total_frames * 100) if total_frames > 0 else 0
                logger.debug(f"video_annotator - annotate_blocked_person_video - Progress: {frame_count}/{total_frames} ({progress:.1f}%)")
        
        cap.release()
        out.release()
        
        logger.info(f"video_annotator - annotate_blocked_person_video - Processed {frame_count} frames ({processed_frames} with detection), annotated {annotated_frames} frames")
        
        # Validate output file
        if not os.path.exists(temp_output_path) or os.path.getsize(temp_output_path) < 5000:
            logger.error(f"video_annotator - annotate_blocked_person_video - Invalid output file")
            return None
        
        # Re-encode to H.264 for browser compatibility
        logger.info(f"video_annotator - annotate_blocked_person_video - Re-encoding to H.264")
        h264_output_path = temp_output_path.replace('_annotated_temp.mp4', '_annotated_h264.mp4')
        
        try:
            ffmpeg_cmd = [
                "ffmpeg",
                "-i", temp_output_path,
                "-c:v", "libx264",
                "-preset", "fast",
                "-crf", "23",
                "-an",
                "-movflags", "+faststart",
                "-pix_fmt", "yuv420p",
                "-y",
                h264_output_path
            ]
            
            result = subprocess.run(ffmpeg_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=300)
            
            if result.returncode != 0:
                logger.warning(f"video_annotator - annotate_blocked_person_video - FFmpeg re-encoding failed, using OpenCV output")
                h264_output_path = temp_output_path
            else:
                try:
                    os.remove(temp_output_path)
                except:
                    pass
                
                if not os.path.exists(h264_output_path) or os.path.getsize(h264_output_path) < 5000:
                    logger.error(f"video_annotator - annotate_blocked_person_video - H.264 output invalid")
                    return None
                
                logger.info(f"video_annotator - annotate_blocked_person_video - Successfully re-encoded to H.264")
        except Exception as e:
            logger.error(f"video_annotator - annotate_blocked_person_video - Error during re-encoding: {e}")
            h264_output_path = temp_output_path
        
        # Replace original video
        try:
            os.remove(input_video_path)
            os.rename(h264_output_path, input_video_path)
            logger.info(f"video_annotator - annotate_blocked_person_video - Replaced with annotated video")
            return video_path
        except Exception as e:
            logger.error(f"video_annotator - annotate_blocked_person_video - Error replacing video: {e}")
            return None
        
    except Exception as e:
        logger.error(f"video_annotator - annotate_blocked_person_video - Error annotating video: {e}", exc_info=True)
        return None

