"""Клод on the vector road (15.10: «я отправил Клода на помощь, тот может брать весь булыжник, что есть у меня в
доме, для выстраивания участков»): the courier's errand `road_help` (courier.json, the road project's id). At the base
the stone of his tunnel goes into its crates and his bag fills with the house's cobblestone; by his road through the
translocator to the village; there he takes the nearest section of the road that wants a fill and lays it himself
(roadplan.stage_deeds: the same orders, receipts and stages as the village's crew); out of cobblestone — back for more.
15.10 19:2x (e141, the player «Клод, копай вместе с ними»): with no fill wanted he is one of the crew — the same roadplan.plan
and the same choice of who does a section (roadplan.helpers), so he digs the face or checks like them and never takes a
section one of them works; with nothing for him he waits off the road, by the village's centre, not on its cells."""
import math
import re
import time
import worklines  # noqa: E402 — the line of work a resident is at (no roles since 28.11)

FILL = re.compile(r'^(cobblestone-|soil-)')
# Out of the bag at the house: what the tunnel gave only — never his gears (the trade's money), food or tools.
UNLOAD = re.compile(r'^(stone-|rock-|gravel-|sand-|muddygravel|crackedrock-)')
LOW = 64            # this little fill left in the bag: back to the house for more
CROWD = 16          # a section with one of the village's crew this near is theirs


def active(board, pid):
    """The road Клод was sent to help with, while there is work on it (not done, not dropped). His errand holds as long
    as that, not for hours (15.10 e141: «Клод постоянно теряет принадлежность к постройке дороги» — the errand had hours,
    and his agent, seeing only «поручено: тоннель», took it off and wrote the tunnel floor instead)."""
    import village
    if not pid or isinstance(pid, bool):
        return None
    for _, v in village._places(board):
        for p in v.get('projects', []):
            if p.get('id') == pid and p.get('state') not in ('done', 'dropped') and (p.get('road') or {}).get('preparation'):
                return p
    return None


def line(board, pid, bag=()):
    """The errand in words, for «поручение» and the line of every turn: what the code does, how far the road is."""
    import village
    p = active(board, pid)
    if not p:
        return None
    r = p['road']
    prep = r.get('preparation') or {}
    n = len(r['points']) - 1
    cur = int(prep.get('cursor') or 0)
    now = time.time()
    want = [j + 1 for j, s in sorted(((int(k), s) for k, s in (prep.get('sections') or {}).items()), key=lambda js: js[0])
            if s.get('stage') == 'grade' and s.get('fill', 0) > 0 and not s.get('blocked') and s.get('waitUntil', 0) <= now
            and j < cur + 8]
    carried = sum(int(n_) for code, n_ in bag if code and FILL.match(code))
    vil = next((v.get('name') for _, v in village._places(board) if p in v.get('projects', [])), None)
    return ('помощь на дороге %d «%s»%s: код сам носит булыжник из дома на базе и засыпает низины на участках, где нужна '
            'насыпь, вместе с деревенскими (их бригада режет и проверяет); держится, пока дорога не готова; проверено %d из '
            '%d участков; насыпь ждут: %s; булыжника в сумке %d' % (
                p['id'], p.get('title') or 'дорога', ' (%s)' % vil if vil else '', cur, n,
                ', '.join(map(str, want[:6])) if want else 'сейчас никто (идёт обмер или режут соседи)', carried))


def crew_ctx(ctx, p):
    """The courier's look as one of the road's village sees it: that village's board and residents (his own place is
    the base — 15.10 his look had the base's residents, so «a section with the crew near» never found the crew)."""
    import copy
    import village
    board = village.load(ctx.data)
    vid = next((v['id'] for v in board.get('villages') or [] if any(q.get('id') == p['id'] for q in v.get('projects') or [])),
               None)
    c = copy.copy(ctx)
    c.view = village.view(board, place=vid)
    c.members = dict(c.view['members'])
    return c


def _crew_near(ctx, a, me):
    import roadplan
    for k, m in ctx.members.items():
        bid = int(k)
        if bid == me or worklines.ctx_line(ctx, bid) not in roadplan.CREW_LINES:
            continue
        try:
            pos = ctx.pos(bid)
        except TypeError:
            pos = None
        if pos and math.dist([pos[0], pos[-1]], a) <= CROWD:
            return True
    return False


def _free(ctx):
    import efficiency
    body = ctx.body() or {}
    cap = (efficiency.capacity(body) or {}).get('cap') or 16
    return cap - len(body.get('bag') or [])


def plan(rt, ctx, cfg):
    import excavation
    import roadplan
    import roadwork as rw
    import village
    pid = cfg.get('road_help')
    p = rw.current(ctx.data, pid) if pid else None
    r = (p or {}).get('road') or {}
    prep = r.get('preparation') or {}
    if not prep or prep.get('phase') != 'clear':
        rt.notice('road-help-done', 'Дорога %s: работы для насыпи нет (готова или не начата) — поручение дорога можно снять.' % pid)
        return
    pos = ctx.pos()
    side = 'base' if math.dist(pos, cfg['base']) < cfg.get('radius', 180) else \
        'village' if math.dist(pos, cfg['village']) < 400 else None
    state = rt.memory()
    # A crossing begun before (towards the base from the plateau, then moved home by unstuck): its side is reached.
    went = (state.get('route') or {}).get('direction')
    if (went == 'inbound' and side == 'base') or (went == 'outbound' and side == 'village'):
        state.pop('route', None)
    if state.get('route'):
        d = rt.route(ctx, cfg, state['route']['direction'])
        if d:
            yield d
        return
    if ctx.count(r'^(pickledvegetable|redmeat|bread|vegetable-|meal|pemmican)') and (ctx.body() or {}).get('sat', 0) < 500:
        yield rt.action('courier-eat', 'перекусить', {'do': 'eat'})
        return
    carried = ctx.count(FILL.pattern)
    now = time.time()
    if side == 'base':
        # At the house: the tunnel's stone into its crates, a shovel, the bag full of cobblestone — then out.
        if not ctx.has('shovel'):
            code, at = _stored(ctx, r'^shovel-')
            if code:
                yield rt.action('road-help-shovel', 'взять лопату для дороги', {'do': 'take', 'what': '=' + code, 'n': 1, 'pos': at})
                return
        for code, _n in ctx.bag():
            if code and UNLOAD.match(code):
                yield rt.action('road-help-unload-' + code, 'разгрузить сумку перед дорогой: ' + code,
                                {'do': 'store', 'what': '=' + code, 'n': ctx.count('^' + re.escape(code) + '$')})
                return
        room = _free(ctx) - 1
        if room > 0:
            code, at = excavation.found_at(ctx, r'^cobblestone-')
            if code:
                yield rt.action('road-help-cobble', 'взять булыжник из дома на насыпь дороги',
                                {'do': 'take', 'what': '=' + code, 'n': room * 64, 'pos': at})
                return
        if carried:
            d = rt.route(ctx, cfg, 'outbound')
            if d:
                yield d
            return
        rt.notice('road-help-empty', 'В доме больше нет булыжника для дороги %s.' % pid)
        return
    n = len(r['points']) - 1
    crew = crew_ctx(ctx, p)
    wanting = [(j, s) for j, s in roadplan.open_sections(prep, n, 3)
               if s.get('stage') == 'grade' and s.get('fill', 0) > 0 and not s.get('blocked') and s.get('waitUntil', 0) <= now
               and j < prep['cursor'] + roadplan.VECTOR_WINDOW
               and not (roadplan.deep(s) and not roadplan.face(prep, j))]      # (a deep one only as the face: e142)
    if carried and wanting:
        # A dip wants fill and he carries it: the nearest such section none of the crew is at.
        free = [(j, s) for j, s in wanting if not _crew_near(crew, r['points'][j], ctx.id)]
        if free:
            j, sec = min(free, key=lambda js: (math.dist([pos[0], pos[-1]], r['points'][js[0]]), js[0]))
            yield from roadplan.stage_deeds(crew, rt, p, j, sec, 'grade')
            return
    if _free(ctx) >= 3:
        # One of the crew: whatever roadplan gives him (the face, a check, a survey), by the same rule as theirs.
        deeds = list(roadplan.plan(crew, rt))
        if deeds:
            yield deeds[0]
            return
    elif any(UNLOAD.match(code or '') for code, _n in ctx.bag()):
        # The bag full of what the cut brought up and no dip to lay it in: to the house to unload.
        d = rt.route(ctx, cfg, 'inbound')
        if d:
            yield d
        return
    if carried < LOW and any(s.get('fill', 0) > 0 and s.get('stage') not in ('clear', 'check')
                             for j, s in roadplan.open_sections(prep, n, 3)):
        # Out of fill while dips are still to be laid: home for the house's cobblestone.
        d = rt.route(ctx, cfg, 'inbound')
        if d:
            yield d
        return
    # Nothing for him now: off the road, by the village's centre — not standing on a cell the crew cuts (e141).
    centre = (crew.view or {}).get('center')
    if centre and math.dist([pos[0], pos[-1]], centre) > 10:
        # (travel, not a goto: from the far end of the road the plain walk found «no path» to the village, 15.10 20:30)
        from routine import Deed
        yield Deed('road-help-wait-off', 'отойти с трассы к центру деревни и подождать работы на дороге',
                   ['travel', '%d,%d' % (centre[0] + 3, centre[1] + 3)])
        return
    rt.notice('road-help-wait', 'Дорога %s: сейчас работы мне нет (забой и проверки заняты бригадой, насыпь не нужна) — '
              'жду у центра деревни.' % pid)


def _stored(ctx, rx):
    """(code, pos) of a thing in any store of the base, the walls and racks too (a shovel hangs on the wall)."""
    import stocks
    a = stocks.area(ctx.data, 'base') or {}
    best = None
    for st in a.get('stores') or []:
        for code, n in (st.get('items') or {}).items():
            code = str(code).split(':')[-1]
            if re.search(rx, code) and int(n or 0) > 0 and (best is None or int(n) > best[0]):
                best = (int(n), code, st['pos'][:3])
    return (best[1], best[2]) if best else (None, None)
