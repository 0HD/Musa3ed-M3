"""
M3 AI Assistant — OLED Screen Rendering
=========================================
Converts 1024-byte SSD1306 framebuffer to scaled PNG for dashboard mirror.
"""

import io
from PIL import Image

SCALE = 3
FG_COLOR = (0, 210, 255)
BG_COLOR = (8, 8, 20)


def render_oled_png(screen_buf):
    """Convert 1024-byte OLED framebuffer to a 384×192 PNG BytesIO."""
    img = Image.new('RGB', (128 * SCALE, 64 * SCALE), BG_COLOR)
    px = img.load()
    for pg in range(8):
        for col in range(128):
            b = screen_buf[pg * 128 + col]
            for bit in range(8):
                row = pg * 8 + bit
                c = FG_COLOR if (b >> bit) & 1 else BG_COLOR
                for sx in range(SCALE):
                    for sy in range(SCALE):
                        px[col * SCALE + sx, row * SCALE + sy] = c
    buf = io.BytesIO()
    img.save(buf, 'PNG')
    buf.seek(0)
    return buf
