"""Camera capture and ANPR package."""

from weighbridge.vision.anpr import AnprResult, AnprService, extract_plate_from_text

__all__ = ["AnprResult", "AnprService", "extract_plate_from_text"]
