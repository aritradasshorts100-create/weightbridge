"""Generate realistic sample Excel log and sample PDF weighment slips using the real app engine."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
import shutil
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from weighbridge.auth import Role, UserSession
from weighbridge.config import AppConfig, AppPaths
from weighbridge.db import AuditRepository, Database, MasterDataRepository, WeighmentRepository
from weighbridge.excel import ExcelExporter
from weighbridge.fraud import FraudDetector
from weighbridge.reports import generate_weighment_slip_pdf
from weighbridge.vision import AnprService
from weighbridge.workflow import WeighmentEngine


def main() -> None:
    samples_dir = ROOT / "samples"
    samples_dir.mkdir(parents=True, exist_ok=True)
    sample_photos_dir = samples_dir / "sample_photos"
    sample_photos_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        cfg = AppConfig(
            company_name="Apex Industrial Weighbridge Pvt. Ltd.",
            company_address="Plot 42, Steel & Minerals Industrial Estate, Phase II",
            company_phone="+91 98765 43210",
            weighbridge_name="WB-01 (Main Gate 80T Electronic)",
            operating_hours_enabled=True,
            operating_start_hour="06:00",
            operating_end_hour="22:00",
            excel_filename_prefix="Sample_WeighBridge_Log",
            excel_output_dir=str(tmp_path / "excel"),
            backup_dir=str(tmp_path / "backups"),
        )
        paths = AppPaths.from_root(tmp_path, cfg)
        db = Database(paths.db_file)
        audit = AuditRepository(db)
        master = MasterDataRepository(db, audit)
        repo = WeighmentRepository(db, audit)
        fraud = FraudDetector(cfg, repo)
        engine = WeighmentEngine(cfg, repo, master, audit, fraud)
        excel = ExcelExporter(cfg, paths.excel_dir, repo)
        anpr = AnprService(samples_dir / "sample_photos", camera_source="simulator", backend="simulated")

        op = UserSession(2, "operator", "R. Sharma (Operator)", Role.OPERATOR)
        base_day = datetime.now().replace(hour=9, minute=15, second=0, microsecond=0)

        # Sample 1: Clean OK Inbound trip (MH12AB1234)
        photo1 = anpr.capture_and_recognize("SAMPLE_1", 28450.0, simulated_plate="MH12AB1234")
        engine.process_capture(
            "MH12AB1234",
            28450.0,
            actor=op,
            party_name="Shree Balaji Minerals",
            material_name="Iron Ore Fines",
            direction="INBOUND",
            photo_path=photo1.photo_path,
            captured_at_iso=base_day.isoformat(),
        )
        ok_trip = engine.process_capture(
            "MH12AB1234",
            10200.0,
            actor=op,
            photo_path=photo1.photo_path,
            captured_at_iso=(base_day + timedelta(minutes=22)).isoformat(),
        )

        # Sample 2: Clean OK Stored-Tare Outbound trip (OD02CD5678)
        photo2 = anpr.capture_and_recognize("SAMPLE_2", 31650.0, simulated_plate="OD02CD5678")
        engine.process_capture(
            "OD02CD5678",
            31650.0,
            actor=op,
            party_name="Bharat Steel & Ispat Ltd.",
            material_name="Steam Coal",
            direction="OUTBOUND",
            photo_path=photo2.photo_path,
            captured_at_iso=(base_day + timedelta(hours=1, minutes=10)).isoformat(),
        )

        # Sample 3: Clean OK Agro trip (HR05EF9012)
        engine.process_capture(
            "HR05EF9012",
            8900.0,
            actor=op,
            party_name="Kaveri Agro Rice Mills",
            material_name="Paddy (Raw Rice)",
            direction="OUTBOUND",
            captured_at_iso=(base_day + timedelta(hours=2)).isoformat(),
        )
        engine.process_capture(
            "HR05EF9012",
            24750.0,
            actor=op,
            captured_at_iso=(base_day + timedelta(hours=2, minutes=35)).isoformat(),
        )

        # Sample 4: Flagged Anomaly trip (Over capacity + Manual entry)
        photo4 = anpr.capture_and_recognize("SAMPLE_4", 53400.0, simulated_plate="KA01GH3456")
        engine.process_capture(
            "KA01GH3456",
            53400.0,
            actor=op,
            party_name="Deccan Infra Logistics",
            material_name="TMT Steel Bars",
            direction="INBOUND",
            source="MANUAL",
            manual_reason="Indicator display blinked; manually entered by operator",
            photo_path=photo4.photo_path,
            captured_at_iso=(base_day + timedelta(hours=3, minutes=15)).isoformat(),
        )
        flagged_trip = engine.process_capture(
            "KA01GH3456",
            14500.0,
            actor=op,
            photo_path=photo4.photo_path,
            captured_at_iso=(base_day + timedelta(hours=3, minutes=40)).isoformat(),
        )

        sync_res = excel.sync_pending()
        if sync_res.last_file:
            shutil.copy2(sync_res.last_file, samples_dir / "Sample_WeighBridge_Log.xlsx")

        generate_weighment_slip_pdf(
            ok_trip.weighment,
            cfg,
            samples_dir / "Sample_Weighment_Slip.pdf",
        )
        generate_weighment_slip_pdf(
            flagged_trip.weighment,
            cfg,
            samples_dir / "Sample_Weighment_Slip_Flagged.pdf",
        )

    print("Generated sample deliverables in:", samples_dir)


if __name__ == "__main__":
    main()
