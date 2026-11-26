"""Generate Windows .ico application icon for PyInstaller and Inno Setup."""

from pathlib import Path
from PIL import Image, ImageDraw


def main() -> None:
    out_path = Path(__file__).resolve().parent.parent / "build" / "app.ico"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    size = 256
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    draw.rounded_rectangle([12, 12, 244, 244], radius=44, fill=(15, 23, 42, 255), outline=(13, 148, 136, 255), width=12)
    draw.rounded_rectangle([38, 162, 218, 196], radius=10, fill=(20, 184, 166, 255))
    draw.rounded_rectangle([48, 82, 152, 148], radius=10, fill=(248, 250, 252, 255))
    draw.rounded_rectangle([160, 100, 206, 148], radius=10, fill=(248, 250, 252, 255))
    draw.rectangle([172, 110, 198, 128], fill=(56, 189, 248, 255))
    for cx in (74, 126, 184):
        draw.ellipse([cx - 14, 136, cx + 14, 164], fill=(13, 148, 136, 255))

    img.save(out_path, format="ICO", sizes=[(256, 256), (128, 128), (64, 64), (32, 32), (16, 16)])
    print(f"Generated {out_path}")


if __name__ == "__main__":
    main()
