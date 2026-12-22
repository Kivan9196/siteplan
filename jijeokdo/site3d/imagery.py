"""Compose the public WMTS layer in RAM for the current SketchUp view."""
import io
import math
import os
import sys
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from itertools import islice

from PIL import Image
from site_data import configure, vworld
from jijeokdo import aerial
from build import WEST, SOUTH, EAST, NORTH, WIDTH, HEIGHT


def paste_tiles(mosaic, tiles, read, x0, y0, workers=4):
    """Keep one batch of decoded tiles active while preserving each pixel's location."""
    pending_tiles = iter(tiles)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        pending = {pool.submit(read, coords): coords for coords in islice(pending_tiles, workers)}
        while pending:
            finished, _ = wait(pending, return_when=FIRST_COMPLETED)
            for task in finished:
                x, y = pending.pop(task)
                with task.result() as tile:
                    mosaic.paste(tile, ((x - x0) * 256, (y - y0) * 256))
                coords = next(pending_tiles, None)
                if coords is not None:
                    pending[pool.submit(read, coords)] = coords


def render():
    configure()
    zoom = 19
    while max(EAST-WEST,NORTH-SOUTH)*(1 << zoom)/(2*aerial.R0) > 24:
        zoom -= 1
    scale = (1 << zoom) / (2*aerial.R0)
    left,right = [(x+aerial.R0)*scale for x in (WEST,EAST)]
    top,bottom = [(aerial.R0-y)*scale for y in (NORTH,SOUTH)]
    x0,y0 = math.floor(left),math.floor(top)
    x1,y1 = math.ceil(right),math.ceil(bottom)
    tiles = [(x,y) for y in range(y0,y1) for x in range(x0,x1)]
    def read(coords):
        x,y = coords
        url = aerial.WMTS.format(key=vworld._key(),z=zoom,y=y,x=x)
        data = aerial._fetch_net(url,os.environ['VWORLD_DOMAIN'])
        if not data:
            raise RuntimeError(f'영상 타일 누락 {x}/{y}')
        with Image.open(io.BytesIO(data)) as im:
            if im.size != (256,256):
                raise ValueError('타일 크기 오류')
            return im.convert('RGB')
    crop = ((left-x0)*256,(top-y0)*256,(right-x0)*256,(bottom-y0)*256)
    ratio = min(1.,4096/max(crop[2]-crop[0],crop[3]-crop[1]))
    size = tuple(max(1,round((crop[i+2]-crop[i])*ratio)) for i in range(2))
    with Image.new('RGB',((x1-x0)*256,(y1-y0)*256)) as mosaic:
        paste_tiles(mosaic, tiles, read, x0, y0)
        image = mosaic.transform(size,Image.Transform.EXTENT,crop,Image.Resampling.BILINEAR)
    return image, len(tiles)

def landscape(image,folder):
    # Blend only in the display buffer. No WMTS imagery is written to disk.
    from pathlib import Path
    folder = Path(folder)
    if not (folder/'land.png').exists():
        return image
    with Image.open(folder/'land.png') as codes, Image.open(folder/'ground.png') as ground:
        mask = codes.point([210 if i in (3,4,5) else 145 if i==6 else 0 for i in range(256)])
        return Image.composite(image,ground.convert('RGB').resize(image.size,Image.Resampling.LANCZOS),
                               mask.resize(image.size,Image.Resampling.LANCZOS))


def write_frames(output, image, overview):
    import struct

    output.write(struct.pack('<II', *image.size))
    if overview is image:
        pixels = image.convert('RGBA').tobytes('raw', 'BGRA', 0, -1)
        output.write(pixels)
        output.write(pixels)
    else:
        output.write(overview.convert('RGBA').tobytes('raw', 'BGRA', 0, -1))
        output.write(image.convert('RGBA').tobytes('raw', 'BGRA', 0, -1))


if __name__ == '__main__':
    from jijeokdo import preferences
    preferences.start()
    image, _ = render()
    overview = landscape(image, os.environ['SITEPLAN_SITE_RUN'])
    write_frames(sys.stdout.buffer, image, overview)
