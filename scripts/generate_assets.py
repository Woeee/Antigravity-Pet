#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Generate extensible fine-pixel pet skins under assets/skins/<skin_id>/ plus
plugin logo and soft completion chime WAV.

Skins generated:
1. sprout     - Codex-inspired pixel sprout pet (default)
2. golden_cat - Golden British Shorthair (黄色金渐层小猫) with black-rimmed glasses while working
"""

from collections import deque
import json
import math
import os
import struct
import wave
import numpy as np
from PIL import Image, ImageDraw

PLUGIN_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
ASSETS_DIR = os.path.join(PLUGIN_DIR, "assets")
BASE_DIR = os.path.join(ASSETS_DIR, "base")
SKINS_DIR = os.path.join(ASSETS_DIR, "skins")
DOCS_DIR = os.path.join(PLUGIN_DIR, "docs")


def stage_reference_sources():
    """Ensure self-contained base reference directory exists."""
    os.makedirs(BASE_DIR, exist_ok=True)


def extract_clean_sprite(img_path):
    im = Image.open(img_path).convert("RGBA")
    arr = np.array(im, dtype=np.float32)
    h, w, _ = arr.shape

    def is_bg_pixel(x, y):
        r, g, b, _ = arr[y, x]
        mn = min(r, g, b)
        mx = max(r, g, b)
        return mn >= 218.0 and (mx - mn) <= 14.0

    visited = np.zeros((h, w), dtype=bool)
    q = deque()
    for x in range(w):
        for y in (0, h - 1):
            if is_bg_pixel(x, y) and not visited[y, x]:
                visited[y, x] = True
                q.append((x, y))
    for y in range(h):
        for x in (0, w - 1):
            if is_bg_pixel(x, y) and not visited[y, x]:
                visited[y, x] = True
                q.append((x, y))

    while q:
        cx, cy = q.popleft()
        for nx, ny in ((cx - 1, cy), (cx + 1, cy), (cx, cy - 1), (cx, cy + 1)):
            if 0 <= nx < w and 0 <= ny < h and not visited[ny, nx]:
                if is_bg_pixel(nx, ny):
                    visited[ny, nx] = True
                    q.append((nx, ny))

    arr[visited, 3] = 0.0

    for y in range(h):
        for x in range(w):
            if visited[y, x]:
                continue
            adj_bg = False
            for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                if not (0 <= nx < w and 0 <= ny < h) or visited[ny, nx]:
                    adj_bg = True
                    break
            if adj_bg:
                r, g, b, a = arr[y, x]
                lum = (r + g + b) / 3.0
                chroma = max(r, g, b) - min(r, g, b)
                if lum > 185.0 and chroma < 24.0:
                    alpha_factor = max(0.0, min(1.0, (242.0 - lum) / 75.0))
                    arr[y, x, 0] = r * 0.68
                    arr[y, x, 1] = g * 0.66
                    arr[y, x, 2] = b * 0.64
                    arr[y, x, 3] = a * alpha_factor

    fg = arr[:, :, 3] > 0
    rgb = arr[:, :, :3]
    gray = (0.299 * rgb[:, :, 0] + 0.587 * rgb[:, :, 1] + 0.114 * rgb[:, :, 2])[:, :, None]
    harmonized = (rgb * 0.92 + gray * 0.08) * 0.985
    arr[:, :, :3] = np.where(fg[:, :, None], harmonized, rgb)

    out = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGBA")
    bbox = out.getbbox()
    return out.crop(bbox) if bbox else out


def place_on_canvas(im, cw=116, ch=116, bottom_pad=8, dx=0, dy=0):
    canvas = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    x = (cw - im.width) // 2 + dx
    y = ch - im.height - bottom_pad + dy
    canvas.alpha_composite(im, (x, y))
    return canvas


def shift_sprout_top(sprite_im, split_y=28, sprout_dx=1, body_dy=0):
    w, h = sprite_im.size
    out = Image.new("RGBA", (w + 4, h + 4), (0, 0, 0, 0))
    sprout = sprite_im.crop((0, 0, w, split_y))
    rest = sprite_im.crop((0, split_y, w, h))
    out.alpha_composite(rest, (2, 2 + split_y + body_dy))
    out.alpha_composite(sprout, (2 + sprout_dx, 2 + body_dy))
    bbox = out.getbbox()
    return out.crop(bbox) if bbox else sprite_im


def draw_pixel_apple_logo(im, cx, cy, color=(214, 217, 222, 255), hi=(228, 231, 236, 255)):
    pattern = [
        ".....LL...",
        "....LL....",
        "..AA..AA..",
        ".AAAAAAAA.",
        ".AAAAAAA..",
        ".AAAAAA...",
        ".AAAAAA...",
        ".AAAAAAA..",
        ".AAAAAAAA.",
        "..AAAAAA..",
        "...AA.AA..",
    ]
    ox = cx - 5
    oy = cy - 5
    for dy, row in enumerate(pattern):
        for dx, ch in enumerate(row):
            if ch == ".":
                continue
            px, py = ox + dx, oy + dy
            if 0 <= px < im.width and 0 <= py < im.height:
                c = color if ch == "A" else hi
                if ch == "A" and dx in (2, 3) and dy in (3, 4):
                    c = hi
                im.putpixel((px, py), c)


def draw_angled_macbook():
    """Draw a standalone fine-pixel solid #9a9ea5 Apple MacBook with centered light-gray Apple logo
    matching the exact silhouette & colors of the Sprout working MacBook (54x35)."""
    im = Image.new("RGBA", (54, 35), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)

    rim = (84, 88, 94, 255)
    solid = (154, 158, 165, 255)
    shadow = (134, 138, 145, 255)

    # Slanted lid polygon (tilts left-top like MacBook viewed from front-left)
    lid_outer = [(2, 2), (40, 2), (46, 27), (8, 27)]
    d.polygon(lid_outer, fill=rim)
    lid_inner = [(3, 3), (39, 3), (45, 26), (9, 26)]
    d.polygon(lid_inner, fill=solid)

    # Rounded corner smoothing on lid top
    d.point([(2, 2), (40, 2)], fill=(0, 0, 0, 0))

    # Keyboard base extending slightly to the right
    d.rounded_rectangle([7, 26, 52, 33], radius=2, fill=rim)
    d.rectangle([8, 27, 51, 31], fill=solid)
    d.rectangle([8, 31, 51, 32], fill=shadow)

    # Centered light-gray Apple logo on lid
    draw_pixel_apple_logo(im, 25, 15, color=(214, 217, 222, 255), hi=(228, 231, 236, 255))
    return im


def draw_carried_macbook(paw_color=(212, 208, 162, 255), paw_outline=(68, 52, 34, 255)):
    mac = Image.new("RGBA", (36, 23), (0, 0, 0, 0))
    d = ImageDraw.Draw(mac)
    d.rounded_rectangle([0, 0, 35, 22], radius=3, fill=(84, 88, 94, 255))
    d.rounded_rectangle([1, 1, 34, 21], radius=2, fill=(154, 158, 165, 255))
    draw_pixel_apple_logo(mac, 17, 11, color=(214, 217, 222, 255), hi=(228, 231, 236, 255))
    d.rounded_rectangle([30, 9, 35, 15], radius=2, fill=paw_outline)
    d.rounded_rectangle([31, 10, 34, 14], radius=1, fill=paw_color)
    return mac


def draw_fine_sofa(width=92, height=50):
    im = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)

    outline = (68, 56, 46, 255)
    back_top = (164, 158, 147, 255)
    back_main = (146, 140, 130, 255)
    back_shade = (128, 122, 112, 255)
    seat_top = (158, 152, 141, 255)
    seat_front = (132, 126, 116, 255)
    base_dark = (108, 102, 93, 255)
    wood_leg = (88, 68, 50, 255)
    pillow_fill = (214, 209, 178, 255)
    pillow_edge = (118, 108, 86, 255)

    d.rounded_rectangle([12, 42, 19, 48], radius=1, fill=outline)
    d.rectangle([13, 43, 18, 46], fill=wood_leg)
    d.rounded_rectangle([width - 20, 42, width - 13, 48], radius=1, fill=outline)
    d.rectangle([width - 19, 43, width - 14, 46], fill=wood_leg)

    d.rounded_rectangle([8, 4, width - 9, 34], radius=7, fill=outline)
    d.rounded_rectangle([9, 5, width - 10, 33], radius=6, fill=back_top)
    d.rounded_rectangle([9, 8, width - 10, 33], radius=5, fill=back_main)
    mid_x = width // 2
    d.line([(mid_x, 7), (mid_x, 29)], fill=back_shade)
    d.line([(mid_x + 1, 7), (mid_x + 1, 29)], fill=back_top)

    d.rounded_rectangle([13, 13, 31, 29], radius=4, fill=pillow_edge)
    d.rounded_rectangle([14, 14, 30, 28], radius=3, fill=pillow_fill)

    d.rounded_rectangle([3, 16, 16, 42], radius=5, fill=outline)
    d.rounded_rectangle([4, 17, 15, 41], radius=4, fill=back_top)
    d.rounded_rectangle([4, 20, 15, 41], radius=4, fill=back_main)

    d.rounded_rectangle([width - 17, 16, width - 4, 42], radius=5, fill=outline)
    d.rounded_rectangle([width - 16, 17, width - 5, 41], radius=4, fill=back_top)
    d.rounded_rectangle([width - 16, 20, width - 5, 41], radius=4, fill=back_main)

    d.rounded_rectangle([12, 26, width - 13, 43], radius=4, fill=outline)
    d.rounded_rectangle([13, 27, width - 14, 35], radius=3, fill=seat_top)
    d.rectangle([13, 33, width - 14, 38], fill=seat_front)
    d.rectangle([13, 39, width - 14, 42], fill=base_dark)
    d.line([(mid_x, 28), (mid_x, 38)], fill=back_shade)
    return im


def make_square_avatar(im, size=64, pixel_crisp=True, pad_ratio=0.10):
    """Create a crisp centered square icon with configurable transparent padding."""
    bbox = im.getbbox()
    cropped = im.crop(bbox) if bbox else im
    sq = max(cropped.width, cropped.height)
    pad = int(round(sq * pad_ratio))
    side = sq + pad * 2
    canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    canvas.alpha_composite(cropped, ((side - cropped.width) // 2, (side - cropped.height) // 2))
    resample = Image.NEAREST if pixel_crisp else Image.LANCZOS
    return canvas.resize((size, size), resample)


# ---------------------------------------------------------------------------
# Skin 1: Sprout (草芽)
# ---------------------------------------------------------------------------
def restyle_mac_apple_silver(work_im):
    arr = np.array(work_im, dtype=np.float32)
    h, w, _ = arr.shape

    y_start = int(h * 0.64)
    lid_min_x, lid_max_x = w, 0
    lid_min_y, lid_max_y = h, 0

    SOLID_GRAY = (154.0, 158.0, 165.0)
    BASE_SHADOW = (134.0, 138.0, 145.0)
    RIM_GRAY = (84.0, 88.0, 94.0)

    lap_mask = np.zeros((h, w), dtype=bool)
    for y in range(y_start, h):
        for x in range(0, int(w * 0.78)):
            r, g, b, a = arr[y, x]
            if a < 25:
                continue
            is_neutral_dark = abs(r - g) < 16 and abs(g - b) < 18 and r < 145
            is_inside_lid = (x < int(w * 0.60) and y >= int(h * 0.66) and y <= int(h * 0.90))
            if is_neutral_dark or is_inside_lid:
                lap_mask[y, x] = True

    for y in range(y_start, h):
        for x in range(0, int(w * 0.78)):
            if not lap_mask[y, x]:
                continue
            is_exterior = False
            for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                if nx < 0 or nx >= w or ny < 0 or ny >= h or not lap_mask[ny, nx]:
                    is_exterior = True
                    break

            if is_exterior:
                arr[y, x, 0], arr[y, x, 1], arr[y, x, 2] = RIM_GRAY
            elif y >= int(h * 0.93):
                arr[y, x, 0], arr[y, x, 1], arr[y, x, 2] = BASE_SHADOW
            else:
                arr[y, x, 0], arr[y, x, 1], arr[y, x, 2] = SOLID_GRAY
                if x < int(w * 0.58) and y < int(h * 0.90):
                    lid_min_x = min(lid_min_x, x)
                    lid_max_x = max(lid_max_x, x)
                    lid_min_y = min(lid_min_y, y)
                    lid_max_y = max(lid_max_y, y)

    out = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGBA")
    if lid_max_x > lid_min_x and lid_max_y > lid_min_y:
        acx = (lid_min_x + lid_max_x) // 2 + 3
        acy = (lid_min_y + lid_max_y) // 2 + 2
    else:
        acx, acy = int(w * 0.34), int(h * 0.80)
    draw_pixel_apple_logo(out, acx, acy, color=(214, 217, 222, 255), hi=(228, 231, 236, 255))
    return out


def make_work_blink_frame(work_mac_im):
    arr = np.array(work_mac_im, dtype=np.uint8)
    h, w, _ = arr.shape
    eye_pts = []
    for y in range(int(h * 0.46), int(h * 0.61)):
        for x in range(int(w * 0.34), int(w * 0.88)):
            r, g, b, a = arr[y, x]
            if a > 200 and r < 72 and g < 78 and b < 88:
                eye_pts.append((x, y))
    if not eye_pts:
        return work_mac_im.copy()

    xs_all = sorted(p[0] for p in eye_pts)
    mid_x = (xs_all[0] + xs_all[-1]) / 2.0
    left_pts = [p for p in eye_pts if p[0] <= mid_x]
    right_pts = [p for p in eye_pts if p[0] > mid_x]

    out = work_mac_im.copy()
    d = ImageDraw.Draw(out)
    face_cream = (239, 222, 191, 255)
    lid_line = (96, 72, 48, 255)
    lid_soft = (176, 148, 118, 255)
    for grp in (left_pts, right_pts):
        if not grp:
            continue
        x0 = min(p[0] for p in grp) - 1
        x1 = max(p[0] for p in grp) + 1
        y0 = min(p[1] for p in grp) - 1
        y1 = max(p[1] for p in grp) + 1
        d.rectangle([x0, y0, x1, y1], fill=face_cream)
        by = (y0 + y1) // 2 + 1
        d.line([(x0, by), (x1, by)], fill=lid_line, width=1)
        d.line([(x0 + 1, by - 1), (x1 - 1, by - 1)], fill=lid_soft, width=1)
    return out


def build_sprout_carry(stand_im, step_idx=0):
    base = shift_sprout_top(stand_im, split_y=28, sprout_dx=(-1 if step_idx == 0 else 0), body_dy=step_idx)
    out = Image.new("RGBA", (base.width + 14, base.height + 4), (0, 0, 0, 0))
    out.alpha_composite(base, (10, 0))
    out.alpha_composite(draw_carried_macbook(), (2, base.height - 30 + step_idx))
    bbox = out.getbbox()
    return out.crop(bbox) if bbox else out


def build_sprout_sofa(blink_im, idx):
    head_sprout = blink_im.crop((0, 0, blink_im.width, 72))
    if idx in (2, 3):
        head_sprout = shift_sprout_top(head_sprout, split_y=28, sprout_dx=1, body_dy=0)

    sofa = draw_fine_sofa(92, 50)
    canvas = Image.new("RGBA", (104, 108), (0, 0, 0, 0))
    sofa_x, sofa_y = 6, 52
    canvas.alpha_composite(sofa, (sofa_x, sofa_y))

    body = Image.new("RGBA", (34, 18), (0, 0, 0, 0))
    bd = ImageDraw.Draw(body)
    bd.rounded_rectangle([0, 2, 28, 15], radius=4, fill=(65, 46, 28, 255))
    bd.rounded_rectangle([1, 3, 27, 14], radius=3, fill=(210, 208, 158, 255))
    bd.rounded_rectangle([4, 5, 18, 12], radius=2, fill=(234, 224, 186, 255))
    bd.ellipse([8, 6, 14, 11], fill=(132, 166, 52, 255))
    bd.ellipse([9, 7, 12, 10], fill=(172, 198, 74, 255))
    bd.rounded_rectangle([25, 3, 32, 8], radius=2, fill=(65, 46, 28, 255))
    bd.rectangle([26, 4, 30, 7], fill=(196, 192, 144, 255))
    bd.rounded_rectangle([25, 9, 32, 14], radius=2, fill=(65, 46, 28, 255))
    bd.rectangle([26, 10, 30, 13], fill=(196, 192, 144, 255))

    bob = 1 if idx in (1, 2) else 0
    canvas.alpha_composite(body, (46, 68 + bob))
    canvas.alpha_composite(head_sprout, (12, 10 + bob))

    arm_cap = sofa.crop((0, 18, 16, 44))
    canvas.alpha_composite(arm_cap, (sofa_x, sofa_y + 18))

    if idx in (2, 3):
        zd = ImageDraw.Draw(canvas)
        zx, zy = 72 + (idx - 2) * 2, 28 - (idx - 2) * 3
        zcol = (128, 118, 102, 215)
        zd.line([(zx, zy), (zx + 5, zy)], fill=zcol, width=1)
        zd.line([(zx + 5, zy), (zx, zy + 5)], fill=zcol, width=1)
        zd.line([(zx, zy + 5), (zx + 5, zy + 5)], fill=zcol, width=1)

    bbox = canvas.getbbox()
    return canvas.crop(bbox) if bbox else canvas


def generate_sprout_skin():
    stand_clean = extract_clean_sprite(os.path.join(BASE_DIR, "ref_stand.png"))
    work_clean = extract_clean_sprite(os.path.join(BASE_DIR, "ref_work.png"))
    blink_clean = extract_clean_sprite(os.path.join(BASE_DIR, "ref_blink.png"))

    work_apple = restyle_mac_apple_silver(work_clean)
    work_apple_blink = make_work_blink_frame(work_apple)

    cw, ch = 116, 116
    anims = {
        "stand": [
            place_on_canvas(stand_clean, cw, ch, bottom_pad=8),
            place_on_canvas(shift_sprout_top(stand_clean, 28, sprout_dx=1, body_dy=1), cw, ch, bottom_pad=8),
            place_on_canvas(shift_sprout_top(stand_clean, 28, sprout_dx=-1, body_dy=0), cw, ch, bottom_pad=8),
        ],
        "stand_blink": [place_on_canvas(blink_clean, cw, ch, bottom_pad=8)],
        "sofa": [place_on_canvas(build_sprout_sofa(blink_clean, i), cw, ch, bottom_pad=6) for i in range(4)],
        "carry": [place_on_canvas(build_sprout_carry(stand_clean, i), cw, ch, bottom_pad=8) for i in range(2)],
        "work": [
            place_on_canvas(work_apple, cw, ch, bottom_pad=8),
            place_on_canvas(shift_sprout_top(work_apple, 28, sprout_dx=1, body_dy=1), cw, ch, bottom_pad=8),
            place_on_canvas(shift_sprout_top(work_apple, 28, sprout_dx=0, body_dy=0), cw, ch, bottom_pad=8),
            place_on_canvas(shift_sprout_top(work_apple, 28, sprout_dx=-1, body_dy=1), cw, ch, bottom_pad=8),
        ],
        "work_blink": [place_on_canvas(work_apple_blink, cw, ch, bottom_pad=8)],
        "happy": [
            place_on_canvas(shift_sprout_top(blink_clean, 28, sprout_dx=1, body_dy=-1), cw, ch, bottom_pad=8),
            place_on_canvas(blink_clean, cw, ch, bottom_pad=8),
        ],
    }

    skin_dir = os.path.join(SKINS_DIR, "sprout")
    os.makedirs(skin_dir, exist_ok=True)
    for name, frames in anims.items():
        for idx, im in enumerate(frames):
            im.save(os.path.join(skin_dir, f"{name}_{idx}.png"))

    avatar = make_square_avatar(stand_clean, 64, pixel_crisp=True, pad_ratio=0.06)
    avatar.save(os.path.join(skin_dir, "avatar.png"))
    # Larger full-bleed close-up head+sprout tray icon so it looks big & crisp on Windows taskbar!
    sprout_head = stand_clean.crop((0, 0, stand_clean.width, int(stand_clean.height * 0.76)))
    tray_im = make_square_avatar(sprout_head, 64, pixel_crisp=False, pad_ratio=0.0)
    tray_im.save(os.path.join(skin_dir, "tray.png"))

    with open(os.path.join(skin_dir, "skin.json"), "w", encoding="utf-8") as f:
        json.dump({"id": "sprout", "name": "草芽", "order": 1}, f, ensure_ascii=False, indent=2)

    return stand_clean, anims


# ---------------------------------------------------------------------------
# Skin 2: 小布丁 (Hybrid Cute Fine-Chibi Golden British Shorthair Cat)
# Combines the adorable smooth chibi silhouette of v1 with real-photo 小布丁 traits:
# - Radiant warm "金灿灿" golden-honey fur gradient -> creamy ivory muzzle & chest bib
# - Cute tiny dark ear-tip tufts ("聪明毛") & soft warm-cream inner ears
# - Big round glossy eyes with emerald-green British Shorthair iris glow
# - Thick golden tail with iconic dark charcoal-black tip
# - Stylish matte-black glasses when working on the solid #9a9ea5 Apple MacBook
# ---------------------------------------------------------------------------
def draw_golden_cat_head(eyes="open", glasses=False, ear_twitch=0):
    w, h = 64, 56
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)

    OUTLINE = (70, 48, 28, 255)      # Warm espresso outline
    EAR_TIP = (42, 36, 32, 255)      # Cute dark ear-tip tufts (小聪明毛)
    EAR_OUT = (206, 152, 64, 255)    # Radiant golden ear outer
    EAR_IN = (234, 214, 198, 255)    # Soft creamy-blush inner ear fluff
    STRIPE = (164, 114, 42, 255)     # Warm golden-cinnamon forehead tabby marks
    BLUSH = (236, 166, 154, 255)     # Soft warm coral blush
    NOSE = (212, 134, 128, 255)      # Cute tiny muted pink nose
    EYE_DARK = (26, 32, 30, 255)     # Deep glossy pupil/eyeliner
    EYE_GREEN = (98, 146, 78, 255)   # Emerald-olive British Shorthair green iris!
    EYE_GREEN2 = (128, 174, 102, 255)# Bright green iris highlight
    EYE_HI = (246, 248, 244, 255)    # Crisp glossy eye sparkle
    WHISKER = (146, 118, 82, 200)    # Delicate whiskers

    # 1. Plump rounded cat ears + subtle dark ear-tip tufts
    l_dy = ear_twitch
    left_ear = [(10, 22), (11, 8 + l_dy), (15, 6 + l_dy), (24, 14)]
    right_ear = [(53, 22), (52, 8), (48, 6), (39, 14)]
    for ox, oy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
        d.line([(10 + ox, 22 + oy), (11 + ox, 8 + l_dy + oy), (15 + ox, 6 + l_dy + oy), (24 + ox, 14 + oy)], fill=OUTLINE, width=1)
        d.line([(53 + ox, 22 + oy), (52 + ox, 8 + oy), (48 + ox, 6 + oy), (39 + ox, 14 + oy)], fill=OUTLINE, width=1)
    d.polygon(left_ear, fill=EAR_OUT)
    d.polygon(right_ear, fill=EAR_OUT)
    # Creamy inner ear fluff
    d.polygon([(13, 19), (13, 11 + l_dy), (20, 15)], fill=EAR_IN)
    d.polygon([(50, 19), (50, 11), (43, 15)], fill=EAR_IN)
    # Subtle dark lynx-like ear-tip tufts (小布丁's signature!)
    d.line([(10, 7 + l_dy), (12, 6 + l_dy)], fill=EAR_TIP, width=2)
    d.point([(9, 5 + l_dy)], fill=EAR_TIP)
    d.line([(53, 7), (51, 6)], fill=EAR_TIP, width=2)
    d.point([(54, 5)], fill=EAR_TIP)

    # 2. Chubby plush round British Shorthair "包子脸" silhouette
    head_mask = Image.new("L", (w, h), 0)
    md = ImageDraw.Draw(head_mask)
    md.ellipse([7, 11, 56, 51], fill=255)
    md.ellipse([5, 22, 58, 51], fill=255)

    mask_arr = np.array(head_mask) > 128
    arr = np.array(im, dtype=np.uint8)

    for y in range(10, 53):
        for x in range(4, 60):
            if not mask_arr[y, x]:
                continue
            is_border = False
            for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                if nx < 0 or nx >= w or ny < 0 or ny >= h or not mask_arr[ny, nx]:
                    is_border = True
                    break
            if is_border:
                arr[y, x] = OUTLINE
                continue

            # Radiant sunny Golden British Shorthair fur ("金灿灿" golden-honey -> creamy white muzzle!)
            ny_pos = (y - 12.0) / 38.0
            dx_center = abs(x - 31.5) / 26.0
            muzzle_dist = math.hypot((x - 31.5) / 14.2, (y - 40.5) / 10.2)
            muzzle_blend = max(0.0, min(1.0, 1.15 - muzzle_dist))

            if ny_pos < 0.35:
                t = ny_pos / 0.35
                r = 212 + t * 24   # Rich warm apricot-gold crown -> sunny honey gold
                g = 158 + t * 34
                b = 68 + t * 28
            else:
                t = min(1.0, (ny_pos - 0.35) / 0.65)
                r = 236 + t * 10
                g = 192 + t * 26
                b = 96 + t * 56

            if dx_center > 0.72:
                edge_s = (dx_center - 0.72) / 0.28
                r -= edge_s * 22
                g -= edge_s * 24
                b -= edge_s * 20

            # Creamy ivory-white muzzle & chin
            cream_r, cream_g, cream_b = 247.0, 238.0, 214.0
            r = r * (1.0 - muzzle_blend * 0.76) + cream_r * (muzzle_blend * 0.76)
            g = g * (1.0 - muzzle_blend * 0.76) + cream_g * (muzzle_blend * 0.76)
            b = b * (1.0 - muzzle_blend * 0.76) + cream_b * (muzzle_blend * 0.76)

            # Tiny touch of gray harmony (4%) so sunny gold stays velvety & never neon
            gray = 0.299 * r + 0.587 * g + 0.114 * b
            r = r * 0.96 + gray * 0.04
            g = g * 0.96 + gray * 0.04
            b = b * 0.96 + gray * 0.04

            arr[y, x] = (int(max(0, min(255, r))), int(max(0, min(255, g))), int(max(0, min(255, b))), 255)

    im = Image.fromarray(arr, "RGBA")
    d = ImageDraw.Draw(im)

    # 3. Dainty golden tabby forehead & cheek marks
    d.rectangle([30, 14, 32, 20], fill=STRIPE)
    d.rectangle([25, 15, 27, 19], fill=STRIPE)
    d.rectangle([35, 15, 37, 19], fill=STRIPE)
    d.line([(9, 32), (13, 32)], fill=STRIPE, width=1)
    d.line([(9, 35), (12, 35)], fill=STRIPE, width=1)
    d.line([(50, 32), (54, 32)], fill=STRIPE, width=1)
    d.line([(51, 35), (54, 35)], fill=STRIPE, width=1)

    # 4. Soft warm coral blush cheeks
    d.rounded_rectangle([14, 35, 20, 38], radius=1, fill=BLUSH)
    d.rounded_rectangle([43, 35, 49, 38], radius=1, fill=BLUSH)

    # 5. Big round glossy British Shorthair emerald-green eyes!
    if eyes == "open":
        for ecx in (21, 42):
            # Dark eyeliner outer circle
            d.rounded_rectangle([ecx - 4, 26, ecx + 3, 33], radius=3, fill=EYE_DARK)
            # Emerald green iris ring inside lower/outer eye
            d.rounded_rectangle([ecx - 3, 27, ecx + 2, 32], radius=2, fill=EYE_GREEN)
            d.line([(ecx - 2, 32), (ecx + 1, 32)], fill=EYE_GREEN2, width=1)
            # Big glossy dark pupil in center
            d.rounded_rectangle([ecx - 2, 27, ecx + 1, 31], radius=1, fill=EYE_DARK)
            # Crisp glossy sparkle on upper-left
            d.rectangle([ecx - 3, 27, ecx - 2, 28], fill=EYE_HI)
    elif eyes in ("blink", "sleepy"):
        for ecx in (21, 42):
            d.line([(ecx - 3, 31), (ecx + 2, 31)], fill=(92, 66, 40, 255), width=2)
            d.line([(ecx - 2, 30), (ecx + 1, 30)], fill=(180, 146, 102, 255), width=1)
    elif eyes == "happy":
        for ecx in (21, 42):
            d.line([(ecx - 3, 31), (ecx, 28), (ecx + 2, 31)], fill=(86, 60, 34, 255), width=2)

    # 6. Tiny pink nose + cute cat 'ω' mouth
    d.rectangle([30, 35, 33, 36], fill=NOSE)
    d.point([(31, 37), (32, 37)], fill=NOSE)
    mouth_col = (94, 68, 44, 255)
    d.line([(31, 37), (31, 39)], fill=mouth_col, width=1)
    d.line([(27, 39), (29, 41), (31, 39), (33, 41), (35, 39)], fill=mouth_col, width=1)

    # 7. Fine whiskers
    d.line([(2, 34), (8, 35)], fill=WHISKER, width=1)
    d.line([(2, 38), (8, 38)], fill=WHISKER, width=1)
    d.line([(55, 35), (61, 34)], fill=WHISKER, width=1)
    d.line([(55, 38), (61, 38)], fill=WHISKER, width=1)

    # 8. Stylish matte-black glasses when working!
    if glasses:
        frame = (34, 36, 40, 255)
        lens_tint = (232, 240, 246, 64)
        lens_glint = (250, 252, 255, 140)
        overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        od = ImageDraw.Draw(overlay)
        for lx0, lx1 in ((13, 28), (35, 50)):
            od.rounded_rectangle([lx0, 24, lx1, 36], radius=3, fill=lens_tint, outline=frame, width=2)
            od.line([(lx0 + 3, 27), (lx0 + 5, 25)], fill=lens_glint, width=1)
        od.line([(28, 29), (35, 29)], fill=frame, width=2)
        od.line([(8, 28), (13, 28)], fill=frame, width=2)
        od.line([(50, 28), (55, 28)], fill=frame, width=2)
        im.alpha_composite(overlay, (0, 0))

    return im


def draw_golden_cat_body(arm_phase=0, tail_phase=0):
    w, h = 64, 34
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)

    OUTLINE = (70, 48, 28, 255)
    FUR_GOLD = (232, 188, 102, 255)   # Sunny golden body fur ("金灿灿")
    FUR_SHADE = (204, 156, 72, 255)
    TAIL_TIP = (42, 38, 34, 255)      # 小布丁's iconic dark black tail tip!
    BELLY = (246, 236, 210, 255)
    PAW_CREAM = (244, 234, 208, 255)

    # Thick fluffy golden tail with unmistakable dark charcoal-black tip!
    ty = -2 if tail_phase == 1 else (1 if tail_phase == 2 else 0)
    tail_pts = [(44, 20), (52, 18 + ty), (57, 11 + ty), (55, 6 + ty)]
    d.line(tail_pts, fill=OUTLINE, width=7, joint="curve")
    d.line(tail_pts, fill=FUR_GOLD, width=5, joint="curve")
    d.ellipse([51, 2 + ty, 59, 10 + ty], fill=OUTLINE)
    d.ellipse([52, 3 + ty, 58, 9 + ty], fill=TAIL_TIP)

    # Compact chubby sunny-golden torso
    d.rounded_rectangle([18, 2, 45, 25], radius=8, fill=OUTLINE)
    d.rounded_rectangle([19, 3, 44, 24], radius=7, fill=FUR_GOLD)
    d.ellipse([24, 6, 39, 22], fill=BELLY)

    # Little rounded arms with soft tabby tick & cream mittens
    arm_dy = -1 if arm_phase == 1 else 0
    d.rounded_rectangle([13, 6 + arm_dy, 21, 18 + arm_dy], radius=4, fill=OUTLINE)
    d.rounded_rectangle([14, 7 + arm_dy, 20, 17 + arm_dy], radius=3, fill=FUR_GOLD)
    d.line([(15, 11 + arm_dy), (19, 11 + arm_dy)], fill=FUR_SHADE, width=1)
    d.rectangle([15, 14 + arm_dy, 19, 17 + arm_dy], fill=PAW_CREAM)

    d.rounded_rectangle([42, 6 - arm_dy, 50, 18 - arm_dy], radius=4, fill=OUTLINE)
    d.rounded_rectangle([43, 7 - arm_dy, 49, 17 - arm_dy], radius=3, fill=FUR_GOLD)
    d.line([(44, 11 - arm_dy), (48, 11 - arm_dy)], fill=FUR_SHADE, width=1)
    d.rectangle([44, 14 - arm_dy, 48, 17 - arm_dy], fill=PAW_CREAM)

    # Stubby little white-mitten feet
    d.rounded_rectangle([20, 22, 29, 31], radius=3, fill=OUTLINE)
    d.rounded_rectangle([21, 23, 28, 30], radius=2, fill=PAW_CREAM)
    d.rounded_rectangle([34, 22, 43, 31], radius=3, fill=OUTLINE)
    d.rounded_rectangle([35, 23, 42, 30], radius=2, fill=PAW_CREAM)
    return im


def build_cat_standing(eyes="open", bob=0, arm_phase=0, tail_phase=0, ear_twitch=0):
    canvas = Image.new("RGBA", (80, 92), (0, 0, 0, 0))
    body = draw_golden_cat_body(arm_phase=arm_phase, tail_phase=tail_phase)
    head = draw_golden_cat_head(eyes=eyes, glasses=False, ear_twitch=ear_twitch)
    canvas.alpha_composite(body, (8, 56))
    canvas.alpha_composite(head, (8, 11 + bob))
    bbox = canvas.getbbox()
    return canvas.crop(bbox) if bbox else canvas


def build_cat_carry(step_idx=0):
    base = build_cat_standing(eyes="open", bob=step_idx, arm_phase=1, tail_phase=step_idx)
    out = Image.new("RGBA", (base.width + 14, base.height + 4), (0, 0, 0, 0))
    out.alpha_composite(base, (10, 0))
    mac = draw_carried_macbook(paw_color=(244, 234, 208, 255), paw_outline=(70, 48, 28, 255))
    out.alpha_composite(mac, (2, base.height - 29 + step_idx))
    bbox = out.getbbox()
    return out.crop(bbox) if bbox else out


def build_cat_working(eyes="open", idx=0):
    canvas = Image.new("RGBA", (92, 92), (0, 0, 0, 0))
    bob = 1 if idx in (1, 3) else 0
    body = draw_golden_cat_body(arm_phase=(idx % 2), tail_phase=(idx % 3))
    head = draw_golden_cat_head(eyes=eyes, glasses=True, ear_twitch=(1 if idx == 2 else 0))
    mac = draw_angled_macbook()

    canvas.alpha_composite(body, (20, 56))
    canvas.alpha_composite(head, (20, 10 + bob))
    canvas.alpha_composite(mac, (5, 53))

    d = ImageDraw.Draw(canvas)
    py = 73 + (idx % 2)
    d.rounded_rectangle([54, py, 63, py + 7], radius=3, fill=(70, 48, 28, 255))
    d.rounded_rectangle([55, py + 1, 62, py + 6], radius=2, fill=(244, 234, 208, 255))

    bbox = canvas.getbbox()
    return canvas.crop(bbox) if bbox else canvas


def build_cat_sofa(idx=0):
    sofa = draw_fine_sofa(92, 50)
    canvas = Image.new("RGBA", (104, 108), (0, 0, 0, 0))
    sofa_x, sofa_y = 6, 52
    canvas.alpha_composite(sofa, (sofa_x, sofa_y))

    bob = 1 if idx in (1, 2) else 0
    OUTLINE = (70, 48, 28, 255)
    FUR_GOLD = (232, 188, 102, 255)
    FUR_SHADE = (204, 156, 72, 255)
    TAIL_TIP = (42, 38, 34, 255)
    PAW_CREAM = (244, 234, 208, 255)

    body = Image.new("RGBA", (42, 24), (0, 0, 0, 0))
    bd = ImageDraw.Draw(body)
    bd.rounded_rectangle([0, 4, 34, 19], radius=7, fill=OUTLINE)
    bd.rounded_rectangle([1, 5, 33, 18], radius=6, fill=FUR_GOLD)
    bd.rounded_rectangle([4, 5, 29, 10], radius=3, fill=FUR_SHADE)
    # Dark-tipped tail curled down the cushion
    bd.line([(32, 13), (38, 14), (39, 20)], fill=OUTLINE, width=6, joint="curve")
    bd.line([(32, 13), (38, 14), (39, 20)], fill=TAIL_TIP, width=4, joint="curve")
    bd.rounded_rectangle([24, 14, 32, 20], radius=2, fill=OUTLINE)
    bd.rounded_rectangle([25, 15, 31, 19], radius=2, fill=PAW_CREAM)

    canvas.alpha_composite(body, (44, 64 + bob))

    head = draw_golden_cat_head(eyes="sleepy", glasses=False, ear_twitch=0)
    canvas.alpha_composite(head, (10, 29 + bob))

    arm_cap = sofa.crop((0, 18, 16, 44))
    canvas.alpha_composite(arm_cap, (sofa_x, sofa_y + 18))

    if idx in (2, 3):
        zd = ImageDraw.Draw(canvas)
        zx, zy = 72 + (idx - 2) * 2, 34 - (idx - 2) * 3
        zcol = (128, 118, 102, 215)
        zd.line([(zx, zy), (zx + 5, zy)], fill=zcol, width=1)
        zd.line([(zx + 5, zy), (zx, zy + 5)], fill=zcol, width=1)
        zd.line([(zx, zy + 5), (zx + 5, zy + 5)], fill=zcol, width=1)

    bbox = canvas.getbbox()
    return canvas.crop(bbox) if bbox else canvas


def generate_golden_cat_skin():
    cw, ch = 116, 116

    stand_0 = build_cat_standing("open", bob=0, arm_phase=0, tail_phase=0, ear_twitch=0)
    stand_1 = build_cat_standing("open", bob=1, arm_phase=1, tail_phase=1, ear_twitch=1)
    stand_2 = build_cat_standing("open", bob=0, arm_phase=0, tail_phase=2, ear_twitch=0)
    stand_blink = build_cat_standing("blink", bob=0, arm_phase=0, tail_phase=0, ear_twitch=0)

    happy_0 = build_cat_standing("happy", bob=-1, arm_phase=1, tail_phase=1, ear_twitch=1)
    happy_1 = build_cat_standing("blink", bob=0, arm_phase=0, tail_phase=0, ear_twitch=0)

    anims = {
        "stand": [
            place_on_canvas(stand_0, cw, ch, bottom_pad=8),
            place_on_canvas(stand_1, cw, ch, bottom_pad=8),
            place_on_canvas(stand_2, cw, ch, bottom_pad=8),
        ],
        "stand_blink": [place_on_canvas(stand_blink, cw, ch, bottom_pad=8)],
        "sofa": [place_on_canvas(build_cat_sofa(i), cw, ch, bottom_pad=6) for i in range(4)],
        "carry": [place_on_canvas(build_cat_carry(i), cw, ch, bottom_pad=8) for i in range(2)],
        "work": [place_on_canvas(build_cat_working("open", i), cw, ch, bottom_pad=8) for i in range(4)],
        "work_blink": [place_on_canvas(build_cat_working("blink", 0), cw, ch, bottom_pad=8)],
        "happy": [
            place_on_canvas(happy_0, cw, ch, bottom_pad=8),
            place_on_canvas(happy_1, cw, ch, bottom_pad=8),
        ],
    }

    skin_dir = os.path.join(SKINS_DIR, "golden_cat")
    os.makedirs(skin_dir, exist_ok=True)
    for name, frames in anims.items():
        for idx, im in enumerate(frames):
            im.save(os.path.join(skin_dir, f"{name}_{idx}.png"))

    head_icon = draw_golden_cat_head(eyes="open", glasses=False)
    avatar = make_square_avatar(head_icon, 64, pixel_crisp=False, pad_ratio=0.06)
    avatar.save(os.path.join(skin_dir, "avatar.png"))
    # Larger full-bleed close-up face tray icon (zero empty margin) for Windows taskbar!
    tray_im = make_square_avatar(head_icon, 64, pixel_crisp=False, pad_ratio=0.0)
    tray_im.save(os.path.join(skin_dir, "tray.png"))

    with open(os.path.join(skin_dir, "skin.json"), "w", encoding="utf-8") as f:
        json.dump({"id": "golden_cat", "name": "小布丁", "order": 2}, f, ensure_ascii=False, indent=2)

    return anims


# ---------------------------------------------------------------------------
# Logo & Soft Completion Chime
# ---------------------------------------------------------------------------
def write_svg_from_rgba(im, out_path):
    import base64
    import io

    sq = max(im.width, im.height)
    pad = int(round(sq * 0.12))
    side = sq + pad * 2
    canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    canvas.alpha_composite(im, ((side - im.width) // 2, (side - im.height) // 2))

    buf = io.BytesIO()
    canvas.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {side} {side}" width="256" height="256">\n'
        f'  <image width="{side}" height="{side}" style="image-rendering:pixelated" '
        f'href="data:image/png;base64,{b64}"/>\n'
        f"</svg>\n"
    )
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(svg)
    canvas.resize((256, 256), Image.NEAREST).save(os.path.join(ASSETS_DIR, "logo.png"))


def write_completion_wav(out_path):
    sample_rate = 44100
    duration = 0.62
    n_samples = int(sample_rate * duration)
    frames = bytearray()
    notes = [
        (0.00, 0.36, 349.23, 0.13),  # Soft F4
        (0.13, 0.62, 523.25, 0.14),  # Soft C5
    ]
    for i in range(n_samples):
        t = i / sample_rate
        val = 0.0
        for start, end, freq, amp in notes:
            if start <= t <= end:
                lt = t - start
                attack = 0.5 * (1.0 - math.cos(math.pi * min(1.0, lt / 0.028)))
                decay = math.exp(-lt * 6.8)
                tone = 0.92 * math.sin(2 * math.pi * freq * lt) + 0.08 * math.sin(math.pi * freq * lt)
                val += amp * attack * decay * tone
        if t > duration - 0.04:
            val *= max(0.0, (duration - t) / 0.04)
        sample = max(-32767, min(32767, int(val * 32767)))
        frames += struct.pack("<h", sample)

    with wave.open(out_path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(frames))


def save_preview(anims, out_path):
    cw, ch = 116, 116
    preview_list = [
        anims["stand"][0],
        anims["sofa"][2],
        anims["carry"][0],
        anims["work"][0],
        anims["work_blink"][0],
    ]
    strip = Image.new("RGBA", (cw * len(preview_list), ch * 2), (0, 0, 0, 0))
    strip.paste(Image.new("RGBA", (strip.width, ch), (242, 242, 240, 255)), (0, 0))
    strip.paste(Image.new("RGBA", (strip.width, ch), (38, 41, 46, 255)), (0, ch))
    for i, im in enumerate(preview_list):
        strip.alpha_composite(im, (i * cw, 0))
        strip.alpha_composite(im, (i * cw, ch))
    strip.save(out_path)


def main():
    stage_reference_sources()
    os.makedirs(DOCS_DIR, exist_ok=True)
    stand_clean, sprout_anims = generate_sprout_skin()
    cat_anims = generate_golden_cat_skin()

    write_svg_from_rgba(stand_clean, os.path.join(ASSETS_DIR, "logo.svg"))
    write_completion_wav(os.path.join(ASSETS_DIR, "complete.wav"))

    save_preview(sprout_anims, os.path.join(DOCS_DIR, "preview_sprout.png"))
    save_preview(cat_anims, os.path.join(DOCS_DIR, "preview_pudding.png"))
    print("Generated both skins (sprout + golden_cat), full-bleed tray icons, and docs previews.")


if __name__ == "__main__":
    main()
