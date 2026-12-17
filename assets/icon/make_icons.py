"""重新生成图标：python assets/icon/make_icons.py（需要 cairosvg）。

Render assets/icon/*.svg into icon.png (Android/window) and icon.ico (Windows)."""
import io, struct, sys
from pathlib import Path
import cairosvg

root = Path(__file__).resolve().parent
def png(svg, size):
    return cairosvg.svg2png(url=str(root / svg), output_width=size, output_height=size)

(root / 'icon.png').write_bytes(png('icon.svg', 512))
sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]
images = [png('icon-small.svg' if s <= 40 else 'icon.svg', s) for s in sizes]
header = struct.pack('<HHH', 0, 1, len(sizes))
offset = 6 + 16 * len(sizes)
entries, blobs = b'', b''
for s, data in zip(sizes, images):
    entries += struct.pack('<BBBBHHII', s % 256, s % 256, 0, 0, 1, 32, len(data), offset)
    blobs += data
    offset += len(data)
(root / 'icon.ico').write_bytes(header + entries + blobs)
print('ok', (root / 'icon.png').stat().st_size, (root / 'icon.ico').stat().st_size)
