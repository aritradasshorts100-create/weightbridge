# WeighBridge Auto Logger

**WeighBridge Auto Logger** is a production-ready, offline Windows desktop application that reads truck weights directly from industrial weighbridge indicators (RS-232 COM port, TCP/IP, or built-in Simulator), manages 1st/2nd weighment and stored-tare workflows, captures gate photos and ANPR number plates, exports automatically to Excel without corruption, prints PDF weighment slips, and detects fraud/anomalies with a tamper-proof SHA-256 audit log.

---

## Architecture & Folder Structure

```text
weighbridge-auto-logger/
├── main.py                              # Application entry point (--demo, --minimized, --data-dir)
├── requirements.txt                     # Complete Python dependencies (UI, serial, Excel, PDF, OCR, tests, PyInstaller)
├── .env.example                         # Template for initial Admin/Operator/Viewer seed passwords
├── weighbridge/
│   ├── config.py                        # AppConfig dataclass, .env loader, JSON persistence & Windows data dirs
│   ├── logging_setup.py                 # Rotating file logger (data/logs/weighbridge.log)
│   ├── auth/security.py                 # scrypt password hashing + Admin / Operator / Viewer RBAC
│   ├── db/
│   │   ├── database.py                  # SQLite WAL-mode initialization, default seeds & online backup
│   │   └── repositories.py              # Vehicles, Parties, Materials, Weighments, AuditLog (SHA-256 hash chain)
│   ├── parsers/
│   │   ├── base.py                      # ParsedReading + unit conversions (kg, t, lb)
│   │   ├── builtin.py                   # STGSParser, PlainNumericParser, ContinuousStreamParser
│   │   ├── custom.py                    # CustomRegexParser + auto_detect_pattern()
│   │   └── registry.py                  # Pluggable parser registry
│   ├── hardware/
│   │   ├── transport.py                 # RS-232 SerialTransport & TcpTransport
│   │   ├── simulator.py                 # Built-in realistic SimulatorTransport + auto-demo cycle
│   │   └── scale_service.py             # Threaded auto-reconnecting scale reader + Test Connection probe
│   ├── vision/anpr.py                   # OpenCV camera capture + Tesseract/EasyOCR + Simulated Gate Cam
│   ├── workflow/
│   │   ├── stability.py                 # Time/tolerance stability detector + jump & drift tracking
│   │   ├── state_machine.py             # IDLE -> WEIGHING -> STABLE_CAPTURED -> WAIT_DEPARTURE
│   │   └── weighment_engine.py          # 1st/2nd weighments, Gross/Tare/Net, Stored Tare, Audited edits
│   ├── fraud/detector.py                # All 9 anomaly/fraud rules
│   ├── excel/exporter.py                # openpyxl monthly/daily rotation, Summary sheet, lock retry queue
│   ├── reports/
│   │   ├── slip_pdf.py                  # ReportLab PDF weighment slip + Windows print helper
│   │   └── report_exporter.py           # Filtered Excel & PDF summary report exports
│   ├── services/
│   │   ├── app_controller.py            # Coordinates scale events, ANPR, DB, Excel worker, sound alerts
│   │   ├── backup_service.py            # Daily SQLite online backup + Excel/config backup scheduler
│   │   └── windows_startup.py           # HKCU Run auto-start on Windows boot
│   └── ui/                              # Large-font touchscreen-friendly PySide6 UI + System Tray
├── scripts/generate_samples.py          # Generates Sample Excel & Sample PDF Weighment Slips
├── samples/                             # Sample PDF weighment slips (Excel generated via script)
├── packaging/                           # PyInstaller spec, Inno Setup .iss, icon script, and build_installer.ps1
└── tests/                               # Comprehensive pytest unit + end-to-end test suite
```

---

## Fresh Clone Setup (Windows / Python 3.11+)

### 1. Clone and Create Virtual Environment
```powershell
git clone <your-repo-url> weighbridge-auto-logger
cd weighbridge-auto-logger
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 2. Configure Initial User Credentials (`.env`)
Copy `.env.example` to `.env` and set strong initial passwords for the seeded `admin`, `operator`, and `viewer` accounts before launching for the first time:
```powershell
copy .env.example .env
# Edit .env and set WEIGHBRIDGE_ADMIN_PASSWORD, WEIGHBRIDGE_OPERATOR_PASSWORD, WEIGHBRIDGE_VIEWER_PASSWORD
```
*(If `.env` is omitted on a fresh database, random bootstrap passwords are generated automatically; you can always reset passwords later as Admin in **Settings -> Fraud Rules & Users**.)*

### 3. Run the Application
- **Standard login mode:**
  ```powershell
  .\.venv\Scripts\python.exe main.py
  ```
- **Simulator demo mode (no weighbridge hardware required):**
  ```powershell
  .\.venv\Scripts\python.exe main.py --demo
  ```

---

## Using Simulator Mode

In Simulator mode (`--demo` or **Settings -> Hardware & Connection -> Transport Mode: `simulator`**):
1. Select or type a vehicle number (e.g. `MH12AB1234`), or leave blank if simulated Camera ANPR is enabled.
2. Click **Auto-Demo Full Cycle** on the Dashboard.
3. The simulator automatically ramps a loaded truck (`28,450 kg`), stabilizes, captures Weight 1 + gate photo, returns to zero (`0 kg`), then returns empty (`10,200 kg`), computes Net Weight (`18,250 kg`), appends the row to Excel, and creates a PDF weighment slip.
4. Use **Platform Jump Fraud (+190 kg)**, **Post-Lock Drift (+95 kg)**, or **Overweight (48,500 kg)** buttons to test live fraud detection and alerts.

---

## Connecting a Real Weighbridge Indicator

1. Connect your weighbridge indicator via **RS-232 / USB-to-Serial (COM port)** or **TCP/IP Ethernet-to-Serial converter**.
2. Sign in as **Admin** and open **Settings -> Hardware & Connection**:
   - Select `serial` (with COM port, baud rate, parity, data bits, stop bits) or `tcp` (with host & port).
   - Click **Test Connection (Probe 2s)** or **Toggle Live Raw Monitor** to inspect incoming frames live.
3. Open **Settings -> Parser & Custom Regex**:
   - Select a built-in parser (`ST,GS`, `Plain Numeric`, or `Continuous Stream`), **or** paste a sample raw line into **Custom Regex Auto-Detector** and click **Auto-Detect Weight Pattern**.
4. Click **Save & Apply All Settings**.

---

## Fraud & Anomaly Rules (All 9 Checks)

1. Net weight is zero or negative.
2. Tare weight deviates from vehicle's stored tare or historical average tare by more than `X kg` or `X%`.
3. Gross weight exceeds registered/legal capacity.
4. Same vehicle weighed twice within `M` minutes, or pending 1st weighment older than `N` hours.
5. Identical Gross/Tare/Net weights repeated across different vehicles.
6. Weight changed significantly between stable lock and printed/finalized value.
7. Weighments recorded outside configured plant operating hours.
8. Manual weight entry or Admin edit (requires mandatory reason).
9. Abnormal sudden jump/drop on the platform during weighing.

Every action is recorded in a SHA-256 hash-chained `audit_logs` table verifiable from **Audit Log -> Verify Chain Integrity**.

---

## Running Tests & Generating Samples

```powershell
# Run full unit & integration test suite
.\.venv\Scripts\python.exe -m pytest

# Generate sample Excel log and PDF weighment slips in samples/
.\.venv\Scripts\python.exe scripts\generate_samples.py
```

---

## Building the Windows Executable & Installer (.exe)

1. Run the automated packaging script:
   ```powershell
   .\packaging\build_installer.ps1
   ```
2. This runs `pytest`, builds the application bundle via PyInstaller (`dist\WeighBridgeAutoLogger\WeighBridgeAutoLogger.exe`) and standalone portable executable (`dist\WeighBridgeAutoLogger_Portable.exe`).
3. If [Inno Setup 6](https://jrsoftware.org/isinfo.php) (`ISCC.exe`) is installed (`winget install JRSoftware.InnoSetup`), it also compiles the single Windows Setup installer:
   - `dist\WeighBridgeAutoLogger_Setup_v1.0.0.exe` (with Desktop/Start Menu shortcuts and optional boot-to-tray auto-start).
