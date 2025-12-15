import os
from datetime import datetime
from typing import Optional, Dict
from api_service.app.utils.logger import get_logger

# Import modular components
from api_service.app.services.incident_recording import (
    get_clip_config,
    load_camera_config,
    load_nvr_config,
    get_input_mode,
    get_video_file_path,
    is_video_file,
    record_camera_video,
    clip_video_file,
    extract_nvr_clip,
    annotate_blocked_person_video
)

logger = get_logger(__name__)

class VideoRecordingService:    
    def __init__(self, output_base_dir: str = None):
        from api_service.app.utils.path_utils import get_workspace_root
        
        if output_base_dir is None:
            workspace_root = get_workspace_root()
            output_base_dir = os.path.join(workspace_root, "ai_service", "incident_videos")
        
        self.output_base_dir = output_base_dir
        self._ensure_output_directory()
        
        # Load configurations using modular components
        self.camera_config = load_camera_config()
        self.nvr_config = load_nvr_config()
        
        # Load configurable clip window settings (default: 5s before/after, can be overridden)
        self.clip_seconds_before = get_clip_config("clip_seconds_before", 5)
        self.clip_seconds_after = get_clip_config("clip_seconds_after", 5)
    
    def _ensure_output_directory(self):
        """Ensure output directory exists"""
        os.makedirs(self.output_base_dir, exist_ok=True)
    
    def get_camera_url(self, camera_id: str) -> Optional[str]:
        """Get RTSP URL for the given camera_id"""
        return self.camera_config.get(camera_id)
    
    def record_incident_video(
        self,
        camera_id: str,
        incident_timestamp: datetime,
        alert_type: str,
        duration_seconds: int = 10,
        alert_id: str = None,
        video_file_path: Optional[str] = None,
        video_start_time: Optional[datetime] = None,
        incident_time_in_video: Optional[float] = None
    ) -> Optional[str]:
       
        # FIRST: If incident_time_in_video is provided, we're definitely in video file mode
        # Try to get video file path for this camera_id
        if incident_time_in_video is not None:
            logger.info(f"VideoRecordingService - record_incident_video - incident_time_in_video provided ({incident_time_in_video:.2f}s) - using video file mode")
            if not video_file_path:
                video_file_path = get_video_file_path(camera_id)
            
            if video_file_path and is_video_file(video_file_path):
                logger.info(f"VideoRecordingService - record_incident_video - Using video file: {video_file_path}")
                return self.clip_incident_video(
                    video_file_path=video_file_path,
                    incident_timestamp=incident_timestamp,
                    alert_type=alert_type,
                    video_start_time=video_start_time,
                    incident_time_in_video=incident_time_in_video,
                    alert_id=alert_id
                )
            else:
                logger.error(f"VideoRecordingService - record_incident_video - incident_time_in_video provided but video file not found for camera {camera_id}: {video_file_path}")
                return None
        
        # SECOND: Check input mode from config - if video mode, route directly to video clipping
        input_mode = get_input_mode()
        if input_mode == "video":
            logger.info(f"VideoRecordingService - record_incident_video - Input mode is VIDEO - routing to video clipping")
            
            # Get video file path from config or use provided one
            if not video_file_path:
                video_file_path = get_video_file_path(camera_id)
            
            if video_file_path and is_video_file(video_file_path):
                logger.info(f"VideoRecordingService - record_incident_video - Using video file: {video_file_path}")
                return self.clip_incident_video(
                    video_file_path=video_file_path,
                    incident_timestamp=incident_timestamp,
                    alert_type=alert_type,
                    video_start_time=video_start_time,
                    incident_time_in_video=incident_time_in_video,
                    alert_id=alert_id
                )
            else:
                logger.error(f"VideoRecordingService - record_incident_video - Video mode but video file not found: {video_file_path}")
                return None
        
        # THIRD: If video_file_path is explicitly provided, use it (even in camera mode)
        if video_file_path and is_video_file(video_file_path):
            logger.info(f"VideoRecordingService - record_incident_video - Explicit video file provided: {video_file_path}")
            return self.clip_incident_video(
                video_file_path=video_file_path,
                incident_timestamp=incident_timestamp,
                alert_type=alert_type,
                video_start_time=video_start_time,
                incident_time_in_video=incident_time_in_video,
                alert_id=alert_id
            )
        
        # FOURTH: When input_mode is "camera", prefer live recording over NVR playback
        # NVR playback is for historical incidents, live recording is for real-time incidents
        # (input_mode already retrieved on line 83)
        if input_mode == "camera":
            logger.info(f"VideoRecordingService - record_incident_video - Input mode is CAMERA - using live camera recording")
            camera_url = self.get_camera_url(camera_id)
            
            if not camera_url:
                logger.error(f"VideoRecordingService - record_incident_video - Camera URL not found for camera_id: {camera_id}")
                return None
            
            # Final check: if camera_url is actually a video file, route to clipping
            if is_video_file(camera_url):
                logger.warning(f"VideoRecordingService - record_incident_video - Camera URL is actually a video file: {camera_url} - routing to video clipping")
                return self.clip_incident_video(
                    video_file_path=camera_url,
                    incident_timestamp=incident_timestamp,
                    alert_type=alert_type,
                    video_start_time=video_start_time,
                    incident_time_in_video=incident_time_in_video,
                    alert_id=alert_id
                )
            
            # Use live RTSP recording for real-time incidents
            return record_camera_video(
                camera_url=camera_url,
                camera_id=camera_id,
                incident_timestamp=incident_timestamp,
                alert_type=alert_type,
                output_base_dir=self.output_base_dir,
                duration_seconds=duration_seconds
            )
        
        # FIFTH: If NVR is enabled and not in camera mode, try NVR playback (for historical incidents)
        if self.nvr_config.get("enabled", False):
            logger.info(f"VideoRecordingService - record_incident_video - NVR mode enabled - using NVR playback")
            camera_url = self.get_camera_url(camera_id)
            if not camera_url:
                logger.error(f"VideoRecordingService - record_incident_video - Camera URL not found for camera_id: {camera_id}")
                return None
            return extract_nvr_clip(
                camera_url=camera_url,
                camera_id=camera_id,
                incident_timestamp=incident_timestamp,
                output_base_dir=self.output_base_dir,
                nvr_config=self.nvr_config,
                pre_seconds=self.clip_seconds_before,
                post_seconds=self.clip_seconds_after,
                alert_type=alert_type,
                alert_id=alert_id
            )
        
        # SIXTH: Fallback to live recording if NVR not enabled
        logger.info(f"VideoRecordingService - record_incident_video - Using live camera recording (fallback)")
        camera_url = self.get_camera_url(camera_id)

        if not camera_url:
            logger.error(f"VideoRecordingService - record_incident_video - Camera URL not found for camera_id: {camera_id}")
            return None
        
        # Final check: if camera_url is actually a video file, route to clipping
        if is_video_file(camera_url):
            logger.warning(f"VideoRecordingService - record_incident_video - Camera URL is actually a video file: {camera_url} - routing to video clipping")
            return self.clip_incident_video(
                video_file_path=camera_url,
                incident_timestamp=incident_timestamp,
                alert_type=alert_type,
                video_start_time=video_start_time,
                incident_time_in_video=incident_time_in_video,
                alert_id=alert_id
            )

        # Use modular video recorder for live recording
        return record_camera_video(
            camera_url=camera_url,
            camera_id=camera_id,
            incident_timestamp=incident_timestamp,
            alert_type=alert_type,
            output_base_dir=self.output_base_dir,
            duration_seconds=duration_seconds
        )

    def clip_incident_video(
        self,
        video_file_path: str,
        incident_timestamp: datetime,
        alert_type: str,
        video_start_time: Optional[datetime] = None,
        incident_time_in_video: Optional[float] = None,
        seconds_before: Optional[int] = None,
        seconds_after: Optional[int] = None,
        alert_id: str = None
    ) -> Optional[str]:
      
        # Use configurable defaults if not provided
        if seconds_before is None:
            seconds_before = self.clip_seconds_before
        if seconds_after is None:
            seconds_after = self.clip_seconds_after
        
        return clip_video_file(
            video_file_path=video_file_path,
            incident_timestamp=incident_timestamp,
            alert_type=alert_type,
            output_base_dir=self.output_base_dir,
            video_start_time=video_start_time,
            incident_time_in_video=incident_time_in_video,
            seconds_before=seconds_before,
            seconds_after=seconds_after,
            alert_id=alert_id
        )

    
    def record_incident_video_async(self,
                                   camera_id: str,
                                   incident_timestamp: datetime,
                                   alert_type: str,
                                   duration_seconds: int = 10,
                                   alert_id: str = None,
                                   video_file_path: Optional[str] = None,
                                   video_start_time: Optional[datetime] = None,
                                   incident_time_in_video: Optional[float] = None) -> None:
        import threading
        
        def _record():
            video_path = self.record_incident_video(
                camera_id=camera_id,
                incident_timestamp=incident_timestamp,
                alert_type=alert_type,
                duration_seconds=duration_seconds,
                alert_id=alert_id,
                video_file_path=video_file_path,
                video_start_time=video_start_time,
                incident_time_in_video=incident_time_in_video
            )
            
            if alert_id and video_path:
                try:
                    from api_service.app.db.session import SessionLocal
                    from api_service.app.db.models import IncidentAlert
                    import uuid as uuid_lib
                    
                    db = SessionLocal()
                    try:
                        alert_uuid = uuid_lib.UUID(alert_id) if isinstance(alert_id, str) else alert_id
                        alert = db.query(IncidentAlert).filter(IncidentAlert.id == alert_uuid).first()
                        if alert:
                            # Store relative path (from ai_service/)
                            workspace_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))
                            ai_service_dir = os.path.join(workspace_root, "ai_service")
                            if video_path.startswith(ai_service_dir):
                                relative_path = os.path.relpath(video_path, ai_service_dir)
                                alert.video_file_path = relative_path
                            else:
                                alert.video_file_path = video_path
                            db.commit()
                            logger.info(f"VideoRecordingService - record_incident_video_async - Updated alert {alert_id} with video path: {alert.video_file_path}")
                            
                            # For blocked_person alerts, annotate the video immediately after recording
                            if alert_type == "blocked_person":
                                logger.info(f"VideoRecordingService - record_incident_video_async - Triggering video annotation for blocked person alert {alert_id}")
                                
                                # Refresh to get latest alert data
                                db.refresh(alert)
                                
                                # Annotate video using modular component
                                annotated_path = annotate_blocked_person_video(
                                    video_path=alert.video_file_path,
                                    person_id=str(alert.person_id) if alert.person_id else None,
                                    face_id=alert.face_id,
                                    recognized_name=alert.recognized_name,
                                    gender=alert.gender
                                )
                                
                                if annotated_path:
                                    # Update database with annotated video path (same path, but video is now annotated)
                                    alert.video_file_path = annotated_path
                                    db.commit()
                                    logger.info(f"VideoRecordingService - record_incident_video_async - Video annotated and original replaced for alert {alert_id}")
                                else:
                                    logger.warning(f"VideoRecordingService - record_incident_video_async - Video annotation failed for alert {alert_id}, keeping original video")
                    finally:
                        db.close()
                except Exception as e:
                    logger.error(f"VideoRecordingService - record_incident_video_async - Error updating alert with video path: {e}")
        
        thread = threading.Thread(target=_record, daemon=True)
        thread.start()
        logger.info(f"VideoRecordingService - record_incident_video_async - Started async video recording for incident: {alert_type} on camera {camera_id}")


_video_service = None

def get_video_service() -> VideoRecordingService:
    global _video_service
    if _video_service is None:
        _video_service = VideoRecordingService()
    return _video_service

