"""Weed only actual farmland inside the assigned plot, using a real block scan."""
import re
import sitework

# Native BlockMatcher is a pipe-separated substring list, NOT a regex.
# re.match also anchors these literal prefixes for the planning-side check.
WEEDS = "tallgrass-|frostedtallgrass-|flower-horsetail-|fern-"


def report(message, area):
    cells = sitework.scan_cells(message)
    if cells is None:
        raise ValueError('Скан грядок не прочитан')
    weeds = []
    beds = 0
    unknown = 0
    for (x, y, z), code in cells.items():
        if not (area[0] <= x <= area[2] and area[1] <= z <= area[3]):
            continue
        if code == 'unseen-body':
            unknown += 1
        if not code.startswith('farmland-'):
            continue
        beds += 1
        above = cells.get((x, y + 1, z), 'air')
        if re.match(WEEDS, above):
            weeds.append([x, y + 1, z])
    if not beds:
        raise ValueError('Скан не подтверждает грядки: ничего не пропалывать')
    return {'beds': beds, 'weeds': sorted(weeds, key=lambda p: (p[2], p[0])), 'count': len(weeds), 'unknown': unknown}
