import threading
import uvicorn
from api_service.app.consumers.kafka_consumer import KafkaEventConsumer
from api_service.app.main import app


def run_kafka_consumer():
    consumer = KafkaEventConsumer()
    consumer.start()


if __name__ == "__main__":
    consumer_thread = threading.Thread(target=run_kafka_consumer, daemon=True)
    consumer_thread.start()

    uvicorn.run(app, host="0.0.0.0", port=8000)
