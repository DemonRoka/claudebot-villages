"""Activities belong to real buildings. Plans are intent; observed equipment is evidence.

This module supplies destinations to both the routine and universal work steps.
It never completes a craft, relocates an unfinished batch, or edits a building.
"""
import math
import re
import time
from pathlib import Path

import ctl
import village


def board(data, bot):
    return village.view(village.load(data), bot)


def purpose(project):
    if project.get('purpose') in ('dining', 'workshop', 'smithy', 'kilnshed', 'kitchen', 'mill'):
        return project['purpose']
    kind = project.get('kind')
    title = str(project.get('title') or project.get('name') or '').lower()
    if kind == 'shelter' and re.search('ужин|столов|трапез', title):
        return 'dining'
    return kind


def rooms(data, bot, use=None):
    view = board(data, bot)
    if view.get('kind') != 'village':
        return []
    root = Path(data) / 'claudebots'
    boxes = (ctl.read_json(str(root / 'buildings.json')) or {}).get('boxes', [])
    out = []
    for project in view.get('projects', []):
        kind = purpose(project)
        if project.get('state') != 'done' or (use and kind != use):
            continue
        building = next((b for b in boxes if b.get('village') == view['name'] and
                         b.get('plan') == project.get('plan') and project.get('plan')), None)
        if not building or len(building.get('box', [])) != 6:
            continue
        plan = ctl.read_json(str(root / str(project.get('builder')) / 'plans' / (project['plan'] + '.json'))) or {}
        if len(plan.get('origin', [])) != 3 or len(plan.get('size', [])) < 2:
            continue
        snap = ctl.read_json(str(root / 'buildings' / (str(building['id']) + '.json'))) or {}
        out.append(dict(project=project, building=building, plan=plan, snapshot=snap, use=kind,
                        name=project.get('title') or kind, id=project['id']))
    return out


def inside(room, pos, padding=0):
    b = room['building']['box']
    return (b[0]-padding <= pos[0] <= b[3]+padding and b[2]-padding <= pos[-1] <= b[5]+padding
            and (len(pos) == 2 or b[1]-2 <= pos[1] <= b[4]))


def objects(data, bot, room, match=None):
    import facilities
    import workplaces
    rows, _ = facilities.selected(data, bot)
    return [r for r in rows if inside(room, r['pos']) and
            (not match or workplaces.block_matches(r.get('block'), match)) and not r.get('stale')
            and time.time() - (r.get('seen') or 0) < 180]


def point(room, bot=0):
    """Interior floor candidate; native pathing must still prove it reachable."""
    x, y, z = room['plan']['origin']
    w, d = room['plan']['size'][:2]
    snap = room['snapshot']
    b, size = snap.get('box'), snap.get('size')
    def block(xx, yy, zz):
        if not b or not size or not (b[0] <= xx <= b[3] and b[1] <= yy <= b[4] and b[2] <= zz <= b[5]):
            return None
        i = ((yy-b[1])*size[2] + zz-b[2])*size[0] + xx-b[0]
        cells, pal = snap.get('cells', []), snap.get('palette', [])
        return pal[cells[i]] if i < len(cells) and cells[i] < len(pal) else None
    free = []
    for xx in range(x+1, x+w-1):
        for zz in range(z+1, z+d-1):
            if all(block(xx, yy, zz) in (None, 'air') or str(block(xx, yy, zz)).startswith('tallgrass') for yy in (y, y+1)):
                free.append([xx+.5, y, zz+.5])
    free.sort(key=lambda p: ((p[0]-x-w/2)**2 + (p[2]-z-d/2)**2, p))
    return free[int(bot) % min(4, len(free))] if free else None


def dining(data, bot):
    choices = []
    for room in rooms(data, bot, 'dining'):
        tables = objects(data, bot, room, 'table')
        if not tables:
            continue
        choices.append((len(tables), room, tables))
    if not choices:
        return None
    _, room, tables = max(choices, key=lambda x: (x[0], x[1]['id']))
    # One shared meeting destination; the body allocates distinct actual seats.
    o=room['plan']['origin']; w,d=room['plan']['size'][:2]
    table=min(tables,key=lambda t:(t['pos'][0]-o[0]-w/2)**2+(t['pos'][2]-o[2]-d/2)**2)
    return dict(pos=table['pos'], name=room['name'], project=room['id'], gather=True)


def meeting(ctx, leisure=False):
    found = dining(ctx.data, ctx.id) if getattr(ctx, 'data', None) else None
    fire = ctx.done('campfire')
    if found and leisure and fire:
        # The same evening occasion for all residents, with room for a change
        # of scenery. A called supper and company at its table take precedence.
        supper = ctx.done('supper')
        day = (ctx.state().get('date') or '').split(',')[0]
        called = isinstance(supper, dict) and supper.get('day') == day
        company = sum(1 for n in ctx.residents() if n != ctx.id and ctx.pos(n) and
                      str((ctx.state(n).get('bot') or {}).get('task', '')).startswith('rest') and
                      math.dist([ctx.pos(n)[0], ctx.pos(n)[-1]], [found['pos'][0], found['pos'][-1]]) <= 6)
        if not called and not company and sum(map(ord, day)) % 3 == 0:
            return dict(pos=fire, name='костёр', gather=False)
    if found:
        return found
    return dict(pos=fire, name='костёр', gather=False) if fire else None


def rest_args(place, hours):
    pos = place['pos']
    return (['rest', 'gather=true', 'pos=' + ','.join(map(str, pos)), 'hours=%g' % hours] if place.get('gather')
            else ['rest', 'x=%d' % pos[0], 'z=%d' % pos[-1], 'r=6', 'hours=%g' % hours])


def supper_place(ctx, current=None):
    # A dinner already called stays where its guests were invited.
    if current and current.get('fire'):
        return dict(pos=current['fire'], name=current.get('placeName', 'костёр'), gather=bool(current.get('gather')))
    return meeting(ctx)


def kitchen(ctx):
    for room in rooms(ctx.data, ctx.id, 'kitchen'):
        pits = objects(ctx.data, ctx.id, room, 'firepit')
        if pits:
            return pits[0]['pos']
    return ctx.done('campfire')


def activity(order):
    verb = order.get('do')
    if verb in ('smith', 'smelt'):
        return 'smithy'
    if verb in ('roast', 'meal', 'bake'):
        return 'kitchen'
    if verb == 'grind':
        return 'mill'
    if verb == 'form':
        return 'kilnshed'
    if verb == 'craft' and re.match(r'^(plank|log|debarkedlog|table|chair|toolrack|chest|crate|door|fence|ladder|supportbeam|woodbucket|barrel|sign|shelf)', str(order.get('what', ''))):
        return 'workshop'
    return None


def hints(data, bot, order, need, candidates):
    use = activity(order)
    if not use:
        return candidates
    preferred = rooms(data, bot, use)
    for room in preferred:
        for row in candidates:
            if inside(room, row['pos']):
                row['source'] = 'purpose'
    return sorted(candidates, key=lambda r: r.get('source') != 'purpose')


def work_point(data, bot, order, state):
    """Hand work travels to its room too, unless explicitly done on site.

    A remote explorer can still make an emergency tool; village work is selected
    only while the actor is in its settlement, not by the old centre radius.
    """
    if order.get('do') not in ('craft', 'form') or order.get('onsite') or order.get('workplace') is False:
        return None
    if any(k in order for k in ('pos', 'x', 'y', 'z', 'at', 'player')):
        return None
    use = activity(order)
    if not use:
        return None
    here = (state.get('bot') or {}).get('pos')
    view = board(data, bot)
    center = view.get('center')
    # Properties count as village even beyond the old circle.
    all_rooms = rooms(data, bot)
    import stocks
    coverage = next((a.get('coverage') or [] for a in stocks.census(data).get('areas', []) if a.get('key') == 'village-%s' % view.get('id')), [])
    on_property = here and any(abs(here[0]-a['x']) <= a['r'] and abs(here[-1]-a['z']) <= a['r'] for a in coverage)
    in_village = here and (on_property or any(inside(r, here, 12) for r in all_rooms) or
                         (center and math.dist([here[0], here[-1]], [center[0], center[-1]]) <= 64))
    if not in_village:
        return None
    suitable = [r for r in all_rooms if r['use'] == use]
    suitable.sort(key=lambda r: math.dist(here, r['plan']['origin']))
    for room in suitable:
        if p := point(room, bot):
            return dict(key='workAt', kind='point', pos=p, building=room['id'])
    return None


def kiln_area(ctx):
    for room in rooms(ctx.data, ctx.id, 'kilnshed'):
        x, y, z = room['plan']['origin']
        w, d = room['plan']['size'][:2]
        if min(w, d) >= 9:
            # Keep the vanilla three-block fire clearance from wooden posts.
            return [x+3, z+3, x+w-4, z+d-4]
    return None


def kiln_pos(ctx, x, z):
    for room in rooms(ctx.data, ctx.id, 'kilnshed'):
        o = room['plan']['origin']; w, d = room['plan']['size'][:2]
        if o[0]+4 <= x <= o[0]+w-5 and o[2]+4 <= z <= o[2]+d-5:
            return [x, o[1]-1, z]
    return None


def brief(data, bot):
    lines = []
    for room in rooms(data, bot):
        if room['use'] not in ('workshop', 'smithy', 'kilnshed', 'dining', 'kitchen', 'mill'):
            continue
        pos = room['plan']['origin']
        equipment = sorted({r['block'] for r in objects(data, bot, room) if r.get('kind') in ('work', 'household')})
        text = '%s (%s) %s: %s' % (room['name'], room['use'], ','.join(map(str, pos)), ', '.join(equipment) or 'оборудование не подтверждено свежим осмотром')
        if room['use'] == 'kilnshed' and min(room['plan']['size'][:2]) < 9:
            text += '; для нового огня тесно: нужен просвет от деревянных опор; лепить можно'
        lines.append(text)
    return 'Места занятий: ' + '; '.join(lines) + '. Выбирай их для работы; явное onsite=true оставляет ручной крафт на месте.' if lines else ''


def hall_requirements(ctx):
    population = len(ctx.residents())
    seats = max(8, population+3)
    # Two rows, central passage, tables and benches included in the design.
    return dict(size=[max(11, 5+2*math.ceil(seats/4)), 9], seats=seats)


def hall_issue(ctx, room):
    req = hall_requirements(ctx)
    o = room['plan']['origin']; w, d = room['plan']['size'][:2]
    center = ctx.center()
    distance = math.dist([o[0]+w/2, o[2]+d/2], center)
    tables = objects(ctx.data, ctx.id, room, 'table')
    if len(tables)*4 < req['seats'] or min(w, d) < 7:
        return 'за общим столом не хватает мест жителям и гостям'
    if distance > 18:
        return 'общее место слишком далеко от площади'
    return None


def civic_projects(ctx, rt):
    from routine import Deed
    projects = ctx.view.get('projects', [])
    halls = rooms(ctx.data, ctx.id, 'dining')
    issue = next((hall_issue(ctx, h) for h in halls if hall_issue(ctx, h)), None)
    if ctx.kind() == 'S' and (issue or not halls) and not any(p.get('growth') == 'village-dining' and p.get('state') != 'dropped' for p in projects):
        req = hall_requirements(ctx)
        def post(c):
            village.project_add(c.data, c.vid, c.id, 'shelter', 'Общая столовая у площади',
                                why=(issue or 'нужно общее место для еды') + '; две линии столов со скамьями, свободный проход, входы с площади',
                                prio=2, near=c.center(), ring='центр', size=req['size'], who=c.name(c.id),
                                purpose='dining', growth='village-dining', furnishing='dining', capacity=req['seats'], central=True)
        yield Deed('village-dining-project', 'предложить просторную столовую у площади', fn=post, quiet=True)
    if ctx.kind() == 'M' and rooms(ctx.data, ctx.id, 'kilnshed') and not kiln_area(ctx) and not any(p.get('growth') == 'safe-kilnshed' and p.get('state') != 'dropped' for p in projects):
        def post(c):
            room = rooms(c.data, c.id, 'kilnshed')[0]
            o = room['plan']['origin']
            village.project_add(c.data, c.vid, c.id, 'kilnshed', 'Безопасная площадка обжига под крышей',
                                why='старый навес тесен для огня: от печи до деревянных опор нужны четыре блока; старые партии сначала закончить',
                                prio=2, near=[o[0], o[2]], size=[9, 9], roof='clay:red', who=c.name(c.id), growth='safe-kilnshed')
        yield Deed('safe-kilnshed-project', 'заказать безопасное рабочее место обжига', fn=post, quiet=True)
