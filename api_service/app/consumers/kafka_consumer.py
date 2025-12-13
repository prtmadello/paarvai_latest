from kafka import KafkaConsumer
import json
from datetime import datetime, timedelta
from sqlalchemy import and_
from api_service.app.db.session import SessionLocal
from api_service.app.services.person_service import PersonService
from api_service.app.db.models import PersonRole, EventType, IncidentAlert, DailyObjectCounts, PersonDetails
from api_service.app.services.alert_service import send_alert
from api_service.app.services.alert_cooldown_service import should_trigger_alert
from api_service.app.services.video_recording_service import get_video_service
from api_service.app.services.count_service import get_count_service
from api_service.app.services.daily_count_service import DailyCountService
from api_service.app.services.zone_monitoring_service import ZoneMonitoringService
from api_service.app.services.zone_counting_service import ZoneCountingService
from api_service.app.services.heatmap_service import Zone, ZoneManager, load_heatmap_zones, GRID_SIZE
from api_service.app.db.models import HeatmapData
from api_service.app.utils.logger import get_logger
import os
import uuid

logger = get_logger(__name__)

class KafkaEventConsumer:
    def __init__(self):
        kafka_config = self._load_kafka_config()
        self.broker = kafka_config.get("broker", "localhost:9092")
        self.topic = kafka_config.get("topic", "human_events")
        
        # Initialize zone monitoring service (for time-based violations)
        self.zone_monitor = ZoneMonitoringService()
        
        # Initialize zone counting service (for people count alerts)
        self.zone_counter = ZoneCountingService()
        
        # Initialize heatmap zone manager
        heatmap_zones, _ = load_heatmap_zones()  # Returns (zones, time_cfg)
        self.heatmap_manager = ZoneManager(heatmap_zones)
        self.heatmap_frame_dict = {}
        
        if not self.broker:
            raise ValueError("Kafka broker not configured. Please set broker in config/kafka.yml")
        if not self.topic:
            raise ValueError("Kafka topic not configured. Please set topic in config/kafka.yml")
        
        # alert topic
        alert_topic = self.topic.replace("human_events", "alert_events") if "human_events" in self.topic else f"{self.topic}_alerts"
        
        logger.info("KafkaEventConsumer - __init__ - Initializing Kafka consumer...")
        logger.info(f"KafkaEventConsumer - __init__ - Broker: {self.broker}")
        logger.info(f"KafkaEventConsumer - __init__ - Topics: {self.topic}, {alert_topic}")
        
        try:
            # Verify topics exist before subscribing
            self._verify_topics_exist([self.topic, alert_topic])
            
            # Try IPv4 first if localhost (some direct Kafka installations only listen on IPv4)
            broker_list = self.broker
            if "localhost" in self.broker or "127.0.0.1" in self.broker:
                # Try 127.0.0.1 explicitly to force IPv4
                broker_list = self.broker.replace("localhost", "127.0.0.1")
                logger.debug(f"KafkaEventConsumer - __init__ - Using IPv4 address: {broker_list}")
            
            self.consumer = KafkaConsumer(
                self.topic,
                alert_topic,
                bootstrap_servers=broker_list,
                value_deserializer=lambda m: json.loads(m.decode('utf-8')),
                auto_offset_reset='latest',
                enable_auto_commit=True,
                group_id='api_service_group',
                api_version=(0, 10, 1)  # Explicit API version for compatibility
            )
            logger.info("KafkaEventConsumer - __init__ - Kafka consumer initialized successfully")
        except Exception as e:
            logger.error(f"KafkaEventConsumer - __init__ - Failed to initialize Kafka consumer: {e}")
            logger.error(f"KafkaEventConsumer - __init__ - Make sure Kafka is running at {self.broker}")
            logger.error(f"KafkaEventConsumer - __init__ - If using direct Kafka (not Docker), make sure topics '{self.topic}' and '{alert_topic}' exist")
            import traceback
            traceback.print_exc()
            raise
    
    def _verify_topics_exist(self, topics):
        """Verify that topics exist, create them if they don't (for direct Kafka installations)"""
        try:
            from kafka import KafkaAdminClient
            from kafka.admin import NewTopic
            from kafka.errors import TopicAlreadyExistsError
            
            # Use IPv4 for admin client too
            broker_list = self.broker.replace("localhost", "127.0.0.1") if "localhost" in self.broker else self.broker
            admin_client = KafkaAdminClient(
                bootstrap_servers=broker_list,
                api_version=(0, 10, 1)
            )
            
            try:
                existing_topics = admin_client.list_topics()
            except Exception as e:
                logger.warning(f"KafkaEventConsumer - _verify_topics_exist - Could not list existing topics: {e}")
                existing_topics = []
            
            missing_topics = [t for t in topics if t not in existing_topics]
            
            if missing_topics:
                logger.info(f"KafkaEventConsumer - _verify_topics_exist - Topics do not exist: {missing_topics}")
                logger.info("KafkaEventConsumer - _verify_topics_exist - Attempting to create them automatically...")
                
                topics_to_create = [NewTopic(name=topic, num_partitions=1, replication_factor=1) for topic in missing_topics]
                
                try:
                    admin_client.create_topics(new_topics=topics_to_create, validate_only=False)
                    logger.info(f"KafkaEventConsumer - _verify_topics_exist - Successfully created topics: {missing_topics}")
                except TopicAlreadyExistsError:
                    logger.debug("KafkaEventConsumer - _verify_topics_exist - Topics already exist (created by another process)")
                except Exception as e:
                    logger.error(f"KafkaEventConsumer - _verify_topics_exist - Could not create topics: {e}")
                    logger.error("KafkaEventConsumer - _verify_topics_exist - Topics must be created manually for the consumer to work!")
                    logger.error("KafkaEventConsumer - _verify_topics_exist - Run these commands:")
                    for topic in missing_topics:
                        logger.error(f"KafkaEventConsumer - _verify_topics_exist - kafka-topics.sh --create --topic {topic} --bootstrap-server {broker_list} --partitions 1 --replication-factor 1")
                    raise
            else:
                logger.debug(f"KafkaEventConsumer - _verify_topics_exist - All required topics exist: {topics}")
            
            admin_client.close()
        except Exception as e:
            logger.error(f"KafkaEventConsumer - _verify_topics_exist - Could not verify/create topics: {e}")
            logger.error("KafkaEventConsumer - _verify_topics_exist - Consumer may not receive messages if topics don't exist!")
            import traceback
            traceback.print_exc()
            # Don't raise - let consumer try anyway, but user is warned
    
    def _load_kafka_config(self):
        import yaml
        from api_service.app.utils.path_utils import get_api_service_dir
        
        api_service_dir = get_api_service_dir()
        config_path = os.path.join(api_service_dir, "config", "kafka.yml")
        if os.path.exists(config_path):
            with open(config_path, 'r') as f:
                return yaml.safe_load(f)
        return {}
    
    def process_event(self, event_data: dict):
        db = SessionLocal()
        try:
            service = PersonService(db)
            
            person_id = event_data.get("person_id")
            recognized_name = event_data.get("recognized_name")
            camera_id = event_data.get("camera_id")
            gender = event_data.get("gender")
            timestamp_str = event_data.get("timestamp")
            event_type_str = event_data.get("event_type")
            face_image_path = event_data.get("face_image_path")
            category = event_data.get("category")  # Get category from AI service
            
            if timestamp_str:
                timestamp = datetime.fromisoformat(timestamp_str)
            else:
                timestamp = datetime.utcnow()
            
            # Handle "recognition" event type (for camera_7 - stats only, no entry/exit)
            if event_type_str == "recognition":
                # This is just a recognition event for stats (known/unknown, employee, gender)
                # Don't update entry/exit counts, just update recognition stats
                logger.info(f"KafkaEventConsumer - process_event - Recognition event (stats only): person_id={person_id}, name={recognized_name}, camera_id={camera_id}, category={category}, gender={gender}, is_known={recognized_name and recognized_name != 'Unknown'}")
                
                # Determine role from category
                role = PersonRole.unknown
                if category:
                    if category == "employee":
                        role = PersonRole.employee
                    elif category in ["customer", "visitor"]:
                        role = PersonRole.customer if category == "customer" else PersonRole.unknown
                elif recognized_name and recognized_name != "Unknown":
                    # Fallback: if no category, check existing person or default logic
                    person = service.get_person_by_name(recognized_name)
                    if person:
                        role = person.role
                    else:
                        # Default: if recognized name exists but no category, assume employee
                        role = PersonRole.employee
                
                # Create or update person record for stats
                if recognized_name and recognized_name != "Unknown":
                    person = service.get_person_by_name(recognized_name)
                    if not person:
                        person = service.create_person(name=recognized_name, role=role, meta_data={"gender": gender}, face_image_path=face_image_path)
                    else:
                        # Update role if category suggests different role
                        if category and category == "employee":
                            person.role = PersonRole.employee
                            role = PersonRole.employee
                        elif category and category in ["customer", "visitor"] and person.role == PersonRole.employee:
                            person.role = PersonRole.customer if category == "customer" else PersonRole.unknown
                            role = person.role
                        
                        # Update face_image_path if provided
                        # Always update if a new path is provided (even if person already has one)
                        # This ensures the image path is always current and valid
                        if face_image_path:
                            person.face_image_path = face_image_path
                            logger.debug(f"KafkaEventConsumer - process_event - Updated face_image_path for {recognized_name}: {face_image_path}")
                        
                        # Commit if there are any updates
                        if face_image_path or (category and person.role != role):
                            db.commit()
                
                # Update recognition stats (known/unknown, gender, employee) without affecting live/total counts
                # This is for camera_7 where line crossing handles entry/exit
                daily_count_service = DailyCountService(db)
                is_known = recognized_name and recognized_name != "Unknown"
                
                # Update stats for both employees and customers
                # Note: This updates known/unknown, gender, and employee counts, but NOT live/total customer counts
                # Live/total are handled by line crossing events
                try:
                    count_record = daily_count_service.get_or_create_today()
                    
                    if role == PersonRole.employee:
                        # Employee recognition - update employee count
                        # Only increment if this employee hasn't been counted today yet
                        # Check if we already have an entry event for this person today
                        today = timestamp.date()
                        start_of_day = datetime.combine(today, datetime.min.time())
                        end_of_day = datetime.combine(today, datetime.max.time())
                        
                        # Check if entry event already exists for this person today
                        existing_entry = None
                        if person_id and not person_id.startswith("visitor_"):
                            try:
                                person_uuid = uuid.UUID(person_id) if isinstance(person_id, str) else person_id
                                existing_entry = db.query(DailyObjectCounts).filter(
                                    and_(
                                        DailyObjectCounts.person_id == person_uuid,
                                        DailyObjectCounts.event_type == EventType.entry,
                                        DailyObjectCounts.date >= start_of_day,
                                        DailyObjectCounts.date <= end_of_day
                                    )
                                ).first()
                            except (ValueError, TypeError):
                                # person_id is not a valid UUID, skip check
                                existing_entry = None
                        
                        if not existing_entry:
                            # First time this employee is recognized today - increment counts
                            count_record.employee_total_visited += 1
                            count_record.employee_live += 1
                            logger.info(f"KafkaEventConsumer - process_event - Employee recognized (first time today): {recognized_name}, employee_total={count_record.employee_total_visited}, employee_live={count_record.employee_live}")
                            
                            # Record entry event in DailyObjectCounts for visited people API
                            if person_id and not person_id.startswith("visitor_"):
                                try:
                                    service.record_event(person_id, camera_id, EventType.entry, timestamp, gender=gender, status="known")
                                except Exception as e:
                                    logger.error(f"KafkaEventConsumer - process_event - Error recording employee entry event: {e}")
                        else:
                            logger.debug(f"KafkaEventConsumer - process_event - Employee already counted today: {recognized_name}")
                    elif role == PersonRole.customer or role == PersonRole.unknown:
                        # Customer recognition - UPDATE existing entry created by line crossing
                        # Don't create new entries - line crossing already created the entry
                        # Just update the entry with recognition info (name, gender, status)
                        track_id = event_data.get("track_id")
                        
                        if track_id is not None:
                            # Find entry created by line crossing for this track_id
                            today = timestamp.date()
                            start_of_day = datetime.combine(today, datetime.min.time())
                            end_of_day = datetime.combine(today, datetime.max.time())
                            
                            entry = db.query(DailyObjectCounts).filter(
                                and_(
                                    DailyObjectCounts.track_id == track_id,
                                    DailyObjectCounts.camera_id == camera_id,
                                    DailyObjectCounts.event_type == EventType.entry,
                                    DailyObjectCounts.date >= start_of_day,
                                    DailyObjectCounts.date <= end_of_day
                                )
                            ).first()
                            
                            if entry:
                                # Update existing entry with recognition info
                                if is_known and person_id and not person_id.startswith("visitor_"):
                                    try:
                                        person_uuid = uuid.UUID(person_id) if isinstance(person_id, str) else person_id
                                        entry.person_id = person_uuid
                                        entry.status = "known"
                                        if gender:
                                            entry.gender = gender
                                        # Update category based on role
                                        person = db.query(PersonDetails).filter(PersonDetails.id == person_uuid).first()
                                        if person and person.role == PersonRole.employee:
                                            entry.category = "employee"
                                        else:
                                            entry.category = "customer"
                                        db.commit()
                                        logger.debug(f"KafkaEventConsumer - process_event - Updated entry for track_id={track_id} with known person: {recognized_name}")
                                    except (ValueError, TypeError) as e:
                                        logger.warning(f"KafkaEventConsumer - process_event - Invalid person_id: {person_id}, {e}")
                                else:
                                    # Unknown person - just update gender if available
                                    if gender:
                                        entry.gender = gender
                                    entry.status = "new"
                                    entry.category = "customer"  # Unknown persons are customers
                                    db.commit()
                                    logger.debug(f"KafkaEventConsumer - process_event - Updated entry for track_id={track_id} with unknown person info, gender={gender}")
                            else:
                                logger.debug(f"KafkaEventConsumer - process_event - No entry found for track_id={track_id}, may not have crossed line yet")
                        else:
                            logger.debug(f"KafkaEventConsumer - process_event - No track_id in recognition event, cannot link to line crossing entry")
                        
                        # Update stats (can increment multiple times for stats tracking)
                        if is_known:
                            # Increment known customer count
                            count_record.customer_known += 1
                            if gender and gender.lower() == "male":
                                count_record.customer_known_male += 1
                            elif gender and gender.lower() == "female":
                                count_record.customer_known_female += 1
                        else:
                            # Increment unknown customer count
                            count_record.customer_unknown += 1
                            if gender and gender.lower() == "male":
                                count_record.customer_unknown_male += 1
                            elif gender and gender.lower() == "female":
                                count_record.customer_unknown_female += 1
                        logger.debug(f"KafkaEventConsumer - process_event - Updated customer recognition stats: is_known={is_known}, gender={gender}")
                    
                    count_record.updated_at = datetime.utcnow()
                    db.commit()
                    logger.info(f"KafkaEventConsumer - process_event - Updated recognition stats: role={role}, name={recognized_name}, is_known={is_known}, gender={gender}")
                except Exception as e:
                    logger.error(f"KafkaEventConsumer - process_event - Error updating recognition stats: {e}")
                    import traceback
                    traceback.print_exc()
                    db.rollback()
                
                return  # Don't process entry/exit for recognition-only events
            
            event_type = EventType.entry if event_type_str == "entry" else EventType.exit
            
            # Store original person_id for count service (might be visitor ID)
            original_person_id = person_id
            role = PersonRole.unknown
            
            # Determine role from category sent by AI service
            # IMPORTANT: Category "employee" always takes precedence to ensure employees are never counted as customers
            if category:
                if category == "employee":
                    role = PersonRole.employee
                elif category in ["customer", "visitor", "blocked"]:
                    role = PersonRole.customer if category == "customer" else PersonRole.unknown
            elif recognized_name and recognized_name != "Unknown":
                # Fallback: if no category, check existing person or default logic
                person = service.get_person_by_name(recognized_name)
                if person:
                    role = person.role
                else:
                    # Default: if recognized name exists but no category, assume employee
                    role = PersonRole.employee
            else:
                # For unknown visitors, determine role based on person_id pattern
                # If person_id starts with "visitor_", it's an unknown visitor (customer)
                if person_id and person_id.startswith("visitor_"):
                    role = PersonRole.unknown
            
            # Create or update person record if recognized
            if recognized_name and recognized_name != "Unknown":
                person = service.get_person_by_name(recognized_name)
                if not person:
                    # Use role determined from category above
                    person = service.create_person(name=recognized_name, role=role, meta_data={"gender": gender}, face_image_path=face_image_path)
                else:
                    # Update role if category suggests different role
                    # CRITICAL: If category is "employee", always set role to employee (never count as customer)
                    if category and category == "employee":
                        person.role = PersonRole.employee
                        role = PersonRole.employee  # Ensure role variable is also updated for counting
                    elif category and category in ["customer", "visitor"] and person.role == PersonRole.employee:
                        # Update to customer if category says so
                        person.role = PersonRole.customer if category == "customer" else PersonRole.unknown
                        role = person.role  # Update role variable for counting
                    
                    # Update face_image_path if provided
                    # Always update if a new path is provided (even if person already has one)
                    # This ensures the image path is always current and valid
                    if face_image_path:
                        person.face_image_path = face_image_path
                        logger.debug(f"KafkaEventConsumer - process_event - Updated face_image_path for {recognized_name}: {face_image_path}")
                    
                    # Commit if there are any updates
                    if face_image_path or (category and person.role != role):
                        db.commit()
                
                person_id = str(person.id)
            
            # Update live counts with original person_id (before UUID conversion)
            count_service = get_count_service()
            if original_person_id:
                if event_type == EventType.entry:
                    count_service.record_entry(original_person_id, role, recognized_name)
                elif event_type == EventType.exit:
                    count_service.record_exit(original_person_id)
            
            # Update centralized daily counts in database
            daily_count_service = DailyCountService(db)
            is_known = recognized_name and recognized_name != "Unknown"
            if event_type == EventType.entry:
                daily_count_service.increment_entry(role, is_known=is_known, gender=gender)
            elif event_type == EventType.exit:
                daily_count_service.decrement_exit(role, is_known=is_known, gender=gender)
            
            if event_type == EventType.entry:
                if person_id and not person_id.startswith("visitor_"):
                    try:
                        uuid.UUID(person_id)
                        service.record_event(person_id, camera_id, event_type, timestamp, gender=gender, status="known")
                    except (ValueError, TypeError):
                        service.record_event(None, camera_id, event_type, timestamp, gender=gender, status="new")
                else:
                    # For unknown visitors, record with status='new'
                    service.record_event(None, camera_id, event_type, timestamp, gender=gender, status="new")
            elif event_type == EventType.exit:
                # For exit events, only record if we have a valid person_id
                if person_id and not person_id.startswith("visitor_"):
                    try:
                        uuid.UUID(person_id)
                        service.record_event(person_id, camera_id, event_type, timestamp, gender=gender)
                    except (ValueError, TypeError):
                        pass
            
            db.commit()
            logger.debug(f"KafkaEventConsumer - process_event - Successfully processed event: person_id={person_id}, camera_id={camera_id}, event_type={event_type}, role={role}")
            
        except Exception as e:
            logger.error(f"KafkaEventConsumer - process_event - Error processing event: {e}")
            logger.error(f"KafkaEventConsumer - process_event - Event data: {event_data}")
            import traceback
            traceback.print_exc()
            db.rollback()
        finally:
            db.close()
    
    def process_alert_event(self, event_data: dict):
        """Process blocked person alert events"""
        db = SessionLocal()
        try:
            logger.debug(f"KafkaEventConsumer - process_alert_event - Received alert event: {event_data}")
            person_id = event_data.get("person_id")
            recognized_name = event_data.get("recognized_name", "Unknown")
            camera_id = event_data.get("camera_id")
            gender = event_data.get("gender")
            face_id = event_data.get("face_id")
            timestamp_str = event_data.get("timestamp")
            alert_type = event_data.get("alert_type", "blocked_person")
            
            if timestamp_str:
                timestamp = datetime.fromisoformat(timestamp_str)
            else:
                timestamp = datetime.utcnow()
            
            # Convert person_id to UUID if it's a string
            person_uuid = None
            if person_id:
                try:
                    person_uuid = uuid.UUID(person_id) if isinstance(person_id, str) else person_id
                except:
                    pass
            
            # Check cooldown before processing alert
            if not should_trigger_alert(
                alert_type=alert_type,
                db_session=db,
                person_id=person_id,
                camera_id=camera_id
            ):
                logger.debug(f"KafkaEventConsumer - process_alert_event - Blocked person alert skipped due to cooldown: person_id={person_id}, camera_id={camera_id}")
                return
            
            # Store alert in database
            alert = IncidentAlert(
                id=uuid.uuid4(),
                person_id=person_uuid,
                recognized_name=recognized_name,
                camera_id=camera_id,
                gender=gender,
                face_id=face_id,
                alert_type=alert_type,
                created_at=timestamp
            )
            db.add(alert)
            db.commit()
            alert_id = str(alert.id)
            
            # Log alert details before triggering video recording
            current_time = datetime.utcnow()
            time_since_incident = (current_time - timestamp).total_seconds()
            logger.info(f"KafkaEventConsumer - process_alert_event - Processing Alert Event - Alert ID: {alert_id}, Type: {alert_type}, Person ID: {person_id}, Camera ID: {camera_id}")
            logger.debug(f"KafkaEventConsumer - process_alert_event - Alert Details - Name: {recognized_name}, Face ID: {face_id}, Gender: {gender}")
            logger.debug(f"KafkaEventConsumer - process_alert_event - Timestamps - Incident: {timestamp.isoformat()}, Processing: {current_time.isoformat()}, Time Since: {time_since_incident:.2f}s")
            logger.debug(f"KafkaEventConsumer - process_alert_event - Alert stored in database: ID={alert.id}, face_id={face_id}")
            
            try:
                video_service = get_video_service()
                logger.info(f"KafkaEventConsumer - process_alert_event - Triggering video recording for Alert ID: {alert_id}")
                
                # Extract video time information if available (for video file mode)
                incident_time_in_video = event_data.get("time_in_video") or event_data.get("frame_time") or event_data.get("video_position")
                if incident_time_in_video is not None:
                    try:
                        incident_time_in_video = float(incident_time_in_video)
                        logger.info(f"KafkaEventConsumer - process_alert_event - Video mode: incident_time_in_video={incident_time_in_video:.2f}s")
                    except (ValueError, TypeError):
                        incident_time_in_video = None
                        logger.warning(f"KafkaEventConsumer - process_alert_event - Could not parse incident_time_in_video: {event_data.get('time_in_video')}")
                
                # Calculate duration accounting for Kafka delay (~5s) + 7s before + 7s after incident
                # The video service will auto-adjust based on actual delay, but we provide a reasonable default
                estimated_duration = int(time_since_incident + 7 + 7)  # delay + 7s after + 7s buffer
                
                video_service.record_incident_video_async(
                    camera_id=camera_id,
                    incident_timestamp=timestamp,
                    alert_type=alert_type,
                    duration_seconds=max(estimated_duration, 14),  # Minimum 14s (7 before + 7 after), adjusted for delay
                    alert_id=alert_id,
                    incident_time_in_video=incident_time_in_video  # Pass video time position if available
                )
                logger.info(f"KafkaEventConsumer - process_alert_event - Video recording initiated for Alert ID: {alert_id} (estimated duration: {max(estimated_duration, 14)}s)")
            except Exception as e:
                logger.error(f"KafkaEventConsumer - process_alert_event - ERROR starting video recording for Alert ID {alert_id}: {e}")
                import traceback
                traceback.print_exc()
            
            db.refresh(alert)
            video_file_path = alert.video_file_path
            
            # Trigger email and twilio alerts
            alert_event = {
                "person_id": person_id,
                "recognized_name": recognized_name,
                "camera_id": camera_id,
                "gender": gender,
                "face_id": face_id,
                "timestamp": timestamp.isoformat(),
                "video_file_path": video_file_path
            }
            send_alert(alert_event, alert_type=alert_type, channels=['email', 'sms', 'whatsapp'])
            
        except Exception as e:
            logger.error(f"KafkaEventConsumer - process_alert_event - Error processing alert event: {e}")
            import traceback
            traceback.print_exc()
            db.rollback()
        finally:
            db.close()
    
    def process_obstruction_alert(self, event_data: dict):
        db = SessionLocal()
        try:
            logger.debug(f"KafkaEventConsumer - process_obstruction_alert - Received obstruction alert event: {event_data}")
            camera_id = event_data.get("camera_id")
            camera_url = event_data.get("camera_url", "N/A")
            camera_location = event_data.get("camera_location", "Unknown location")
            obstruction_score = event_data.get("obstruction_score", 0.0)
            error_message = event_data.get("error_message")
            timestamp_str = event_data.get("timestamp")
            alert_type = event_data.get("alert_type", "camera_obstruction")
            
            if timestamp_str:
                timestamp = datetime.fromisoformat(timestamp_str)
            else:
                timestamp = datetime.utcnow()
            
            # Check cooldown before processing alert
            if not should_trigger_alert(
                alert_type=alert_type,
                db_session=db,
                camera_id=camera_id
            ):
                logger.debug(f"KafkaEventConsumer - process_obstruction_alert - Camera obstruction alert skipped due to cooldown: camera_id={camera_id}")
                return
            
            # Store alert in database (camera_id is required, other fields can be None)
            alert = IncidentAlert(
                id=uuid.uuid4(),
                person_id=None,
                recognized_name=None,
                camera_id=camera_id,
                gender=None,
                face_id=None,
                alert_type=alert_type,
                created_at=timestamp
            )
            db.add(alert)
            db.commit()
            alert_id = str(alert.id)
            logger.info(f"KafkaEventConsumer - process_obstruction_alert - Obstruction alert stored in database: ID={alert.id}, camera_id={camera_id}")
            
            # Record incident video asynchronously (non-blocking)
            try:
                video_service = get_video_service()
                video_service.record_incident_video_async(
                    camera_id=camera_id,
                    incident_timestamp=timestamp,
                    alert_type=alert_type,
                    duration_seconds=10,  # 10 seconds total
                    alert_id=alert_id
                )
            except Exception as e:
                logger.error(f"KafkaEventConsumer - process_obstruction_alert - Error starting video recording: {e}")
            
            db.refresh(alert)
            video_file_path = alert.video_file_path
            
            alert_event = {
                "camera_id": camera_id,
                "camera_url": camera_url,
                "camera_location": camera_location,
                "obstruction_score": obstruction_score,
                "timestamp": timestamp.isoformat(),
                "error_message": error_message,
                "video_file_path": video_file_path
            }
            send_alert(alert_event, alert_type=alert_type, channels=['email', 'sms', 'whatsapp'])
            
        except Exception as e:
            logger.error(f"KafkaEventConsumer - process_obstruction_alert - Error processing obstruction alert event: {e}")
            import traceback
            traceback.print_exc()
            db.rollback()
        finally:
            db.close()
    
    def process_human_tracking_for_zones(self, event_data: dict):
        try:
            camera_id = event_data.get("camera_id")
            track_id = event_data.get("track_id")
            frame_id = event_data.get("frame_id")
            bbox_x1 = event_data.get("bbox_x1")
            bbox_y1 = event_data.get("bbox_y1")
            bbox_x2 = event_data.get("bbox_x2")
            bbox_y2 = event_data.get("bbox_y2")
            timestamp_str = event_data.get("timestamp")
            
            # Log if track_id is missing for debugging
            if track_id is None:
                logger.warning(f"KafkaEventConsumer - process_human_tracking_for_zones - track_id is None in event_data: {event_data}")
            
            # Allow track_id to be 0 (valid track ID), but require other fields
            if not all([camera_id, track_id is not None, frame_id is not None, bbox_x1 is not None, 
                       bbox_y1 is not None, bbox_x2 is not None, bbox_y2 is not None, timestamp_str]):
                logger.debug(f"KafkaEventConsumer - process_human_tracking_for_zones - Missing required fields. track_id={track_id}, camera_id={camera_id}, frame_id={frame_id}")
                return
            
            # Process zone monitoring (time-based violations)
            should_alert_time = self.zone_monitor.process_human_tracking(
                camera_id=str(camera_id),
                track_id=int(track_id),
                bbox_x1=float(bbox_x1),
                bbox_y1=float(bbox_y1),
                bbox_x2=float(bbox_x2),
                bbox_y2=float(bbox_y2),
                timestamp_str=str(timestamp_str)
            )
            
            # If alert should be triggered, create incident alert
            if should_alert_time:
                self.process_zone_alert(camera_id, track_id, timestamp_str)
            
            # Process zone counting (people count alerts)
            should_alert_count, zone_name, people_count = self.zone_counter.process_human_tracking(
                camera_id=str(camera_id),
                frame_id=int(frame_id),
                track_id=int(track_id),
                bbox_x1=float(bbox_x1),
                bbox_y1=float(bbox_y1),
                bbox_x2=float(bbox_x2),
                bbox_y2=float(bbox_y2),
                timestamp_str=str(timestamp_str)
            )
            
            # If alert should be triggered, create incident alert
            if should_alert_count:
                self.process_zone_counting_alert(camera_id, zone_name, people_count, timestamp_str)
            
            # Process heatmap data (with track_id)
            self.process_heatmap_data(camera_id, frame_id, track_id, bbox_x1, bbox_y1, bbox_x2, bbox_y2, timestamp_str)
                
        except Exception as e:
            logger.error(f"KafkaEventConsumer - process_human_tracking_for_zones - Error processing human tracking for zones: {e}")
            import traceback
            traceback.print_exc()
    
    def process_heatmap_data(self, camera_id: str, frame_id: int, track_id: int, bbox_x1: float, bbox_y1: float, 
                             bbox_x2: float, bbox_y2: float, timestamp_str: str):
        try:
            key = (camera_id, frame_id)
            
            if key not in self.heatmap_frame_dict:
                self.heatmap_frame_dict[key] = []
            
            # Include track_id in detection data (matching reference)
            # track_id can be 0 (valid), but should not be None
            detection_data = {
                "bbox": (bbox_x1, bbox_y1, bbox_x2, bbox_y2),
                "timestamp": timestamp_str
            }
            
            # Only add track_id if it's not None (0 is valid)
            if track_id is not None:
                detection_data["track_id"] = int(track_id)
            else:
                logger.warning(f"KafkaEventConsumer - process_heatmap_data - track_id is None for camera_id={camera_id}, frame_id={frame_id}")
            
            self.heatmap_frame_dict[key].append(detection_data)
            
            if len(self.heatmap_frame_dict) > 100:
                oldest_key = min(self.heatmap_frame_dict.keys(), key=lambda x: x[1])
                del self.heatmap_frame_dict[oldest_key]
            
            if frame_id % 30 == 0:
                self.heatmap_manager.process_frames(self.heatmap_frame_dict.copy())
                self.save_heatmap_to_db(camera_id)
                self.heatmap_frame_dict.clear()
                
        except Exception as e:
            logger.error(f"KafkaEventConsumer - process_heatmap_data - Error processing heatmap data: {e}")
            import traceback
            traceback.print_exc()
    
    def save_heatmap_to_db(self, camera_id: str):
        """
        Save heatmap data to database using grid coordinates.
        Matches reference: HEATMAP_STORAGE[camera_id] = CELL_TIME
        """
        db = SessionLocal()
        try:
            # Get CELL_TIME for this camera (matching reference: HEATMAP_STORAGE[camera_id] = CELL_TIME)
            cell_time = self.heatmap_manager.cell_time.get(camera_id, {})
            
            if not cell_time:
                logger.debug(f"save_heatmap_to_db - No heatmap data for camera {camera_id}")
                return
            
            current_timestamp = datetime.utcnow()
            
            # Save all grid cells (matching reference HEATMAP_STORAGE structure exactly)
            for (gx, gy), total_time in cell_time.items():
                # Calculate pixel coordinates for backward compatibility
                pixel_x = gx * GRID_SIZE + GRID_SIZE // 2
                pixel_y = gy * GRID_SIZE + GRID_SIZE // 2
                
                heatmap_entry = HeatmapData(
                    gx=int(gx),
                    gy=int(gy),
                    x=pixel_x,  # For backward compatibility
                    y=pixel_y,  # For backward compatibility
                    t=float(total_time),
                    timestamp=current_timestamp,
                    camera_id=camera_id
                )
                db.add(heatmap_entry)
            
            # Clear CELL_TIME for this camera after saving (matching reference)
            self.heatmap_manager.cell_time[camera_id].clear()
            
            db.commit()
            logger.debug(f"save_heatmap_to_db - Saved {len(cell_time)} grid cells for camera {camera_id}")
        except Exception as e:
            logger.error(f"KafkaEventConsumer - save_heatmap_to_db - Error saving heatmap to database: {e}")
            db.rollback()
            import traceback
            traceback.print_exc()
        finally:
            db.close()
    
    def process_zone_alert(self, camera_id: str, track_id: int, timestamp_str: str):
        """Process zone alert - store in database and send notifications"""
        db = SessionLocal()
        try:
            # Parse timestamp
            try:
                if "-" in timestamp_str and ":" in timestamp_str and len(timestamp_str.split()) == 2:
                    timestamp = datetime.strptime(timestamp_str, "%d-%m-%Y %H:%M:%S")
                else:
                    timestamp = datetime.fromisoformat(timestamp_str.replace('Z', '+00:00'))
            except:
                timestamp = datetime.utcnow()
            
            # Check cooldown before processing alert
            if not should_trigger_alert(
                alert_type="zone_violation",
                db_session=db,
                camera_id=camera_id,
                track_id=track_id
            ):
                logger.debug(f"KafkaEventConsumer - process_zone_alert - Zone violation alert skipped due to cooldown: camera_id={camera_id}, track_id={track_id}")
                return
            
            # Store alert in database
            alert = IncidentAlert(
                id=uuid.uuid4(),
                person_id=None,
                recognized_name=None,
                camera_id=camera_id,
                gender=None,
                face_id=str(track_id),
                alert_type="zone_violation",
                created_at=timestamp
            )
            db.add(alert)
            db.commit()
            alert_id = str(alert.id)
            logger.info(f"KafkaEventConsumer - process_zone_alert - Zone alert stored in database: ID={alert.id}, camera_id={camera_id}, track_id={track_id}")
            
            # Record incident video asynchronously
            try:
                video_service = get_video_service()
                video_service.record_incident_video_async(
                    camera_id=camera_id,
                    incident_timestamp=timestamp,
                    alert_type="zone_violation",
                    duration_seconds=10,
                    alert_id=alert_id
                )
            except Exception as e:
                logger.error(f"KafkaEventConsumer - process_zone_alert - Error starting video recording: {e}")
            
            db.refresh(alert)
            video_file_path = alert.video_file_path
            
            # Trigger email and twilio alerts
            alert_event = {
                "camera_id": camera_id,
                "face_id": str(track_id),
                "track_id": track_id,
                "timestamp": timestamp.isoformat(),
                "video_file_path": video_file_path
            }
            send_alert(alert_event, alert_type="zone_violation", channels=['email', 'sms', 'whatsapp'])
            
        except Exception as e:
            logger.error(f"KafkaEventConsumer - process_zone_alert - Error processing zone alert: {e}")
            import traceback
            traceback.print_exc()
            db.rollback()
        finally:
            db.close()
    
    def process_zone_counting_alert(self, camera_id: str, zone_name: str, people_count: int, timestamp_str: str):
        """Process zone counting alert - store in database and send notifications"""
        db = SessionLocal()
        try:
            # Parse timestamp
            try:
                if "-" in timestamp_str and ":" in timestamp_str and len(timestamp_str.split()) == 2:
                    timestamp = datetime.strptime(timestamp_str, "%d-%m-%Y %H:%M:%S")
                else:
                    timestamp = datetime.fromisoformat(timestamp_str.replace('Z', '+00:00'))
            except:
                timestamp = datetime.now()
            
            # Check cooldown before processing alert
            if not should_trigger_alert(
                alert_type="zone_people_count",
                db_session=db,
                camera_id=camera_id
            ):
                logger.debug(f"KafkaEventConsumer - process_zone_counting_alert - Zone people count alert skipped due to cooldown: camera_id={camera_id}")
                return
            
            # Store alert in database
            alert = IncidentAlert(
                id=uuid.uuid4(),
                person_id=None,
                recognized_name=None,
                camera_id=camera_id,
                gender=None,
                face_id=None,
                alert_type="zone_people_count",
                created_at=timestamp
            )
            db.add(alert)
            db.commit()
            alert_id = str(alert.id)
            logger.info(f"KafkaEventConsumer - process_zone_counting_alert - Zone counting alert stored in database: ID={alert.id}, camera_id={camera_id}, zone={zone_name}, count={people_count}")
            
            # Record incident video asynchronously
            try:
                video_service = get_video_service()
                video_service.record_incident_video_async(
                    camera_id=camera_id,
                    incident_timestamp=timestamp,
                    alert_type="zone_people_count",
                    duration_seconds=10,
                    alert_id=alert_id
                )
            except Exception as e:
                logger.error(f"KafkaEventConsumer - process_zone_counting_alert - Error starting video recording: {e}")
            
            db.refresh(alert)
            video_file_path = alert.video_file_path
            
            # Trigger email and twilio alerts
            alert_event = {
                "camera_id": camera_id,
                "zone_name": zone_name,
                "people_count": people_count,
                "timestamp": timestamp.isoformat(),
                "video_file_path": video_file_path
            }
            send_alert(alert_event, alert_type="zone_people_count", channels=['email', 'sms', 'whatsapp'])
            
        except Exception as e:
            logger.error(f"KafkaEventConsumer - process_zone_counting_alert - Error processing zone counting alert: {e}")
            import traceback
            traceback.print_exc()
            db.rollback()
        finally:
            db.close()
    
    def process_line_crossing_event(self, event_data: dict):
        """Process line crossing events from camera_7 - creates entry in daily_object_counts (1 line crossing = 1 entry)"""
        db = SessionLocal()
        try:
            track_id = event_data.get("track_id")
            camera_id = event_data.get("camera_id")
            direction = event_data.get("direction")  # "entry" or "exit"
            timestamp_str = event_data.get("timestamp")
            
            if timestamp_str:
                timestamp = datetime.fromisoformat(timestamp_str)
            else:
                timestamp = datetime.utcnow()
            
            logger.info(f"KafkaEventConsumer - process_line_crossing_event - Line crossing: track_id={track_id}, camera_id={camera_id}, direction={direction}")
            
            # Update daily counts (for live/total tracking)
            daily_count_service = DailyCountService(db)
            
            if direction == "entry":
                # Entry: increment live and total customer counts
                daily_count_service.increment_entry(PersonRole.unknown, is_known=False, gender=None)
                
                # Create entry in daily_object_counts (1 line crossing = 1 entry)
                # This entry will be updated later by recognition events with name/gender
                today = timestamp.date()
                start_of_day = datetime.combine(today, datetime.min.time())
                end_of_day = datetime.combine(today, datetime.max.time())
                
                # Check if entry already exists for this track_id today (avoid duplicates)
                existing_entry = db.query(DailyObjectCounts).filter(
                    and_(
                        DailyObjectCounts.track_id == track_id,
                        DailyObjectCounts.camera_id == camera_id,
                        DailyObjectCounts.event_type == EventType.entry,
                        DailyObjectCounts.date >= start_of_day,
                        DailyObjectCounts.date <= end_of_day
                    )
                ).first()
                
                if not existing_entry:
                    # Create entry with track_id - recognition will update this later
                    entry = DailyObjectCounts(
                        id=uuid.uuid4(),
                        date=timestamp,
                        person_id=None,  # Will be updated by recognition if known
                        in_time=timestamp,
                        camera_id=camera_id,
                        event_type=EventType.entry,
                        gender=None,  # Will be updated by recognition
                        status="new",  # Will be updated to "known" if recognized
                        track_id=track_id,  # Link to line crossing
                        category="customer"  # Line crossing defaults to customer (will be updated if employee)
                    )
                    db.add(entry)
                    db.commit()
                    logger.info(f"KafkaEventConsumer - process_line_crossing_event - Created entry for track_id={track_id} on cam {camera_id}")
                else:
                    logger.debug(f"KafkaEventConsumer - process_line_crossing_event - Entry already exists for track_id={track_id} today")
                
                logger.info(f"KafkaEventConsumer - process_line_crossing_event - Entry recorded: live customer count incremented")
            elif direction == "exit":
                # Exit: decrement live customer count
                daily_count_service.decrement_exit(PersonRole.unknown, is_known=False, gender=None)
                
                # Update out_time for the entry with this track_id
                today = timestamp.date()
                start_of_day = datetime.combine(today, datetime.min.time())
                end_of_day = datetime.combine(today, datetime.max.time())
                
                entry = db.query(DailyObjectCounts).filter(
                    and_(
                        DailyObjectCounts.track_id == track_id,
                        DailyObjectCounts.camera_id == camera_id,
                        DailyObjectCounts.event_type == EventType.entry,
                        DailyObjectCounts.date >= start_of_day,
                        DailyObjectCounts.date <= end_of_day
                    )
                ).first()
                
                if entry:
                    entry.out_time = timestamp
                    db.commit()
                    logger.debug(f"KafkaEventConsumer - process_line_crossing_event - Updated out_time for track_id={track_id}")
                
                logger.info(f"KafkaEventConsumer - process_line_crossing_event - Exit recorded: live customer count decremented")
            
        except Exception as e:
            logger.error(f"KafkaEventConsumer - process_line_crossing_event - Error processing line crossing event: {e}")
            logger.error(f"KafkaEventConsumer - process_line_crossing_event - Event data: {event_data}")
            import traceback
            traceback.print_exc()
            db.rollback()
        finally:
            db.close()
    
    def start(self):
        logger.info(f"KafkaEventConsumer - start - Kafka consumer started. Listening to topics: {self.topic} and alert_events")
        logger.info(f"KafkaEventConsumer - start - Broker: {self.broker}")
        logger.info(f"KafkaEventConsumer - start - Group ID: api_service_group")
        for message in self.consumer:
            try:
                event_data = message.value
                event_type = event_data.get("type") or event_data.get("event_type")
                
                logger.debug(f"KafkaEventConsumer - start - Received message from topic '{message.topic}': type={event_type}, person_id={event_data.get('person_id')}, camera_id={event_data.get('camera_id')}")
                
                if event_type == "camera_obstruction_alert" or event_data.get("alert_type") == "camera_obstruction":
                    logger.debug("KafkaEventConsumer - start - Processing camera obstruction alert event...")
                    self.process_obstruction_alert(event_data)
                elif event_type == "blocked_person_alert" or event_data.get("event_type") == "blocked":
                    logger.debug("KafkaEventConsumer - start - Processing blocked person alert event...")
                    self.process_alert_event(event_data)
                else:
                    if event_data.get("type") == "human_tracking":
                        # Log event data for debugging track_id
                        if event_data.get("track_id") is None:
                            logger.warning(f"KafkaEventConsumer - start - human_tracking event has track_id=None. Event keys: {list(event_data.keys())}, Event: {event_data}")
                        # Process human tracking for zone monitoring
                        self.process_human_tracking_for_zones(event_data)
                    elif event_data.get("type") == "line_crossing":
                        # Process line crossing events (for camera_7 entry/exit based on line crossing)
                        logger.debug(f"KafkaEventConsumer - start - Processing line crossing event: track_id={event_data.get('track_id')}, direction={event_data.get('direction')}")
                        self.process_line_crossing_event(event_data)
                    else:
                        logger.debug(f"KafkaEventConsumer - start - Processing person event: person_id={event_data.get('person_id')}, event_type={event_data.get('event_type')}")
                        self.process_event(event_data)
            except Exception as e:
                logger.error(f"KafkaEventConsumer - start - Error processing message: {e}")
                import traceback
                traceback.print_exc()

    