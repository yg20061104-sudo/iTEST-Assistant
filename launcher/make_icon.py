from pathlib import Path

from PIL import Image, ImageDraw

root = Path(__file__).resolve().parents[1]
image = Image.new('RGBA', (512, 512))
draw = ImageDraw.Draw(image)
draw.rounded_rectangle((12, 12, 500, 500), 112, fill='#13263f')
draw.rounded_rectangle((112, 76, 380, 436), 48, fill='#edf5ff')
draw.rounded_rectangle((166, 145, 323, 166), 10, fill='#6384ac')
draw.rounded_rectangle((166, 198, 288, 219), 10, fill='#6384ac')
draw.ellipse((220, 233, 449, 462), fill='#2463bf', outline='#13263f', width=14)
draw.line([(277, 346), (317, 386), (389, 308)], fill='white', width=24, joint='curve')
for x, y in ((277, 346), (389, 308)):
    draw.ellipse((x - 12, y - 12, x + 12, y + 12), fill='white')
image.save(root / 'app' / 'itest.ico', sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
