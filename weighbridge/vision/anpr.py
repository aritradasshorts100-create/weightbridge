"""Optional camera snapshot capture and ANPR (license plate OCR) module."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import logging
from pathlib import Path
import re
import shutil
from typing import Optional

from PIL import Image, ImageDraw, ImageFont

logger = logging.getLogger("weighbridge.vision")

try:
    import cv2  # type: ignore
    import numpy as np  # type: ignore

    HAS_OPENCV = True
except Exception:
    cv2 = None  # type: ignore
    np = None  # type: ignore
    HAS_OPENCV = False

try:
    import pytesseract  # type: ignore

    HAS_PYTESSERACT = True
except Exception:
    pytesseract = None  # type: ignore
    HAS_PYTESSERACT = False

try:
    import easyocr  # type: ignore

    HAS_EASYOCR = True
except Exception:
    easyocr = None  # type: ignore
    HAS_EASYOCR = False


# Common Indian & international plate patterns (e.g. MH12AB1234, OD02CD5678, KA01A9999)
PLATE_REGEXES = [
    re.compile(r"[A-Z]{2}\d{1,2}[A-Z]{1,3}\d{3,4}"),
    re.compile(r"[A-Z]{2,3}\d{3,4}[A-Z]{0,2}"),
    re.compile(r"[A-Z0-9]{6,10}"),
]


def extract_plate_from_text(raw_text: str) -> str:
    """Normalize noisy OCR output and extract the most likely vehicle plate number."""
    cleaned = re.sub(r"[^A-Z0-9]", "", raw_text.upper())
    if not cleaned:
        return ""
    for pattern in PLATE_REGEXES:
        match = pattern.search(cleaned)
        if match:
            candidate = match.group(0)
            if any(ch.isalpha() for ch in candidate) and any(ch.isdigit() for ch in candidate):
                return candidate
    return ""


@dataclass(frozen=True)
class AnprResult:
    """Result from camera capture and number-plate recognition."""

    vehicle_no: str
    photo_path: str
    ocr_raw: str
    backend_used: str
    success: bool
    message: str


class AnprService:
    """Captures weighment photos and optionally recognizes vehicle license plates."""

    def __init__(self, photos_dir: Path, camera_source: str = "simulator", backend: str = "auto") -> None:
        self.photos_dir = photos_dir
        self.camera_source = camera_source
        self.backend = backend
        self._easyocr_reader = None

    def capabilities(self) -> dict[str, bool | str]:
        tesseract_bin = shutil.which("tesseract") or self._find_windows_tesseract()
        return {
            "opencv": HAS_OPENCV,
            "pytesseract": HAS_PYTESSERACT,
            "tesseract_binary": bool(tesseract_bin),
            "tesseract_path": tesseract_bin or "",
            "easyocr": HAS_EASYOCR,
        }

    @staticmethod
    def _find_windows_tesseract() -> str:
        candidates = [
            Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe"),
            Path(r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"),
        ]
        for path in candidates:
            if path.exists():
                return str(path)
        return ""

    def capture_and_recognize(
        self,
        tag: str,
        weight_kg: float = 0.0,
        simulated_plate: str = "MH12AB1234",
        run_ocr: bool = True,
    ) -> AnprResult:
        """Capture a photo from live camera or simulator and attempt ANPR."""
        day_dir = self.photos_dir / datetime.now().strftime("%Y-%m-%d")
        day_dir.mkdir(parents=True, exist_ok=True)
        safe_tag = re.sub(r"[^A-Za-z0-9_-]", "_", tag)
        photo_file = day_dir / f"{safe_tag}_{datetime.now().strftime('%H%M%S_%f')[:10]}.jpg"

        use_sim = self.camera_source.strip().lower() in ("", "simulator", "sim", "demo")
        if use_sim:
            plate_clean = re.sub(r"[^A-Z0-9]", "", simulated_plate.upper()) or "MH12AB1234"
            self._render_simulated_gate_image(photo_file, plate_clean, weight_kg)
            detected = ""
            backend_used = "simulated"
            raw_ocr = ""
            if run_ocr:
                detected, raw_ocr, backend_used = self._run_ocr_on_image(photo_file)
                if not detected:
                    # Fallback in simulated demo mode when external Tesseract binary isn't installed
                    detected = plate_clean
                    raw_ocr = plate_clean
                    backend_used = "simulated_anpr"
            return AnprResult(
                vehicle_no=detected,
                photo_path=str(photo_file),
                ocr_raw=raw_ocr,
                backend_used=backend_used,
                success=True,
                message=f"Captured simulated gate photo ({photo_file.name})",
            )

        if not HAS_OPENCV:
            return AnprResult(
                vehicle_no="",
                photo_path="",
                ocr_raw="",
                backend_used="none",
                success=False,
                message="OpenCV (cv2) is not installed for live camera capture.",
            )

        source: int | str = int(self.camera_source) if self.camera_source.isdigit() else self.camera_source
        cap = cv2.VideoCapture(source)
        try:
            if not cap.isOpened():
                return AnprResult(
                    vehicle_no="",
                    photo_path="",
                    ocr_raw="",
                    backend_used="none",
                    success=False,
                    message=f"Could not open camera source: {self.camera_source}",
                )
            ok, frame = cap.read()
            if not ok or frame is None:
                return AnprResult(
                    vehicle_no="",
                    photo_path="",
                    ocr_raw="",
                    backend_used="none",
                    success=False,
                    message="Camera returned an empty frame.",
                )
            stamp = f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | {weight_kg:,.0f} kg"
            cv2.rectangle(frame, (8, 8), (520, 42), (15, 23, 42), -1)
            cv2.putText(frame, stamp, (16, 32), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2)
            cv2.imwrite(str(photo_file), frame)
        finally:
            cap.release()

        if not run_ocr:
            return AnprResult(
                vehicle_no="",
                photo_path=str(photo_file),
                ocr_raw="",
                backend_used="snapshot_only",
                success=True,
                message=f"Saved camera photo ({photo_file.name})",
            )

        detected, raw_ocr, backend_used = self._run_ocr_on_image(photo_file)
        return AnprResult(
            vehicle_no=detected,
            photo_path=str(photo_file),
            ocr_raw=raw_ocr,
            backend_used=backend_used,
            success=True,
            message=(
                f"Detected plate {detected}" if detected else "Photo saved; plate OCR did not find a match"
            ),
        )

    def _run_ocr_on_image(self, image_path: Path) -> tuple[str, str, str]:
        """Attempt license-plate extraction using OpenCV plate localization + Tesseract or EasyOCR."""
        if not HAS_OPENCV:
            return "", "", "none"

        img = cv2.imread(str(image_path))
        if img is None:
            return "", "", "none"

        rois = self._extract_plate_candidates(img)
        rois.append(img)  # Also check full frame as fallback

        preferred = self.backend.lower()
        if preferred in ("auto", "tesseract") and HAS_PYTESSERACT:
            tess_bin = shutil.which("tesseract") or self._find_windows_tesseract()
            if tess_bin:
                pytesseract.pytesseract.tesseract_cmd = tess_bin
                for roi in rois:
                    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY) if len(roi.shape) == 3 else roi
                    _, thresh = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
                    try:
                        text = pytesseract.image_to_string(
                            thresh,
                            config="--psm 7 -c tessedit_char_whitelist=ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789",
                        )
                    except Exception:
                        text = ""
                    plate = extract_plate_from_text(text)
                    if plate:
                        return plate, text.strip(), "tesseract"

        if preferred in ("auto", "easyocr") and HAS_EASYOCR:
            try:
                if self._easyocr_reader is None:
                    self._easyocr_reader = easyocr.Reader(["en"], gpu=False, verbose=False)
                for roi in rois:
                    results = self._easyocr_reader.readtext(roi, detail=0)
                    joined = " ".join(results)
                    plate = extract_plate_from_text(joined)
                    if plate:
                        return plate, joined, "easyocr"
            except Exception as exc:
                logger.warning("EasyOCR failed: %s", exc)

        return "", "", "unavailable"

    @staticmethod
    def _extract_plate_candidates(img: "np.ndarray") -> list["np.ndarray"]:
        """Use edge and contour geometry to isolate rectangular license plate regions."""
        candidates: list["np.ndarray"] = []
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        filtered = cv2.bilateralFilter(gray, 11, 17, 17)
        edges = cv2.Canny(filtered, 30, 200)
        contours, _ = cv2.findContours(edges.copy(), cv2.RETR_TREE, cv2.CHAIN_APPROX_SIMPLE)
        contours = sorted(contours, key=cv2.contourArea, reverse=True)[:15]
        for contour in contours:
            peri = cv2.arcLength(contour, True)
            approx = cv2.approxPolyDP(contour, 0.02 * peri, True)
            if len(approx) == 4:
                x, y, w, h = cv2.boundingRect(approx)
                aspect = w / float(max(h, 1))
                if 2.0 <= aspect <= 6.5 and w >= 60 and h >= 18:
                    candidates.append(img[y : y + h, x : x + w])
        return candidates

    @staticmethod
    def _render_simulated_gate_image(out_path: Path, plate: str, weight_kg: float) -> None:
        """Render a realistic weighbridge gate snapshot for demo & offline testing."""
        w, h = 640, 360
        img = Image.new("RGB", (w, h), (26, 36, 52))
        draw = ImageDraw.Draw(img)

        # Ground platform & lane markings
        draw.rectangle([0, 245, w, h], fill=(45, 55, 72))
        draw.rectangle([40, 260, w - 40, 280], fill=(234, 179, 8))
        draw.rectangle([50, 264, w - 50, 276], fill=(71, 85, 105))

        # Stylized truck front cab
        draw.rounded_rectangle([180, 75, 460, 245], radius=18, fill=(51, 65, 85), outline=(148, 163, 184), width=3)
        draw.rounded_rectangle([205, 95, 435, 158], radius=8, fill=(14, 116, 144), outline=(186, 230, 253), width=2)
        draw.rectangle([195, 185, 235, 210], fill=(253, 224, 71))
        draw.rectangle([405, 185, 445, 210], fill=(253, 224, 71))

        # License plate rectangle
        draw.rounded_rectangle([225, 190, 415, 234], radius=4, fill=(248, 250, 252), outline=(15, 23, 42), width=3)
        draw.rectangle([228, 193, 242, 231], fill=(37, 99, 235))

        try:
            font_lg = ImageFont.truetype("arial.ttf", 20)
            font_sm = ImageFont.truetype("arial.ttf", 14)
        except Exception:
            font_lg = ImageFont.load_default()
            font_sm = ImageFont.load_default()

        draw.text((252, 200), plate, fill=(15, 23, 42), font=font_lg)

        # CCTV timestamp & scale overlay bar
        draw.rectangle([0, 0, w, 36], fill=(15, 23, 42))
        overlay = f"GATE CAM 01 | {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | SCALE: {weight_kg:,.0f} kg"
        draw.text((14, 10), overlay, fill=(226, 232, 240), font=font_sm)

        img.save(out_path, format="JPEG", quality=90)
