from kafka import KafkaProducer, KafkaAdminClient
from kafka.admin import NewTopic
from kafka.errors import TopicAlreadyExistsError
import json
from datetime import datetime
import os
from ai_service.utils.logger import get_logger

logger = get_logger(__name__)

class EventProducer:
    def __init__(self):
        kafka_config = self._load_kafka_config()
        self.broker = kafka_config.get("broker", "localhost:9092")
        self.topic = kafka_config.get("topic", "human_events")
        
        logger.info("Initializing Kafka producer...")
        logger.info(f"Broker: {self.broker}")
        logger.info(f"Topic: {self.topic}")
        
        try:
            # Try to create topics if they don't exist (for direct Kafka installations)
            self._ensure_topics_exist()
            
            # Try IPv4 first if localhost (some direct Kafka installations only listen on IPv4)
            broker_list = self.broker
            if "localhost" in self.broker or "127.0.0.1" in self.broker:
                # Try 127.0.0.1 explicitly to force IPv4
                broker_list = self.broker.replace("localhost", "127.0.0.1")
                logger.debug(f"Using IPv4 address: {broker_list}")
            
            self.producer = KafkaProducer(
                bootstrap_servers=broker_list,
                value_serializer=lambda v: json.dumps(v).encode('utf-8'),
                api_version=(0, 10, 1)  # Explicit API version for compatibility
            )
            logger.info("Kafka producer initialized successfully")
        except Exception as e:
            logger.error(f"Failed to initialize Kafka producer: {e}")
            logger.error(f"Make sure Kafka is running at {self.broker}")
            logger.error(f"If using direct Kafka (not Docker), make sure topics 'human_events' and 'alert_events' exist")
            import traceback
            traceback.print_exc()
            raise
    
    def _ensure_topics_exist(self):
        """Ensure required topics exist (for direct Kafka installations that don't auto-create)"""
        try:
            # Use IPv4 for admin client too
            broker_list = self.broker.replace("localhost", "127.0.0.1") if "localhost" in self.broker else self.broker
            admin_client = KafkaAdminClient(
                bootstrap_servers=broker_list,
                api_version=(0, 10, 1)
            )
            
            alert_topic = self.topic.replace("human_events", "alert_events") if "human_events" in self.topic else f"{self.topic}_alerts"
            topics_to_create = []
            
            # Check and create main topic
            try:
                existing_topics = admin_client.list_topics()
                if self.topic not in existing_topics:
                    topics_to_create.append(NewTopic(name=self.topic, num_partitions=1, replication_factor=1))
                    logger.info(f"Topic '{self.topic}' does not exist, will create it...")
            except:
                # If we can't list topics, try to create anyway
                topics_to_create.append(NewTopic(name=self.topic, num_partitions=1, replication_factor=1))
            
            # Check and create alert topic
            try:
                existing_topics = admin_client.list_topics()
                if alert_topic not in existing_topics:
                    topics_to_create.append(NewTopic(name=alert_topic, num_partitions=1, replication_factor=1))
                    logger.info(f"Topic '{alert_topic}' does not exist, will create it...")
            except:
                topics_to_create.append(NewTopic(name=alert_topic, num_partitions=1, replication_factor=1))
            
            if topics_to_create:
                try:
                    admin_client.create_topics(new_topics=topics_to_create, validate_only=False)
                    logger.info(f"Created topics: {[t.name for t in topics_to_create]}")
                except TopicAlreadyExistsError:
                    logger.debug("Topics already exist (created by another process)")
                except Exception as e:
                    logger.warning(f"Could not create topics (they may already exist): {e}")
            
            admin_client.close()
        except Exception as e:
            logger.warning(f"Could not verify/create topics: {e}")
            logger.warning(f"Topics may need to be created manually if using direct Kafka")
            logger.warning(f"Required topics: '{self.topic}' and 'alert_events'")
    
    def _load_kafka_config(self):
        import yaml
        from ai_service.utils.path_utils import get_ai_service_dir
        
        ai_service_dir = get_ai_service_dir()
        config_path = os.path.join(ai_service_dir, "config", "kafka.yml")
        if os.path.exists(config_path):
            with open(config_path, 'r') as f:
                return yaml.safe_load(f)
        return {}
    
    def publish_event(self, person_id: str, recognized_name: str, camera_id: str, 
                     gender: str, event_type: str, timestamp: datetime = None, face_image_path: str = None, category: str = None, track_id: int = None):
        if timestamp is None:
            timestamp = datetime.utcnow()
        
        event = {
            "person_id": person_id,
            "recognized_name": recognized_name,
            "camera_id": camera_id,
            "gender": gender,
            "timestamp": timestamp.isoformat(),
            "event_type": event_type
        }
        
        if face_image_path:
            event["face_image_path"] = face_image_path
        
        if category:
            event["category"] = category
        
        if track_id is not None:
            event["track_id"] = track_id
        
        try:
            future = self.producer.send(self.topic, value=event)
            self.producer.flush()
            # Get the result to check for errors
            record_metadata = future.get(timeout=10)
            logger.debug(f"Published event to Kafka: topic={record_metadata.topic}, partition={record_metadata.partition}, offset={record_metadata.offset}, person_id={person_id}, camera_id={camera_id}, event_type={event_type}")
        except Exception as e:
            logger.error(f"Error publishing event to Kafka: {e}")
            logger.error(f"Event data: {event}")
            import traceback
            traceback.print_exc()
    
    def publish_human_tracking(self, frame_id: int, camera_id: str, track_id: int,
                              confidence: float, bbox_x1: int, bbox_y1: int,
                              bbox_x2: int, bbox_y2: int, timestamp: datetime = None):
        if timestamp is None:
            timestamp = datetime.now()

        # format : harry bro requested - case
        timestamp_str = timestamp.strftime("%d-%m-%Y %H:%M:%S")
        
        event = {
            "type": "human_tracking",
            "frame_id": frame_id,
            "camera_id": str(camera_id),
            "track_id": track_id,
            "confidence": round(confidence, 2),
            "bbox_x1": int(bbox_x1),
            "bbox_y1": int(bbox_y1),
            "bbox_x2": int(bbox_x2),
            "bbox_y2": int(bbox_y2),
            "timestamp": timestamp_str
        }
        
        try:
            future = self.producer.send(self.topic, value=event)
            self.producer.flush()
            record_metadata = future.get(timeout=10)
            # Only log human tracking every 30 frames to reduce noise
            if frame_id % 30 == 0:
                logger.debug(f"Published human tracking to Kafka: topic={record_metadata.topic}, frame_id={frame_id}, track_id={track_id}")
        except Exception as e:
            logger.error(f"Error publishing human tracking to Kafka: {e}")
            import traceback
            traceback.print_exc()
    
    def publish_alert_event(self, person_id: str, recognized_name: str, camera_id: str,
                            gender: str, face_id, timestamp: datetime = None, frame_time: float = None):
        """Publish alert event for blocked person detection
        
        Args:
            person_id: Person identifier
            recognized_name: Name of the person
            camera_id: Camera/source identifier
            gender: Gender of the person
            face_id: Face identifier
            timestamp: Datetime when incident occurred
            frame_time: Optional time position in video (in seconds) - for video file mode
        """
        if timestamp is None:
            timestamp = datetime.utcnow()
        
        event = {
            "type": "blocked_person_alert",
            "person_id": person_id,
            "recognized_name": recognized_name,
            "camera_id": camera_id,
            "gender": gender,
            "face_id": face_id,
            "timestamp": timestamp.isoformat(),
            "event_type": "blocked"
        }
        
        # Add frame_time if provided (for video file mode)
        if frame_time is not None:
            event["frame_time"] = frame_time
            event["time_in_video"] = frame_time  # Also add as time_in_video for compatibility
        
        try:
            # send alert to kafka
            alert_topic = self.topic.replace("human_events", "alert_events") if "human_events" in self.topic else f"{self.topic}_alerts"
            logger.info(f"Publishing alert to topic: {alert_topic}")
            logger.debug(f"Event data: {event}")
            self.producer.send(alert_topic, value=event)
            self.producer.flush()
            logger.info(f"Alert published successfully to {alert_topic}")
        except Exception as e:
            logger.error(f"Error publishing alert: {e}")
            import traceback
            traceback.print_exc()
    
    def publish_obstruction_alert(self, camera_id: str, camera_url: str, camera_location: str,
                                  obstruction_score: float, timestamp: datetime = None,
                                  error_message: str = None):
        """Publish alert event for camera obstruction detection"""
        if timestamp is None:
            timestamp = datetime.utcnow()
        
        event = {
            "type": "camera_obstruction_alert",
            "camera_id": camera_id,
            "camera_url": camera_url,
            "camera_location": camera_location,
            "obstruction_score": obstruction_score,
            "timestamp": timestamp.isoformat(),
            "alert_type": "camera_obstruction",
            "error_message": error_message
        }
        
        try:
            # send alert to kafka
            alert_topic = self.topic.replace("human_events", "alert_events") if "human_events" in self.topic else f"{self.topic}_alerts"
            logger.info(f"Publishing obstruction alert to topic: {alert_topic}")
            logger.debug(f"Event data: {event}")
            self.producer.send(alert_topic, value=event)
            self.producer.flush()
            logger.info(f"Obstruction alert published successfully to {alert_topic}")
        except Exception as e:
            logger.error(f"Error publishing obstruction alert: {e}")
            import traceback
            traceback.print_exc()
    
    def publish_line_crossing_event(self, track_id: int, camera_id: str, 
                                   direction: str, timestamp: datetime = None):
        """Publish line crossing event (entry/exit based on line crossing)
        
        Args:
            track_id: Tracking ID of the person
            camera_id: Camera/source identifier
            direction: "entry" or "exit" based on line crossing
            timestamp: Datetime when crossing occurred
        """
        if timestamp is None:
            timestamp = datetime.utcnow()
        
        event = {
            "type": "line_crossing",
            "track_id": track_id,
            "camera_id": camera_id,
            "direction": direction,  # "entry" or "exit"
            "timestamp": timestamp.isoformat(),
            "event_type": direction  # For compatibility with existing event processing
        }
        
        try:
            future = self.producer.send(self.topic, value=event)
            self.producer.flush()
            record_metadata = future.get(timeout=10)
            logger.info(f"Published line crossing event: track_id={track_id}, direction={direction}, camera_id={camera_id}")
        except Exception as e:
            logger.error(f"Error publishing line crossing event to Kafka: {e}")
            logger.error(f"Event data: {event}")
            import traceback
            traceback.print_exc()
    
    def close(self):
        self.producer.close()

