"""Trace the supplied monochrome wordmark into resolution-independent paths."""
import sys
from pathlib import Path
from collections import defaultdict
import numpy as np
from PIL import Image


def simplify(points, tolerance=0.55):
    points = np.asarray(points, dtype=float)
    if len(points) < 3:
        return points.tolist()
    delta = points[-1] - points[0]
    length = np.linalg.norm(delta)
    if length == 0:
        distances = np.linalg.norm(points - points[0], axis=1)
    else:
        distances = np.abs(delta[0] * (points[:, 1] - points[0, 1]) - delta[1] * (points[:, 0] - points[0, 0])) / length
    index = int(np.argmax(distances))
    if distances[index] <= tolerance:
        return [points[0].tolist(), points[-1].tolist()]
    return simplify(points[:index + 1], tolerance)[:-1] + simplify(points[index:], tolerance)


def trace(source, destination):
    gray = np.asarray(Image.open(source).convert('L'))
    mask = np.pad(gray < 128, 1)
    edges = defaultdict(list)
    ys, xs = np.where(mask)
    for y, x in zip(ys.tolist(), xs.tolist()):
        if not mask[y - 1, x]: edges[(x, y)].append((x + 1, y))
        if not mask[y, x + 1]: edges[(x + 1, y)].append((x + 1, y + 1))
        if not mask[y + 1, x]: edges[(x + 1, y + 1)].append((x, y + 1))
        if not mask[y, x - 1]: edges[(x, y + 1)].append((x, y))
    contours = []
    while edges:
        start = next(iter(edges))
        points = [start]
        cursor = start
        while True:
            target = edges[cursor].pop()
            if not edges[cursor]: del edges[cursor]
            points.append(target)
            cursor = target
            if cursor == start: break
        if len(points) > 25:
            mid = len(points) // 2
            contours.append(simplify(points[:mid + 1])[:-1] + simplify(points[mid:])[:-1])
    left, top = int(xs.min()), int(ys.min())
    width, height = int(xs.max() - left + 1), int(ys.max() - top + 1)
    paths = []
    for contour in contours:
        points = [(x - left, y - top) for x, y in contour]
        paths.append('M' + ' L'.join('{:g},{:g}'.format(x, y) for x, y in points) + ' Z')
    geometry = ' '.join(paths)
    destination.mkdir(parents=True, exist_ok=True)
    (destination / 'Seedom-wordmark.svg').write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %s %s" role="img" aria-label="Seedom">\n'
        '  <title>Seedom</title>\n  <path fill="#101114" fill-rule="evenodd" d="%s"/>\n</svg>\n' % (width, height, geometry), encoding='utf-8')
    (destination / 'Seedom-wordmark.path').write_text('F0 ' + geometry, encoding='utf-8')
    print('Traced %s contours; viewBox %s x %s' % (len(contours), width, height))


if __name__ == '__main__':
    trace(Path(sys.argv[1]), Path(sys.argv[2]))
