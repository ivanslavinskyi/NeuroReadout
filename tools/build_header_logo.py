"""Build small lossless header logos from the unchanged approved PNG master."""
from pathlib import Path
from PIL import Image

STATIC = Path(__file__).resolve().parents[1] / 'static'


def main():
    with Image.open(STATIC / 'brain-mark.png') as source:
        mark = source.convert('RGBA')
    for size in (46, 92, 138):
        output = STATIC / f'brain-mark-{size}.webp'
        mark.resize((size, size), Image.Resampling.LANCZOS).save(
            output, format='WEBP', lossless=True, method=6)
        print(f'{output.name}: {output.stat().st_size} bytes')


if __name__ == '__main__':
    main()
