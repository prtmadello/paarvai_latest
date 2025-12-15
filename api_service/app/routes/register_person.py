from fastapi import APIRouter, Depends, File, UploadFile, Form, HTTPException
from sqlalchemy.orm import Session
from api_service.app.db.session import get_db
from api_service.app.db.models import PersonDetails, PersonFaceEmbeddings, PersonRole
from api_service.app.utils.logger import get_logger
from api_service.app.utils.path_utils import get_ai_service_dir
from pydantic import BaseModel
from typing import Optional
import cv2
import numpy as np
import os
import uuid
from datetime import datetime
from insightface.app import FaceAnalysis

logger = get_logger(__name__)
router = APIRouter()

# Initialize FaceAnalysis model (singleton pattern)
_face_analyzer = None

def get_face_analyzer():
    """Get or create FaceAnalysis instance"""
    global _face_analyzer
    if _face_analyzer is None:
        logger.info("Initializing FaceAnalysis model...")
        _face_analyzer = FaceAnalysis(name="buffalo_l")
        _face_analyzer.prepare(ctx_id=0, det_size=(640, 640))
        logger.info("FaceAnalysis model initialized successfully!")
    return _face_analyzer

class RegisterPersonResponse(BaseModel):
    success: bool
    message: str
    person_id: Optional[str] = None
    person_name: Optional[str] = None
    role: Optional[str] = None
    status: Optional[str] = None

@router.post("/api/v1/register-person", response_model=RegisterPersonResponse)
async def register_person(
    name: str = Form(...),
    image: UploadFile = File(...),
    role: str = Form(...),  # "customer" or "employee"
    status: str = Form(...),  # "active" or "blocked"
    db: Session = Depends(get_db)
):
    """
    Register a new person with face recognition and embedding generation.
    
    Parameters:
    - name: Person's name
    - image: Face image file (jpg, jpeg, png)
    - role: "customer" or "employee"
    - status: "active" or "blocked"
    """
    try:
        # Validate role
        if role.lower() not in ["customer", "employee"]:
            raise HTTPException(
                status_code=400,
                detail="Role must be either 'customer' or 'employee'"
            )
        
        # Validate status
        if status.lower() not in ["active", "blocked"]:
            raise HTTPException(
                status_code=400,
                detail="Status must be either 'active' or 'blocked'"
            )
        
        # Validate image file type
        allowed_extensions = {'.jpg', '.jpeg', '.png', '.bmp'}
        file_ext = os.path.splitext(image.filename)[1].lower()
        if file_ext not in allowed_extensions:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid image format. Allowed formats: {', '.join(allowed_extensions)}"
            )
        
        # Read image file
        contents = await image.read()
        nparr = np.frombuffer(contents, np.uint8)
        img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
        
        if img is None:
            raise HTTPException(
                status_code=400,
                detail="Failed to decode image. Please ensure the file is a valid image."
            )
        
        # Get face analyzer and detect face
        analyzer = get_face_analyzer()
        faces = analyzer.get(img)
        
        if len(faces) == 0:
            raise HTTPException(
                status_code=400,
                detail="No face detected in the image. Please upload an image with a clear face."
            )
        
        # Use the first detected face (largest/primary face)
        face = faces[0]
        embedding = face.normed_embedding
        
        # Convert role and status to proper types
        person_role = PersonRole.customer if role.lower() == "customer" else PersonRole.employee
        person_status = status.lower()
        
        # Check if person already exists
        existing_person = db.query(PersonDetails).filter(
            PersonDetails.person_name == name
        ).first()
        
        if existing_person:
            # Update existing person
            existing_person.role = person_role
            existing_person.status = person_status
            existing_person.updated_at = datetime.utcnow()
            person = existing_person
            logger.info(f"Updated existing person: {name} (ID: {person.id})")
        else:
            # Create new person
            person = PersonDetails(
                id=uuid.uuid4(),
                person_name=name,
                role=person_role,
                status=person_status,
                created_at=datetime.utcnow(),
                updated_at=datetime.utcnow()
            )
            db.add(person)
            db.flush()  # Get the person ID
            logger.info(f"Created new person: {name} (ID: {person.id}, Role: {person_role.value}, Status: {person_status})")
        
        # Save face image to disk
        ai_service_dir = get_ai_service_dir()
        face_images_dir = os.path.join(ai_service_dir, "output", "face_images")
        os.makedirs(face_images_dir, exist_ok=True)
        
        # Generate unique filename: name_timestamp_uuid.jpg
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        unique_id = str(uuid.uuid4())[:8]
        safe_name = "".join(c if c.isalnum() or c in (' ', '-', '_') else '_' for c in name)
        safe_name = safe_name.replace(' ', '_')
        filename = f"{safe_name}_{timestamp}_{unique_id}{file_ext}"
        face_image_path = os.path.join(face_images_dir, filename)
        
        # Save image
        cv2.imwrite(face_image_path, img)
        
        # Update person with face image path (relative path for storage)
        relative_path = f"face_images/{filename}"
        person.face_image_path = relative_path
        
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
        db.refresh(person)
        
        logger.info(f"Successfully registered person: {name} with embedding and face image")
        
        return RegisterPersonResponse(
            success=True,
            message=f"Person '{name}' registered successfully",
            person_id=str(person.id),
            person_name=person.person_name,
            role=person.role.value,
            status=person.status
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error registering person: {e}", exc_info=True)
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail=f"Internal server error: {str(e)}"
        )

