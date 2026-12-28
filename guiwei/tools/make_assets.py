"""Generate the native app's icons and onboarding illustration (run once; Pillow required)."""

from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

APP = Path(__file__).resolve().parent.parent
ASSETS = APP / "assets"
ASSETS.mkdir(exist_ok=True)
FONT_DIR = Path(r"C:\Windows\Fonts")


def serif(size):
    for name in ("STZHONGS.TTF", "STSONG.TTF", "simsun.ttc"):
        try:
            return ImageFont.truetype(str(FONT_DIR / name), size)
        except Exception:
            pass
    return ImageFont.load_default()


def make_icon():
    s = 1024
    im = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((0, 0, s - 1, s - 1), radius=int(s * 0.245), fill=(198, 80, 47, 255))
    d.rounded_rectangle(
        (int(s * 0.075), int(s * 0.075), s - int(s * 0.075), s - int(s * 0.075)),
        radius=int(s * 0.19), outline=(226, 116, 84, 255), width=int(s * 0.016),
    )
    font = serif(int(s * 0.64))
    text = "\u5f52"
    box = d.textbbox((0, 0), text, font=font)
    w, h = box[2] - box[0], box[3] - box[1]
    d.text(((s - w) // 2 - box[0], (s - h) // 2 - box[1] + int(s * 0.005)), text, font=font, fill=(255, 248, 234, 255))
    icon = im.resize((256, 256), Image.LANCZOS)
    icon.save(ASSETS / "app.ico", format="ICO", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    icon.save(ASSETS / "app.png")


def rotated_card(size, angle, fill, border, drawer):
    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    w, h = size
    d.rounded_rectangle((4, 4, w - 5, h - 5), radius=44, fill=fill, outline=border, width=4)
    drawer(d, w, h)
    return layer.rotate(angle, resample=Image.BICUBIC, expand=True)


def make_onboarding():
    W, H = 960, 880
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.ellipse((158, 136, 780, 758), fill="#f3ead9")
    d.ellipse((770, 88, 848, 166), fill="#e8dcc4")
    d.ellipse((96, 640, 136, 680), fill="#e4d6bc")
    d.ellipse((790, 612, 838, 660), fill="#e8dcc4")

    def back(draw, w, h):
        draw.rounded_rectangle((88, 80, 286, 104), radius=12, fill="#c8b99b")
        for i, y in enumerate((158, 204, 250)):
            draw.rounded_rectangle((88, y, 318 - i * 44, y + 14), radius=7, fill="#e4d9c3")
        draw.rounded_rectangle((88, 306, 190, 364), radius=20, fill="#f0d9cd")

    def front(draw, w, h):
        draw.rounded_rectangle((86, 82, 216, 108), radius=12, fill="#b9c7b4")
        draw.rounded_rectangle((86, 152, 170, 236), radius=22, fill="#c8dcc4")
        draw.ellipse((232, 148, 316, 232), fill="#f1dba9")
        draw.rounded_rectangle((86, 292, 342, 306), radius=7, fill="#e4d9c3")
        draw.rounded_rectangle((86, 332, 286, 346), radius=7, fill="#e4d9c3")
        draw.rounded_rectangle((86, 372, 220, 386), radius=7, fill="#e9dfcc")

    back_card = rotated_card((400, 500), 8, "#fffaf0", "#d8cdb6", back)
    im.alpha_composite(back_card, (138, 120))
    front_card = rotated_card((420, 548), -7, "#fffdf7", "#d6cbb3", front)
    im.alpha_composite(front_card, (372, 96))

    # The tray in front.
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((148, 594, 812, 806), radius=56, fill="#e9c8ad", outline="#d2a786", width=5)
    d.rounded_rectangle((208, 590, 748, 642), radius=26, fill="#f6e6d3", outline="#d2a786", width=4)
    d.rounded_rectangle((392, 692, 568, 758), radius=33, fill="#fff7ea")
    label_font = serif(54)
    box = d.textbbox((0, 0), "\u5f52\u4f4d", font=label_font)
    tw, th = box[2] - box[0], box[3] - box[1]
    d.text((480 - tw / 2 - box[0], 725 - th / 2 - box[1]), "\u5f52\u4f4d", font=label_font, fill="#9c5b3c")

    im = im.resize((480, 440), Image.LANCZOS)
    im.save(ASSETS / "onboarding.png")


if __name__ == "__main__":
    make_icon()
    make_onboarding()
    print("assets written to", ASSETS)
