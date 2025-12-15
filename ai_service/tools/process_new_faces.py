import os
import sys
import cv2
import numpy as np
from pathlib import Path
from typing import Optional, Tuple
import argparse

# Add parent directories to path
sys.path.insert(0, str(Path(__file__).parent.parent.parent))
sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent / "api_service"))

from insightface.app import FaceAnalysis
from api_service.app.db.session import SessionLocal
from api_service.app.db.models import PersonDetails, PersonFaceEmbeddings, PersonRole
# from ai_service.utils.face_validation import is_face_valid_for_recognition  # Validation disabled
import uuid
from datetime import datetime


class NewFaceProcessor:
    def __init__(self):
        print("Initializing FaceAnalysis model...")
        self.app = FaceAnalysis(name="buffalo_l")
        self.app.prepare(ctx_id=0, det_size=(640, 640))
        print("Model initialized successfully!")
    
    def extract_person_name(self, filename: str) -> str:
        name = os.path.splitext(filename)[0]
        name = os.path.basename(name)
        return name.strip()
    
    def detect_and_validate_face(self, image: np.ndarray) -> Optional[Tuple[np.ndarray, dict]]:
        faces = self.app.get(image)
        
        if len(faces) == 0:
            return None
        
        # Use the first detected face (largest/primary face)
        face = faces[0]
        
        # Extract face information
        x1, y1, x2, y2 = face.bbox.astype(int)
        frame_h, frame_w = image.shape[:2]
        
        # Get yaw angle if available
        yaw = 0.0
        if hasattr(face, 'pose') and face.pose is not None:
            yaw = face.pose[0]
        
        # Get landmarks if available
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
        
        # Validation disabled - process all detected faces
        # Get normalized embedding
        embedding = face.normed_embedding
        
        face_info = {
            "bbox": (x1, y1, x2, y2),
            "landmarks": landmarks,
            "yaw": yaw,
            "size": (x2 - x1, y2 - y1)
        }
        
        return (embedding, face_info)
    
    def process_image(self, image_path: str) -> Optional[Tuple[np.ndarray, str]]:
        filename = os.path.basename(image_path)
        person_name = self.extract_person_name(filename)
                
        # Read image
        image = cv2.imread(image_path)
        if image is None:
            print(f"Failed to read image: {image_path}")
            return None
        
        # Detect face (validation disabled)
        result = self.detect_and_validate_face(image)
        if result is None:
            print(f"No face detected in: {filename}")
            return None
        
        embedding, face_info = result
        bbox = face_info["bbox"]
        size = face_info["size"]
        
        print(f"Face detected: bbox={bbox}, size={size[0]}x{size[1]}, yaw={face_info['yaw']:.1f}°")
        
        return (embedding, person_name)
    
    def store_in_database(self, embedding: np.ndarray, person_name: str, role: PersonRole = PersonRole.customer):

        db = SessionLocal()
        try:
            # Check if person already exists
            person = db.query(PersonDetails).filter(
                PersonDetails.person_name == person_name
            ).first()
            
            if person:
                print(f"  ℹ️  Person '{person_name}' already exists (ID: {person.id})")
                # Update role if needed
                if person.role != role:
                    person.role = role
                    person.updated_at = datetime.utcnow()
                    db.commit()
                    print(f"  🔄 Updated role to: {role.value}")
            else:
                # Create new person
                person = PersonDetails(
                    id=uuid.uuid4(),
                    person_name=person_name,
                    role=role,
                    status="active",
                    created_at=datetime.utcnow(),
                    updated_at=datetime.utcnow()
                )
                db.add(person)
                db.flush()  # Get the person ID
                print(f"  ✅ Created person: '{person_name}' (ID: {person.id}, Role: {role.value})")
            
            # Create face embedding record
            embedding_vector = embedding.flatten().tolist()
            face_embedding = PersonFaceEmbeddings(
                id=uuid.uuid4(),
                person_id=person.id,
                embedding_vector=embedding_vector,
                created_at=datetime.utcnow()
            )
            db.add(face_embedding)
            db.commit()
            
            print(f"  💾 Stored embedding for '{person_name}'")
            return True
            
        except Exception as e:
            print(f"Database error: {e}")
            db.rollback()
            import traceback
            traceback.print_exc()
            return False
        finally:
            db.close()
    
    def process_directory(self, directory_path: str, role: PersonRole = PersonRole.customer):
        directory = Path(directory_path)
        
        if not directory.exists():
            print(f"Directory not found: {directory_path}")
            return
        
        if not directory.is_dir():
            print(f"Path is not a directory: {directory_path}")
            return
        
        # Find all image files
        image_extensions = {'.jpg', '.jpeg', '.png', '.bmp', '.tiff', '.tif'}
        image_files = [
            f for f in directory.iterdir()
            if f.is_file() and f.suffix.lower() in image_extensions
        ]
        
        if len(image_files) == 0:
            print(f"No image files found in: {directory_path}")
            return
        
        print(f"\nFound {len(image_files)} image(s) in: {directory_path}")
        print(f"Role: {role.value}\n")
        
        processed = 0
        skipped = 0
        errors = 0
        
        for image_file in sorted(image_files):
            try:
                result = self.process_image(str(image_file))
                
                if result is None:
                    skipped += 1
                    continue
                
                embedding, person_name = result
                
                # Store in database
                success = self.store_in_database(embedding, person_name, role)
                
                if success:
                    processed += 1
                else:
                    errors += 1
                    
            except Exception as e:
                print(f"Error processing {image_file.name}: {e}")
                errors += 1
                import traceback
                traceback.print_exc()
    
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        '--dir',
        type=str,
        default=None,
        help='Directory containing face images (default: ai_service/models/known_faces/New)'
    )
    
    parser.add_argument(
        '--role',
        type=str,
        choices=['customer', 'employee', 'unknown'],
        default='customer',
        help='Person role to assign (default: customer)'
    )
    
    args = parser.parse_args()
    
    # Determine directory path
    if args.dir:
        directory_path = args.dir
    else:
        # Try multiple possible locations
        script_dir = Path(__file__).parent
        ai_service_dir = script_dir.parent
        
        # Try models/newfaces/new first (as mentioned by user)
        possible_paths = [
            ai_service_dir / "models" / "newfaces" / "new",
            ai_service_dir / "models" / "known_faces" / "New",
            ai_service_dir / "models" / "newfaces" / "New",
        ]
        
        directory_path = None
        for path in possible_paths:
            if path.exists() and path.is_dir():
                directory_path = path
                break
        
        if directory_path is None:
            # Default to models/known_faces/New (create if needed)
            directory_path = ai_service_dir / "models" / "known_faces" / "New"
            print(f"Using default directory: {directory_path}")
            print(f"   (Directory will be created if it doesn't exist)")
    
    # Convert role string to enum
    role_map = {
        'customer': PersonRole.customer,
        'employee': PersonRole.employee,
        'unknown': PersonRole.unknown
    }
    role = role_map[args.role]
    
    # Process images
    processor = NewFaceProcessor()
    processor.process_directory(str(directory_path), role)


if __name__ == "__main__":
    main()

