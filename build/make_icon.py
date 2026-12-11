"""生成应用图标（喇叭 + 声波），输出多尺寸 .ico。"""
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent / "app.ico"


def draw(size: int) -> Image.Image:
    s = size
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pad = max(1, s // 16)
    r = s // 5
    d.rounded_rectangle([pad, pad, s - pad, s - pad], radius=r, fill=(21, 74, 128, 255))
    d.rounded_rectangle([pad, pad, s - pad, int(s * 0.50)], radius=r, fill=(31, 96, 158, 255))

    cy = int(s * 0.50)
    x0, x1, x2 = int(s * 0.22), int(s * 0.32), int(s * 0.47)   # 箱体左/右, 锥口
    h1, h2 = int(s * 0.075), int(s * 0.190)                    # 箱体半高, 锥口半高
    white = (255, 255, 255, 255)

    d.rounded_rectangle([x0, cy - h1, x1, cy + h1], radius=max(1, s // 48), fill=white)
    d.polygon([(x1 - 1, cy - h1), (x2, cy - h2), (x2, cy + h2), (x1 - 1, cy + h1)], fill=white)

    for i, rad in enumerate((0.10, 0.165, 0.23)):
        rr = int(s * rad)
        w = max(2, s // 38)
        d.arc([x2 - rr, cy - rr, x2 + rr, cy + rr], start=-42, end=42,
              fill=(255, 255, 255, 240 - i * 55), width=w)
    return img


def main() -> int:
    img = draw(256)
    img.save(OUT, format="ICO", sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])
    img.save(OUT.with_name("app_icon_preview.png"))
    print("icon ok:", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
