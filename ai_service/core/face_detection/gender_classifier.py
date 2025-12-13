import cv2
import numpy as np
import onnxruntime
from typing import Tuple
from ai_service.utils.logger import get_logger

from ai_service.utils.image_alignment import image_alignment

logger = get_logger(__name__)

class GenderClassifier:
    def __init__(self, model_path="models/genderage.onnx"):
        try:
            self.model_path = model_path
            self.input_std = 1.0
            self.input_mean = 0.0
            logger.info(f"GenderClassifier - __init__ - Initializing with model_path={model_path}")
            self._initialize_model(model_path=model_path)
            logger.info(f"GenderClassifier - __init__ - Successfully initialized GenderClassifier")
        except Exception as e:
            logger.error(f"GenderClassifier - __init__ - Failed to initialize: {e}")
            raise
    
    def _initialize_model(self, model_path: str):
        try:
            self.session = onnxruntime.InferenceSession(
                model_path,
                providers=["CUDAExecutionProvider", "CPUExecutionProvider"]
            )
            metadata = self.session.get_inputs()[0]
            input_shape = metadata.shape
            self.input_size = tuple(input_shape[2:4][::-1])
            self.input_names = [x.name for x in self.session.get_inputs()]
            self.output_names = [x.name for x in self.session.get_outputs()]
            logger.info(f"GenderClassifier - _initialize_model - Model loaded successfully, input_size={self.input_size}, providers={self.session.get_providers()}")
        except FileNotFoundError:
            logger.error(f"GenderClassifier - _initialize_model - Model file not found: {model_path}")
            raise
        except Exception as e:
            logger.error(f"GenderClassifier - _initialize_model - Failed to load model: {e}")
            raise
    
    def preprocess(self, image: np.ndarray, bbox: np.ndarray):
        width, height = bbox[2] - bbox[0], bbox[3] - bbox[1]
        center = (bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2
        scale = self.input_size[0] / (max(width, height) * 1.5)
        transformed_image, M = image_alignment(image, center, self.input_size[0], scale)
        input_size = tuple(transformed_image.shape[0:2][::-1])
        
        blob = cv2.dnn.blobFromImage(
            transformed_image,
            1.0 / self.input_std,
            input_size,
            (self.input_mean, self.input_mean, self.input_mean),
            swapRB=True
        )
        return blob
    
    def postprocess(self, predictions: np.ndarray) -> Tuple[int, int]:
        gender = np.argmax(predictions[:2])
        age = int(np.round(predictions[2] * 100))
        return gender, age
    
    def predict(self, image: np.ndarray, bbox: np.ndarray) -> Tuple[int, int]:
        try:
            blob = self.preprocess(image, bbox)
            predictions = self.session.run(self.output_names, {self.input_names[0]: blob})[0][0]
            gender, age = self.postprocess(predictions)
            logger.debug(f"GenderClassifier - predict - Prediction: gender={gender} ({'Male' if gender == 1 else 'Female'}), age={age}")
            return gender, age
        except Exception as e:
            logger.error(f"GenderClassifier - predict - Error during prediction: {e}")
            raise
    
    def predict_gender(self, image: np.ndarray, bbox: np.ndarray) -> str:
        gender, _ = self.predict(image, bbox)
        return "Male" if gender == 1 else "Female"

    
