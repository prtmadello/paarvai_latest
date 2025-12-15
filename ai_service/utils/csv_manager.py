import os
import csv
import threading
from datetime import datetime
from typing import List, Optional

from ai_service.utils.logger import get_logger

logger = get_logger(__name__)


class SharedCSVManager:
    
    def __init__(self, output_dir: str):
        self.output_dir = output_dir
        self.face_csv_path = None
        self.human_csv_path = None
        self.face_csv_file = None
        self.human_csv_file = None
        self.face_csv_writer = None
        self.human_csv_writer = None
        self.current_date = None
        self.face_lock = threading.Lock()
        self.human_lock = threading.Lock()
        
        # CSV headers
        self.face_headers = ['timestamp', 'frame_number', 'source_id', 'identity_id', 'name', 'category', 'gender', 'bbox_x1',
                             'bbox_y1', 'bbox_x2', 'bbox_y2', 'is_new_identity']
        self.human_headers = ['timestamp', 'frame_number', 'source_id', 'track_id', 'confidence', 'bbox_x1', 'bbox_y1', 'bbox_x2',
                             'bbox_y2']
        
        # Initialize files for current date
        self._update_files_for_date()
    
    def _get_date_str(self):
        """Get current date string in YYYYMMDD format"""
        return datetime.now().strftime("%Y%m%d")
    
    def _update_files_for_date(self):
        """Update CSV files if date has changed"""
        current_date = self._get_date_str()
        
        if self.current_date != current_date:
            # Date changed - close old files and open new ones
            self._close_files()
            self.current_date = current_date
            
            # Setup face CSV
            self.face_csv_path = os.path.join(self.output_dir, f"faces_{current_date}.csv")
            file_exists = os.path.exists(self.face_csv_path)
            file_is_empty = not file_exists or os.path.getsize(self.face_csv_path) == 0
            self.face_csv_file = open(self.face_csv_path, "a", newline="")
            self.face_csv_writer = csv.writer(self.face_csv_file)
            
            # Write header only if file is new or empty
            if file_is_empty:
                self.face_csv_writer.writerow(self.face_headers)
                self.face_csv_file.flush()
                logger.info(f"Created new face CSV: {self.face_csv_path}")
            else:
                logger.info(f"Appending to existing face CSV: {self.face_csv_path}")
            
            # Setup human CSV
            self.human_csv_path = os.path.join(self.output_dir, f"humans_{current_date}.csv")
            file_exists = os.path.exists(self.human_csv_path)
            file_is_empty = not file_exists or os.path.getsize(self.human_csv_path) == 0
            self.human_csv_file = open(self.human_csv_path, "a", newline="")
            self.human_csv_writer = csv.writer(self.human_csv_file)
            
            # Write header only if file is new or empty
            if file_is_empty:
                self.human_csv_writer.writerow(self.human_headers)
                self.human_csv_file.flush()
                logger.info(f"Created new human CSV: {self.human_csv_path}")
            else:
                logger.info(f"Appending to existing human CSV: {self.human_csv_path}")
    
    def _close_files(self):
        """Close CSV files"""
        if self.face_csv_file:
            try:
                self.face_csv_file.close()
            except Exception:
                pass
            self.face_csv_file = None
            self.face_csv_writer = None
        
        if self.human_csv_file:
            try:
                self.human_csv_file.close()
            except Exception:
                pass
            self.human_csv_file = None
            self.human_csv_writer = None
    
    def write_face_row(self, row_data: List):
        """Thread-safe write to face CSV"""
        with self.face_lock:
            # Check if date changed and update files if needed
            if self._get_date_str() != self.current_date:
                self._update_files_for_date()
            
            if self.face_csv_writer:
                self.face_csv_writer.writerow(row_data)
                self.face_csv_file.flush()  # Ensure data is written immediately
    
    def write_human_row(self, row_data: List):
        """Thread-safe write to human CSV"""
        with self.human_lock:
            # Check if date changed and update files if needed
            if self._get_date_str() != self.current_date:
                self._update_files_for_date()
            
            if self.human_csv_writer:
                self.human_csv_writer.writerow(row_data)
                self.human_csv_file.flush()  # Ensure data is written immediately
    
    def get_max_track_id(self) -> int:
        """Get the maximum track_id from today's human CSV file"""
        max_track_id = 0
        current_date = self._get_date_str()
        human_csv_path = os.path.join(self.output_dir, f"humans_{current_date}.csv")
        
        if os.path.exists(human_csv_path) and os.path.getsize(human_csv_path) > 0:
            try:
                with open(human_csv_path, 'r', newline='') as f:
                    reader = csv.reader(f)
                    # Skip header
                    next(reader, None)
                    # track_id is at index 3 (after timestamp, frame_number, source_id)
                    for row in reader:
                        if len(row) > 3:
                            try:
                                track_id = int(row[3])
                                max_track_id = max(max_track_id, track_id)
                            except (ValueError, IndexError):
                                continue
            except Exception as e:
                logger.warning(f"Error reading max track_id from CSV: {e}")
        
        return max_track_id
    
    def close(self):
        """Close all CSV files"""
        with self.face_lock:
            with self.human_lock:
                self._close_files()


# Global shared CSV manager instance
_shared_csv_manager: Optional[SharedCSVManager] = None
_csv_manager_lock = threading.Lock()


def get_shared_csv_manager(output_dir: str) -> SharedCSVManager:
    """Get or create the shared CSV manager instance"""
    global _shared_csv_manager
    with _csv_manager_lock:
        if _shared_csv_manager is None:
            _shared_csv_manager = SharedCSVManager(output_dir)
        return _shared_csv_manager


def close_shared_csv_manager():
    """Close and reset the shared CSV manager instance"""
    global _shared_csv_manager
    with _csv_manager_lock:
        if _shared_csv_manager:
            try:
                _shared_csv_manager.close()
                logger.info("Shared CSV manager closed")
            except Exception as e:
                logger.exception(f"Error closing shared CSV manager: {e}")
            _shared_csv_manager = None

