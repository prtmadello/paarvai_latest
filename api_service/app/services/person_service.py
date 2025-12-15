from sqlalchemy.orm import Session
from sqlalchemy import and_
from datetime import datetime, date
from api_service.app.db.models import PersonDetails, PersonFaceEmbeddings, DailyObjectCounts, PersonRole, EventType
import uuid
import numpy as np

class PersonService:
    def __init__(self, db: Session):
        self.db = db
    
    def get_all_embeddings(self):
        embeddings = self.db.query(PersonFaceEmbeddings).all()
        result = []
        for emb in embeddings:
            result.append({
                "person_id": str(emb.person_id),
                "embedding": np.array(emb.embedding_vector),
                "name": emb.person.person_name if emb.person else None,
                "role": emb.person.role.value if emb.person else None
            })
        return result
    
    def get_person_by_id(self, person_id: str):
        return self.db.query(PersonDetails).filter(PersonDetails.id == uuid.UUID(person_id)).first()
    
    def get_person_by_name(self, name: str):
        return self.db.query(PersonDetails).filter(PersonDetails.person_name == name).first()
    
    def create_person(self, name: str = None, role: PersonRole = PersonRole.unknown, designation: str = None, status: str = "active", meta_data: dict = None, face_image_path: str = None):
        person = PersonDetails(
            id=uuid.uuid4(),
            person_name=name,
            role=role,
            designation=designation,
            status=status,
            person_metadata=meta_data,
            face_image_path=face_image_path
        )
        self.db.add(person)
        self.db.commit()
        self.db.refresh(person)
        return person
    
    def add_embedding(self, person_id: str, embedding: np.ndarray):
        embedding_obj = PersonFaceEmbeddings(
            id=uuid.uuid4(),
            person_id=uuid.UUID(person_id),
            embedding_vector=embedding.tolist()
        )
        self.db.add(embedding_obj)
        self.db.commit()
        return embedding_obj
    
    def create_or_update_person_embedding(self, name: str, embedding: np.ndarray, role: PersonRole = PersonRole.unknown, designation: str = None, status: str = "active"):
        person = self.get_person_by_name(name)
        if not person:
            person = self.create_person(name=name, role=role, designation=designation, status=status)
        
        self.add_embedding(str(person.id), embedding)
        return person
    
    def record_event(self, person_id: str, camera_id: str, event_type: EventType, timestamp: datetime, gender: str = None, status: str = "known"):
        today = timestamp.date()
        start_of_day = datetime.combine(today, datetime.min.time())
        end_of_day = datetime.combine(today, datetime.max.time())
        
        person_uuid = uuid.UUID(person_id) if person_id else None
        
        # Determine category based on person's role
        category = "customer"  # Default to customer
        if person_uuid is not None:
            person = self.db.query(PersonDetails).filter(PersonDetails.id == person_uuid).first()
            if person and person.role == PersonRole.employee:
                category = "employee"
        
        if event_type == EventType.entry:
            # For visitors (person_uuid is None), always create new records
            # For known people, check for existing records to avoid duplicates
            if person_uuid is not None:
                existing = self.db.query(DailyObjectCounts).filter(
                    and_(
                        DailyObjectCounts.person_id == person_uuid,
                        DailyObjectCounts.camera_id == camera_id,
                        DailyObjectCounts.date >= start_of_day,
                        DailyObjectCounts.date <= end_of_day
                    )
                ).first()
                
                if existing:
                    existing.in_time = timestamp
                    existing.date = timestamp
                    if gender and not existing.gender:  # Only update if gender not already set
                        existing.gender = gender
                    if status and existing.status != status:  # Update status if provided
                        existing.status = status
                    # Update category based on role
                    existing.category = category
                    self.db.commit()
                    return
            
            # Create new record (for visitors or new entries)
            count = DailyObjectCounts(
                id=uuid.uuid4(),
                date=timestamp,
                person_id=person_uuid,
                in_time=timestamp,
                camera_id=camera_id,
                event_type=event_type,
                gender=gender,
                status=status,
                category=category
            )
            self.db.add(count)
            self.db.commit()
        else:
            existing = self.db.query(DailyObjectCounts).filter(
                and_(
                    DailyObjectCounts.person_id == person_uuid,
                    DailyObjectCounts.camera_id == camera_id,
                    DailyObjectCounts.date >= start_of_day,
                    DailyObjectCounts.date <= end_of_day
                )
            ).first()
            
            if existing:
                existing.out_time = timestamp
                self.db.commit()
            else:
                count = DailyObjectCounts(
                    id=uuid.uuid4(),
                    date=timestamp,
                    person_id=person_uuid,
                    out_time=timestamp,
                    camera_id=camera_id,
                    event_type=event_type,
                    gender=gender,
                    category=category
                )
                self.db.add(count)
                self.db.commit()

