"""Export browser icons from the approved raster logo; requires Pillow."""
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / 'static'
PAPER = '#F7F5EF'
SIZES = (16, 32, 48)


def icon(mark, size, *, touch=False):
    # Render above target resolution to retain smooth curves at tab sizes.
    scale = 4
    side = size * scale
    canvas = Image.new('RGBA', (side, side), PAPER if touch else (0, 0, 0, 0))
    if not touch:
        ImageDraw.Draw(canvas).rounded_rectangle(
            (0, 0, side - 1, side - 1), radius=side * .20, fill=PAPER)
    inset = round(side * (.14 if touch else .06))
    fitted = mark.copy()
    fitted.thumbnail((side - inset * 2, side - inset * 2), Image.Resampling.LANCZOS)
    canvas.alpha_composite(fitted, ((side - fitted.width) // 2, (side - fitted.height) // 2))
    canvas = canvas.resize((size, size), Image.Resampling.LANCZOS)
    return canvas.convert('RGB') if touch else canvas


def main():
    with Image.open(STATIC / 'brain-mark.png') as source:
        mark = source.convert('RGBA')
    # The master has nearly transparent pixels outside the visible mark.
    # Ignore those when finding its bounds, without changing its shape or colors.
    bounds = mark.getchannel('A').point(lambda alpha: 255 if alpha >= 32 else 0).getbbox()
    if bounds is None:
        raise ValueError('The logo is empty')
    mark = mark.crop(bounds)
    frames = {size: icon(mark, size) for size in SIZES}
    for size in (16, 32):
        frames[size].save(STATIC / f'favicon-{size}x{size}.png', optimize=True)
    frames[48].save(STATIC / 'favicon.ico', format='ICO',
                    sizes=[(size, size) for size in SIZES],
                    append_images=[frames[16], frames[32]])
    icon(mark, 180, touch=True).save(STATIC / 'apple-touch-icon.png', optimize=True)
    print('Created favicon.ico (16/32/48), PNG icons (16/32), and apple-touch-icon.png (180).')


if __name__ == '__main__':
    main()
