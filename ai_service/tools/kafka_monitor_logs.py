from kafka import KafkaConsumer
import json
from datetime import datetime
import os
import yaml


def load_kafka_config():
    config_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "ai_service", "config", "kafka.yml")
    if os.path.exists(config_path):
        with open(config_path, 'r') as f:
            return yaml.safe_load(f)
    return {"broker": "localhost:9092", "topic": "human_events"}


def monitor_kafka():
    config = load_kafka_config()
    broker = config.get("broker", "localhost:9092")
    topic = config.get("topic", "human_events")

    alert_topic = topic.replace("human_events", "alert_events") if "human_events" in topic else f"{topic}_alerts"

    try:
        consumer = KafkaConsumer(
            topic,
            alert_topic,
            bootstrap_servers=broker,
            value_deserializer=lambda m: json.loads(m.decode('utf-8')),
            auto_offset_reset='latest',  # Start from latest messages
            enable_auto_commit=True,
            group_id='monitor_group'
        )

        for message in consumer:
            try:
                topic_name = message.topic
                event_data = message.value
                timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

                # Format output based on event type
                event_type = event_data.get("type") or event_data.get("event_type", "unknown")

                print(f"\n{'─' * 80}")
                print(f"[{timestamp}] Topic: {topic_name} | Type: {event_type}")
                print(f"{'─' * 80}")

                # Pretty print the event data
                if event_type == "human_tracking":
                    print(f" Human Tracking Event:")
                    print(f"     Frame ID: {event_data.get('frame_id')}")
                    print(f"     Track ID: {event_data.get('track_id')}")
                    print(f"     Camera: {event_data.get('camera_id')}")
                    print(f"     Confidence: {event_data.get('confidence')}")
                    print(
                        f"     BBox: ({event_data.get('bbox_x1')}, {event_data.get('bbox_y1')}) -> ({event_data.get('bbox_x2')}, {event_data.get('bbox_y2')})")
                    print(f"     Timestamp: {event_data.get('timestamp')}")

                elif event_type == "blocked_person_alert" or event_data.get("event_type") == "blocked":
                    print(f" ALERT: Blocked Person Detected!")
                    print(f"     Person ID: {event_data.get('person_id')}")
                    print(f"     Name: {event_data.get('recognized_name', 'Unknown')}")
                    print(f"     Face ID: {event_data.get('face_id')}")
                    print(f"     Camera: {event_data.get('camera_id')}")
                    print(f"     Gender: {event_data.get('gender')}")
                    print(f"     Timestamp: {event_data.get('timestamp')}")

                elif event_type in ["entry", "exit"]:
                    print(f"  Face Event: {event_type.upper()}")
                    print(f"     Person ID: {event_data.get('person_id')}")
                    print(f"     Name: {event_data.get('recognized_name', 'Unknown')}")
                    print(f"     Camera: {event_data.get('camera_id')}")
                    print(f"     Gender: {event_data.get('gender')}")
                    print(f"     Timestamp: {event_data.get('timestamp')}")

                else:
                    # Generic JSON output
                    print(json.dumps(event_data, indent=2))

            except Exception as e:
                print(f"Error processing message: {e}")
                print(f"   Raw message: {message.value}")

    except KeyboardInterrupt:
        print("\n\nMonitoring stopped by user")
    except Exception as e:
        print(f"\nError connecting to Kafka: {e}")
        print(f"   Make sure Kafka is running on {broker}")


if __name__ == "__main__":
    monitor_kafka()
