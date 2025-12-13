import os
import numpy as np
import faiss
import cv2
from insightface.app import FaceAnalysis

KNOWN_DIR  = "models/known_faces"
INDEX_PATH = "models/embeddings/index.faiss"
META_PATH  = "models/embeddings/people.npy"

app = FaceAnalysis(name="buffalo_l")
app.prepare(ctx_id=0, det_size=(640, 640))

embeddings = []
metadata = {}

for filename in os.listdir(KNOWN_DIR):
    name, ext = os.path.splitext(filename)
    if ext.lower() not in [".jpg", ".png", ".jpeg"]:
        continue

    img_path = os.path.join(KNOWN_DIR, filename)
    img = cv2.imread(img_path)

    faces = app.get(img)
    if len(faces) == 0:
        print(f"No face found in: {filename}")
        continue

    emb = faces[0].normed_embedding
    embeddings.append(emb)
    metadata[len(embeddings)-1] = {"name": name}

embeddings = np.array(embeddings).astype('float32')

index = faiss.IndexFlatL2(embeddings.shape[1])
index.add(embeddings)

os.makedirs("ai_service/models/embeddings", exist_ok=True)
faiss.write_index(index, INDEX_PATH)
np.save(META_PATH, metadata)

print("Faiss index built successfully!")
