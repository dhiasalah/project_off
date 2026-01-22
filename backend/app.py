"""
Flask Backend for Face Recognition Pipeline
Uses YOLO for person detection and DeepFace for face recognition
"""

import os
import io
import base64
import numpy as np
from flask import Flask, request, jsonify
from flask_cors import CORS
import cv2
from ultralytics import YOLO
from deepface import DeepFace
from PIL import Image

app = Flask(__name__)
CORS(app)  # Enable CORS for Next.js frontend

# Load YOLO model globally
yolo_model = YOLO("yolo11n.pt")

# Available DeepFace backends
AVAILABLE_BACKENDS = [
    "VGG-Face",
    "Facenet",
    "Facenet512",
    "OpenFace",
    "DeepFace",
    "DeepID",
    "ArcFace",
    "Dlib",
    "SFace",
    "GhostFaceNet"
]

# Available detector backends
DETECTOR_BACKENDS = [
    "opencv",
    "ssd",
    "dlib",
    "mtcnn",
    "retinaface",
    "mediapipe",
    "yolov8",
    "yunet",
    "fastmtcnn"
]


def decode_base64_image(base64_string: str) -> np.ndarray:
    """Decode base64 image to numpy array"""
    # Remove data URL prefix if present
    if "," in base64_string:
        base64_string = base64_string.split(",")[1]
    
    image_bytes = base64.b64decode(base64_string)
    image = Image.open(io.BytesIO(image_bytes))
    return cv2.cvtColor(np.array(image), cv2.COLOR_RGB2BGR)


def encode_image_to_base64(image: np.ndarray) -> str:
    """Encode numpy array image to base64 string"""
    _, buffer = cv2.imencode('.jpg', image)
    return base64.b64encode(buffer).decode('utf-8')


@app.route('/api/health', methods=['GET'])
def health_check():
    """Health check endpoint"""
    return jsonify({"status": "healthy", "message": "Backend is running"})


@app.route('/api/backends', methods=['GET'])
def get_backends():
    """Return available DeepFace recognition backends"""
    return jsonify({
        "recognition_backends": AVAILABLE_BACKENDS,
        "detector_backends": DETECTOR_BACKENDS
    })


@app.route('/api/recognize', methods=['POST'])
def recognize_faces():
    """
    Main endpoint for face recognition pipeline
    1. Receives image and selected backend
    2. Uses YOLO to detect persons
    3. Extracts faces using DeepFace
    4. Performs face recognition with selected backend
    """
    try:
        data = request.get_json()
        
        if not data or 'image' not in data:
            return jsonify({"error": "No image provided"}), 400
        
        # Get parameters
        base64_image = data['image']
        recognition_backend = data.get('recognition_backend', 'VGG-Face')
        detector_backend = data.get('detector_backend', 'opencv')
        db_path = data.get('db_path', './data/test')
        
        # Validate backend
        if recognition_backend not in AVAILABLE_BACKENDS:
            return jsonify({
                "error": f"Invalid recognition backend. Available: {AVAILABLE_BACKENDS}"
            }), 400
        
        # Decode image
        image = decode_base64_image(base64_image)
        image_rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
        
        # Step 1: YOLO Person Detection
        yolo_results = yolo_model(image_rgb, classes=[0])  # class 0 = person
        boxes = yolo_results[0].boxes.xyxy.detach().cpu().numpy()
        confidences = yolo_results[0].boxes.conf.detach().cpu().numpy()
        
        persons_detected = []
        for i, (box, conf) in enumerate(zip(boxes, confidences)):
            x1, y1, x2, y2 = map(int, box)
            cropped_person = image_rgb[y1:y2, x1:x2]
            persons_detected.append({
                "person_id": i,
                "bbox": {"x1": x1, "y1": y1, "x2": x2, "y2": y2},
                "confidence": float(conf),
                "image": encode_image_to_base64(cv2.cvtColor(cropped_person, cv2.COLOR_RGB2BGR))
            })
        
        # Step 2: Face Extraction and Recognition for each person
        results = []
        
        for person in persons_detected:
            # Decode person image
            person_img_bytes = base64.b64decode(person["image"])
            person_img = Image.open(io.BytesIO(person_img_bytes))
            person_img_array = cv2.cvtColor(np.array(person_img), cv2.COLOR_RGB2BGR)
            
            try:
                # Extract faces from the person crop
                extracted_faces = DeepFace.extract_faces(
                    person_img_array,
                    detector_backend=detector_backend,
                    enforce_detection=False
                )
                
                face_results = []
                
                for face_info in extracted_faces:
                    if face_info.get('confidence', 0) > 0.5:
                        facial_area = face_info['facial_area']
                        x, y, w, h = facial_area['x'], facial_area['y'], facial_area['w'], facial_area['h']
                        
                        # Get the face crop
                        face_crop = person_img_array[y:y+h, x:x+w]
                        
                        if face_crop.size == 0:
                            continue
                        
                        # Face recognition using selected backend
                        recognition_result = {
                            "facial_area": facial_area,
                            "face_confidence": float(face_info.get('confidence', 0)),
                            "face_image": encode_image_to_base64(face_crop),
                            "recognition": None
                        }
                        
                        # Try to match face against database if it exists
                        if os.path.exists(db_path):
                            try:
                                match_results = DeepFace.find(
                                    face_crop,
                                    db_path=db_path,
                                    model_name=recognition_backend,
                                    detector_backend=detector_backend,
                                    enforce_detection=False,
                                    silent=True
                                )
                                
                                if len(match_results) > 0 and len(match_results[0]) > 0:
                                    best_match = match_results[0].iloc[0]
                                    identity = best_match.get("identity", "Unknown")
                                    name = identity.split('/')[-2].replace("pins_", "") if "/" in identity else "Unknown"
                                    
                                    recognition_result["recognition"] = {
                                        "name": name,
                                        "identity": identity,
                                        "distance": float(best_match.get("distance", 0)),
                                        "model_used": recognition_backend
                                    }
                            except Exception as e:
                                recognition_result["recognition_error"] = str(e)
                        else:
                            recognition_result["recognition"] = {
                                "name": "No database",
                                "message": f"Database path '{db_path}' not found"
                            }
                        
                        face_results.append(recognition_result)
                
                results.append({
                    "person_id": person["person_id"],
                    "person_bbox": person["bbox"],
                    "person_confidence": person["confidence"],
                    "person_image": person["image"],
                    "faces": face_results
                })
                
            except Exception as e:
                results.append({
                    "person_id": person["person_id"],
                    "person_bbox": person["bbox"],
                    "person_confidence": person["confidence"],
                    "person_image": person["image"],
                    "faces": [],
                    "error": str(e)
                })
        
        # Create annotated image
        annotated_image = image_rgb.copy()
        for person in persons_detected:
            bbox = person["bbox"]
            cv2.rectangle(
                annotated_image,
                (bbox["x1"], bbox["y1"]),
                (bbox["x2"], bbox["y2"]),
                (0, 255, 0), 2
            )
            cv2.putText(
                annotated_image,
                f"Person {person['person_id'] + 1}",
                (bbox["x1"], bbox["y1"] - 10),
                cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 0), 2
            )
        
        return jsonify({
            "success": True,
            "persons_detected": len(persons_detected),
            "recognition_backend": recognition_backend,
            "detector_backend": detector_backend,
            "results": results,
            "annotated_image": encode_image_to_base64(cv2.cvtColor(annotated_image, cv2.COLOR_RGB2BGR))
        })
        
    except Exception as e:
        return jsonify({
            "success": False,
            "error": str(e)
        }), 500


@app.route('/api/analyze', methods=['POST'])
def analyze_face():
    """
    Analyze a single face for attributes (age, gender, emotion, race)
    """
    try:
        data = request.get_json()
        
        if not data or 'image' not in data:
            return jsonify({"error": "No image provided"}), 400
        
        base64_image = data['image']
        detector_backend = data.get('detector_backend', 'opencv')
        
        image = decode_base64_image(base64_image)
        
        # Analyze face attributes
        analysis = DeepFace.analyze(
            image,
            actions=['age', 'gender', 'emotion', 'race'],
            detector_backend=detector_backend,
            enforce_detection=False,
            silent=True
        )
        
        return jsonify({
            "success": True,
            "analysis": analysis
        })
        
    except Exception as e:
        return jsonify({
            "success": False,
            "error": str(e)
        }), 500


if __name__ == '__main__':
    # Ensure data directory exists
    os.makedirs('./data/test', exist_ok=True)
    
    print("Starting Face Recognition Backend...")
    print(f"Available recognition backends: {AVAILABLE_BACKENDS}")
    print(f"Available detector backends: {DETECTOR_BACKENDS}")
    
    app.run(host='0.0.0.0', port=5000, debug=True)
