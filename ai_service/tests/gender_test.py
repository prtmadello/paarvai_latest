from ai_service.core.video_stream import VideoStream
from ai_service.core.face_recognition import FaceRecognizer
from ai_service.core.gender_classifier import GenderClassifier

import cv2
import os

fr = FaceRecognizer()
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# gender alone
gender_model_path = os.path.join(BASE_DIR, "../models/genderage.onnx")
gender_model_path = os.path.abspath(gender_model_path)
gender_model = GenderClassifier(gender_model_path)

# video stream enabled
video_path = os.path.join(BASE_DIR, "../input/school_sample.mp4")
video_path = os.path.abspath(video_path)
stream = VideoStream(video_path)

while True:
    frame = stream.read()
    if frame is None:
        break

    results = fr.detect_and_identify(frame)

    for r in results:
        x1, y1, x2, y2 = r["bbox"]
        name = r["name"]
        
        gender, age = gender_model.predict(frame, (x1, y1, x2, y2))
        gender_text = "Male" if gender == 1 else "Female"
        color = (255, 0, 0) if gender == 1 else (0, 0, 255)
        cv2.rectangle(frame, (x1, y1), (x2, y2), color, 2)
        cv2.putText(frame, f"{gender_text}, {age}", (x1, y1 - 10),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.7, color, 2)
        cv2.putText(frame, name, (x1, y2 + 20), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2)

    cv2.imshow("Gender Detection", frame)
    if cv2.waitKey(1) & 0xFF == ord('q'):
        break

stream.release()
