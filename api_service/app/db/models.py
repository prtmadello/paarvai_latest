import uuid
from datetime import datetime
from enum import Enum as PyEnum
from sqlalchemy import Column, String, DateTime, ForeignKey, Integer, Float, ARRAY, JSON, Enum, Date, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import relationship

Base = declarative_base()

class PersonRole(PyEnum):
    employee = "employee"
    customer = "customer"
    unknown = "unknown"

class EventType(PyEnum):
    entry = "entry"
    exit = "exit"

class PersonDetails(Base):
    __tablename__ = "person_details"
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    person_name = Column(String(255), nullable=True)
    role = Column(Enum(PersonRole), default=PersonRole.unknown, nullable=False)
    designation = Column(String(100), nullable=True)
    status = Column(String(50), default="active", nullable=False)
    person_metadata = Column("metadata", JSONB, nullable=True)
    face_image_path = Column(String(500), nullable=True)  # Path to stored face image
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)
    
    face_embeddings = relationship("PersonFaceEmbeddings", back_populates="person", cascade="all, delete-orphan")
    daily_counts = relationship("DailyObjectCounts", back_populates="person")

class PersonFaceEmbeddings(Base):
    __tablename__ = "person_face_embeddings"
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    person_id = Column(UUID(as_uuid=True), ForeignKey("person_details.id", ondelete="CASCADE"), nullable=False)
    embedding_vector = Column(ARRAY(Float), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    
    person = relationship("PersonDetails", back_populates="face_embeddings")

class DailyObjectCounts(Base):
    __tablename__ = "daily_object_counts"
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    date = Column(DateTime, nullable=False)
    person_id = Column(UUID(as_uuid=True), ForeignKey("person_details.id", ondelete="SET NULL"), nullable=True)
    in_time = Column(DateTime, nullable=True)
    out_time = Column(DateTime, nullable=True)
    camera_id = Column(String(100), nullable=False)
    event_type = Column(Enum(EventType), nullable=False)
    gender = Column(String(50), nullable=True)  # Store gender for both known and unknown people
    status = Column(String(50), default="known", nullable=False)  # 'known' for recognized people, 'new' for unknown people
    track_id = Column(Integer, nullable=True)  # Track ID to link line crossing with recognition (1 line crossing = 1 entry)
    category = Column(String(50), default="customer", nullable=False)  # 'employee' or 'customer' - helps filter customers for trend graph
    
    person = relationship("PersonDetails", back_populates="daily_counts")

class IncidentAlert(Base):
    __tablename__ = "incident_alerts"
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    person_id = Column(UUID(as_uuid=True), ForeignKey("person_details.id", ondelete="SET NULL"), nullable=True)
    recognized_name = Column(String(255), nullable=True)
    camera_id = Column(String(100), nullable=False)
    gender = Column(String(50), nullable=True)
    face_id = Column(String(50), nullable=True)  # Changed from Integer to String to support "person_1" format
    alert_type = Column(String(50), default="blocked_person", nullable=False)
    video_file_path = Column(String(500), nullable=True)  # Path to recorded incident video
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    
    person = relationship("PersonDetails")

class DailyPeopleCounts(Base):

    __tablename__ = "daily_people_counts"
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    date = Column(Date, nullable=False, unique=True, index=True)
    
    # Customer counts
    customer_total_visited = Column(Integer, default=0, nullable=False)
    customer_live = Column(Integer, default=0, nullable=False)
    customer_known = Column(Integer, default=0, nullable=False)
    customer_unknown = Column(Integer, default=0, nullable=False)
    
    # Gender-specific customer counts
    customer_known_male = Column(Integer, default=0, nullable=False)
    customer_known_female = Column(Integer, default=0, nullable=False)
    customer_unknown_male = Column(Integer, default=0, nullable=False)
    customer_unknown_female = Column(Integer, default=0, nullable=False)
    
    # Employee counts
    employee_total_visited = Column(Integer, default=0, nullable=False)
    employee_live = Column(Integer, default=0, nullable=False)
    
    # Vehicle counts (for future use)
    vehicle_total_visited = Column(Integer, default=0, nullable=False)
    vehicle_live = Column(Integer, default=0, nullable=False)
    
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)
    
    __table_args__ = (
        UniqueConstraint('date', name='unique_daily_count_date'),
    )

class HeatmapData(Base):
    __tablename__ = "heatmap_data"
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    x = Column(Float, nullable=True)  # Pixel x (for backward compatibility)
    y = Column(Float, nullable=True)  # Pixel y (for backward compatibility)
    gx = Column(Integer, nullable=True)  # Grid x coordinate
    gy = Column(Integer, nullable=True)  # Grid y coordinate
    t = Column(Float, nullable=False)  # Total time spent
    track_id = Column(Integer, nullable=True)  # Track ID for person time tracking
    timestamp = Column(DateTime, nullable=False)
    camera_id = Column(String(100), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

