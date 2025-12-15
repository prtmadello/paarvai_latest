import cv2


class VideoStream:
    def __init__(self, source, resize=(300, 300)):
        self.source = source
        self.cap = cv2.VideoCapture(source)
        self.resize = resize

        self.fps = self.cap.get(cv2.CAP_PROP_FPS)

        if not self.cap.isOpened():
            raise ValueError(f"[ERROR] Unable to open video source: {source}")

    def read(self):
        ret, frame = self.cap.read()
        return frame if ret else None

    def start(self):
        while True:
            frame = self.read()
            if frame is None:
                break

            if self.resize:
                frame = cv2.resize(frame, self.resize)

            cv2.imshow("Video Feed", frame)

        self.release()

    def release(self):
        self.cap.release()
        cv2.destroyAllWindows()
