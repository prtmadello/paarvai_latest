import cv2
import numpy as np
from skimage.transform import SimilarityTransform


def image_alignment(image, center, output_size, scale):
    T = SimilarityTransform(
        scale=scale,
        translation=(output_size / 2 - center[0] * scale, output_size / 2 - center[1] * scale)
    )
    M = T.params[0:2]
    cropped = cv2.warpAffine(image, M, (output_size, output_size), borderValue=0.0)
    
    return cropped, M

