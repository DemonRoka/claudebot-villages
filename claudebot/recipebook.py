"""Russian names over the server's real grid recipes; lookup never issues orders."""
import fnmatch
import math
import os
from pathlib import Path
import re

import jsonio
import workgraph

ASSETS = Path(os.environ.get('APPDATA', '')) / 'Vintagestory' / 'assets'
# Other kinds of the catalogue than the grid (WorkRecipeCatalog.cs), as the reference names them, and the mod's order.
PROCESS = {
    'cast': ('отливка: самородки в тигле на костре, в форму', 'smelt metal={metal} mold={mold} take=true'),
    'kiln': ('обжиг в ямной печи', 'kiln what=={src}, потом kiln take=true'),
    'clayform': ('лепка из глины', 'form what={code} qty={q}'),
    'knap': ('колка камня', 'knap what={code} stone={src}'),
    'cook': ('жарка на костре', 'roast what=={src}'),
    'calcine': ('прокалка на костре с углём (дрова не дают жара)', 'roast what=={src}'),
    'grind': ('помол на жерновах', 'grind what=={src}'),
    'dough': ('тесто: мука и литр воды', 'dough what=={src}'),
    'bake': ('выпечка в глиняной печи', 'bake what=={src}'),
}
from production import NAMES as PRODUCTION_NAMES
PROCESS.update({kind:(name,'дело получить {code}') for kind,name in PRODUCTION_NAMES.items()})
# Made where they stand, not in a grid or on an anvil (15.10: «особые интерактивные рецепты типа соединения
# наковальни»): the mod's order does the game's steps (AnvilWork.cs).
WORLD = {'anvil-%s' % m: ('Рецепт: {label} — сборка на месте (сварка двух половин), не сетка и не ковка. Половинки куются: smith '
                          'what=ingot-%s recipe=anvilpart-base-%s и recipe=anvilpart-top-%s (по 5 слитков). Сварка: основание '
                          'раскалить в горне до 800 °C и выше, поставить на место, посыпать бурой (powder-borax, 1), сверху '
                          'раскалённый верх, 12 ударов молотом, пока оба горячие. Верх греется около минуты, пока основание ждёт: '
                          'нужен горн с мехами (основание выше ~950 °C) или второй горн рядом. Приказ: weldanvil metal=%s '
                          '[at=x,y,z — место наковальни, рядом с горном] [forge= горн основания] [forge2= горн верха].'
                          % (m, m, m, m)) for m in ('iron', 'meteoriciron', 'steel')}
_cache = {}
# Colloquial descriptions of the same item; recipes/quantities still come from the server.
ALIASES = {'куриное гнездо': 'henbox', 'гнездо для кур': 'henbox',
           'гнездо для курятника': 'henbox', 'гнездо для курицы': 'henbox',
           # (19.10 e304: the player asked Михаил for «4 больших сундука» — the game's trunk, «Деревянный сундук» in the
           # Russian names, two chests side by side)
           'ларь': 'trunk-east', 'большой сундук': 'trunk-east', 'сундук-ларь': 'trunk-east', 'деревянный ларь': 'trunk-east',
           'двойной сундук': 'trunk-east', 'trunk': 'trunk-east',
           # (14.11 «Проба»: «обжечь кремень» for fire clay — the game says «кусок обожжённого кремня», and «обожжённый
           # кремень» found the powder ground of it)
           'обожженный кремень': 'calcined-flint', 'обожженного кремня': 'calcined-flint', 'прокаленный кремень': 'calcined-flint',
           'жженый кремень': 'calcined-flint',
           # (18.11 «Проба» e212: «хочу плетень» — «несколько вещей: калитка, забор»; плетень — сам забор, калитка — отдельно)
           'плетень': 'wattle-sticks-ew-free', 'плетни': 'wattle-sticks-ew-free'}
ENDINGS = sorted(('ого', 'его', 'ому', 'ему', 'ыми', 'ими', 'ами', 'ями', 'ая', 'яя',
                  'ое', 'ее', 'ые', 'ие', 'ый', 'ий', 'ой', 'ую', 'юю', 'ых', 'их',
                  'ов', 'ев', 'ам', 'ям', 'ах', 'ях', 'ом', 'ем', 'а', 'я', 'ы', 'и',
                  'о', 'е', 'у', 'ю', 'ь'), key=len, reverse=True)
# Stems that name the same thing as the game's Russian names do (20.10 e404: Вышата asked the book for «головка медная на
# щуп» and «форма щупа» — «не найдено»: the game calls the prospecting pick «геологический молоток», its head «головка …
# из меди», and the pickaxe's «оголовье»).
SYNONYMS = {'щуп': ('геологическ', 'молотк'), 'молоток': ('молотк',), 'медн': ('мед',), 'железн': ('желез',),
            'бронзов': ('бронз',), 'оголовь': ('головк',)}
STOP = ('из', 'в', 'и', 'для', 'с', 'со', 'на', 'под', 'к', 'от', 'по')
MOLD = re.compile(r'^toolmold-([a-z]+)-(raw|fired)-([a-z-]+)$')
# Loose ground the world lays down and no recipe makes (21.11 «Проба» e263: «хочу песок из глинистого сланца ×16» — the game's name
# «Песок из глинистого сланца» says on which rock the sand lies, and the residents read it as «sand made of shale»; the book
# answered «несколько вещей: Песок из глинистого сланца, Песок из глинистого сланца, …» (the panning's stages sand-shale-1…7 under
# one name) and «рецепта нет» — no way to get it named). Such a thing is answered with the ways to find and dig it.
STAGE = re.compile(r'^(sand|gravel)-[a-z]+-\d$')           # panning's stages of the same block (sand-shale-3)
NATURAL_CODE = re.compile(r'^(sand|gravel)-[a-z]+(?:-\d)?$')
NATURAL_RU = {'sand': 'Песок', 'gravel': 'Гравий'}
NATURAL_TEXT = {
    'sand': ('{label}: природный блок — рецепта нет, из камня его не делают (дробления камня в песок в игре нет; «из сланца», '
             '«из андезита» в названии — на какой породе песок залёг, а не из чего он сделан). Рецептам (раствор, булыжник, '
             'обмазка, кирпичи) годится любой песок sand-*: бери тот, что нашёл. Где взять: `где песок` — найти (`around`, '
             'строка «sand:»); `digup sand- n=<сколько> r=48` — накопать лопатой (само найдёт и дойдёт); вокруг нет — '
             '`поход <сторона> \'песок\'` или `scout x,z`; у воды можно намыть лотком: `pan what=sand`.'),
    'gravel': ('{label}: природный блок — рецепта нет, из камня его не делают («из …» в названии — на какой породе гравий '
               'залёг). Рецептам годится любой гравий gravel-*. Где взять: `где гравий` — найти; `digup gravel- n=<сколько> '
               'r=48` — накопать лопатой; вокруг нет — `поход <сторона> \'гравий\'`; у воды можно намыть лотком: '
               '`pan what=gravel`.')}


class Natural(ValueError):
    """The word names loose ground of every rock (песок, гравий): no single thing, no recipe — the ways to dig it (words)."""


def natural_words(code, label=None):
    """How to get a loose ground block of the world (sand-<rock>, gravel-<rock>), in words; None for any other code."""
    m = NATURAL_CODE.match(str(code or ''))
    if not m:
        return None
    return NATURAL_TEXT[m.group(1)].format(label=label or NATURAL_RU[m.group(1)])


def collapse(codes):
    """The panning's stages of a block (sand-shale-1…7) are no other things than the block itself: dropped while it is there."""
    base = [c for c in codes if not STAGE.match(c)]
    return base or list(codes)


PLAIN_CRATE = {'ящик', 'ящики', 'crate', 'crates', 'ящик для склада', 'ящик под склад'}
CRATE_WORD = ('«ящик» — это два разных предмета: ящик для склада (crate) и ловушка из ящика (trapcrate-wood, нужны бронзовые '
              'гвозди). Склад-ящик в каталоге рецептов не записан, его делает навык: craft what=crate n=1 (16 досок одной породы '
              'и пила; доски — craft what=plank-<порода> из брёвен), ставят — `хранилище ящик` (само найдёт свободную клетку у склада). Ловушку просят '
              'полным именем: trapcrate-wood.')


def normal(text):
    return ' '.join(re.findall(r'[a-zа-я0-9]+', str(text).casefold().replace('ё', 'е')))


def tokens(text):
    """Small, conservative inflection matcher, not a translator or fuzzy recipe guess."""
    result = set()
    for word in normal(text).split():
        if word in STOP:
            continue
        if re.fullmatch('[а-я]+', word):
            word = next((word[:-len(e)] for e in ENDINGS
                         if word.endswith(e) and len(word) - len(e) >= 3), word)
        result.update(SYNONYMS.get(word, (word,)))
    return result


class Index:
    def __init__(self, recipes, translations, fallback=None):
        self.recipes = recipes
        self.outputs = {}
        codes = set()
        for recipe in recipes:
            self.outputs.setdefault(recipe['output'], []).append(recipe)
            codes.add(recipe['output'])
            for need in recipe['needs']:
                codes.update(need['options'])
        self.translated = bool(translations)
        names = {k: v for k, v in translations.items()
                 if k.startswith(('item-', 'block-')) and isinstance(v, str) and '{' not in v}
        patterns = sorted((k for k in names if '*' in k or '?' in k),
                          key=lambda k: (-len(k.replace('*', '').replace('?', '')), k))
        fallback = {k: v for k, v in (fallback or {}).items()
                    if k.startswith(('item-', 'block-')) and isinstance(v, str) and '{' not in v}
        fallback_patterns = sorted((k for k in fallback if '*' in k or '?' in k), key=lambda k: (-len(k), k))
        self.names = {}
        for code in sorted(codes):
            # Decorated vessels use BlockLiquidContainer's "normal" name prefix.
            keys = ('item-' + code, 'block-' + code, 'block-normal-' + code)
            if code == 'clothes-upperbody-rawhidemantle':
                keys += ('item-clothes-upperbodyover-rawhidemantle',)
            title = next((names[k] for k in keys if k in names), None)
            if not title:
                title = next((names[p] for p in patterns if any(fnmatch.fnmatchcase(k, p) for k in keys)), None)
            if not title:
                title = next((fallback[k] for k in keys if k in fallback), None)
            if not title:
                title = next((fallback[p] for p in fallback_patterns if any(fnmatch.fnmatchcase(k, p) for k in keys)), code)
            self.names[code] = title
        if 'pie-perfect' in self.outputs:
            self.names['pie-perfect']='Пирог · любая начинка'
        for code in self.names:
            if not code.startswith('pie-perfect~'):continue
            filling=code.split('~',1)[1]
            category=('мясной' if filling.startswith(('redmeat-','poultry-','bushmeat-')) else
                      'рыбной' if filling.startswith('fish-') else 'фруктовой' if filling.startswith('fruit-') else
                      'сырной' if filling.startswith('cheese-') else 'овощной')
            self.names[code]='Пирог с '+category+' начинкой · '+self.names.get(filling,filling)
        self.normal_names = {code: normal(name) for code, name in self.names.items()}
        self.words = {code: tokens(name) for code, name in self.names.items()}

    def label(self, code):
        title = self.names.get(code, code)
        return '%s [%s]' % (title, code) if title != code else code

    def matches(self, query):
        q = str(query).strip().casefold()
        if q.startswith('game:'):
            q = q[5:]
        if q in self.names:
            return [q]
        alias = ALIASES.get(normal(q))
        if alias in self.outputs:
            return [alias]
        # 17.10 e139: Михаил asked the book for «скрепление частей наковальни» and got «не найдено» — the act, not the
        # item's name. Joining the halves means the welded anvil of the metal named (iron if none).
        nq = normal(q)
        if 'наковальн' in nq and re.search(r'свар|скреп|соедин|собр|сбор', nq):
            metal = 'steel' if 'стал' in nq else 'meteoriciron' if 'метеорит' in nq else 'iron'
            return ['anvil-' + metal]
        words = tokens(q)
        # Parts of a code, in any order, with wildcards or spaces between (e404: «toolmold prospectingpick»,
        # «toolmold-raw-prospectingpick», «toolmold-*-fired-pickaxe»): every part one of the code's own.
        parts = set(p for p in re.split(r'[\s*-]+', q) if p) if re.fullmatch(r'[a-z0-9_* -]+', q) else set()
        # Recipes are the search domain. Non-crafted ingredients are a fallback,
        # so placed/filled states with the same label do not hide the craftable item.
        # dict.fromkeys: a WORLD item may also be in the catalogue (anvil-iron, kind weld) — listed twice, never resolved.
        for codes in (list(dict.fromkeys(list(self.outputs) + [c for c in WORLD if c in self.names])), self.names):
            # Singular/plural may name different objects: plank-oak vs planks-oak-ud.
            # Keep both, rather than silently crafting the building block.
            exact = [c for c in codes if normal(q) == self.normal_names[c] or
                     (words and words == self.words[c])]
            if exact:
                return collapse(sorted(exact))
            found = [c for c in codes if (words and words <= self.words[c]) or
                     (re.fullmatch('[a-z0-9_-]+', q) and q in c) or (len(parts) > 1 and parts <= set(c.split('-')))]
            if found:
                return collapse(sorted(found, key=lambda c: (self.normal_names[c], c)))
        return []

    def mold_tool(self, found):
        """The thing all these codes are clay molds of (toolmold-<clay>-<raw|fired>-<tool>: prospectingpick,
        blade-falx), or None."""
        tools = {m.group(3) for m in (MOLD.match(c) for c in found) if m}
        return next(iter(tools)) if found and len(tools) == 1 and all(MOLD.match(c) for c in found) else None

    def mold_path(self, tool, head=None):
        """The way to a cast head through its own clay mold, step by step: formed, fired, poured, hafted (20.10 e404: the
        book showed the head forged on an anvil only, and Вышата poured the prospecting pick's copper into the pickaxe's
        mold). With `head` (a head asked about) its steps only; else the mold's whole answer."""
        raw = next((c for c in ('toolmold-red-raw-' + tool, 'toolmold-blue-raw-' + tool, 'toolmold-fire-raw-' + tool)
                    if c in self.outputs), None)
        form = next((r for r in self.outputs.get(raw, []) if workgraph.kind(r) == 'clayform'), None) if raw else None
        fired = next((r['output'] for r in self.recipes if workgraph.kind(r) == 'kiln' and raw in r['needs'][0]['options']),
                     None) if raw else None
        casts = [r for r in self.recipes if workgraph.kind(r) == 'cast'
                 and any(o.startswith('toolmold-') and o.endswith('-fired-' + tool) for q in r['needs'] for o in q['options'])]
        cast = next((r for r in casts if r['output'] == head), None) or \
            next((r for r in casts if r['output'].endswith('-copper')), None) or (casts[0] if casts else None)
        if not raw or not cast:
            return None
        made = next((r['output'] for r in self.recipes if workgraph.kind(r) == 'grid'
                     and any(cast['output'] in q['options'] for q in r['needs'])), None)
        metal = cast.get('metal') or cast['output'].rsplit('-', 1)[-1]
        units = next((q['n'] for q in cast['needs'] if not any('mold' in o or 'crucible' in o for o in q['options'])
                      and not q.get('tool')), 20)
        lines = [] if head else ['Форма для отливки: %s. Путь к %s:' % (self.label(raw), self.label(cast['output']))]
        lines += [
            '1) лепка из глины: form what=%s clay=red (около %d глины; синяя тоже: clay=blue; огнеупорную берегут на '
            'огнеупорные кирпичи и печь) → %s;'
            % (tool, form['needs'][0]['n'] if form else 14, raw),
            '2) обжиг в ямной печи: kiln what==%s, потом kiln take=true (на печь 10 сухой травы, 8 палок, 4 топлива) → %s;'
            % (raw, fired or 'toolmold-<цвет>-fired-' + tool),
            '3) отливка у костра: smelt metal=%s mold=toolmold-*-fired-%s take=true — %g самородков в тигле, уголь, клещи в '
            'левой руке → %s;' % (metal, tool, units, self.label(cast['output']))]
        if made:
            lines.append('4) насадка: craft what=%s — головка и палка → %s.' % (made, self.label(made)))
        lines.append('Головку льют только в её форму: форма другого вида (кирки, топора) даст другую головку. Обожжённая '
                     'форма после отливки цела и годится снова.')
        return '\n'.join(lines)

    def natural_of(self, found):
        """The words for several codes that are one loose ground of different rocks (every sand: «песок»), else None."""
        kinds = {m.group(1) for m in (NATURAL_CODE.match(c) for c in found) if m}
        if len(kinds) == 1 and all(NATURAL_CODE.match(c) for c in found):
            kind = kinds.pop()
            return natural_words(found[0], NATURAL_RU[kind] + ' (любой: ' + ', '.join(
                self.names.get(c, c).split(' из ', 1)[-1] for c in found[:3]) + '…)')
        return None

    def choices(self, found):
        lines = ['Найдено несколько предметов; уточни название или выбери точный код:']
        lines += ['- ' + self.label(c) for c in found[:12]]
        if len(found) > 12:
            lines.append('Ещё %d вариантов; добавь материал или часть названия.' % (len(found) - 12))
        return '\n'.join(lines)

    def resolve(self, query, allow_code=False):
        if not str(query).strip():
            raise ValueError('Укажи вещь: рецепт гнездо или дело расчёт what="дубовые доски" n=12.')
        if not allow_code and normal(str(query)) in PLAIN_CRATE and 'crate' not in self.outputs:
            # 13.11 «Проба» e47: «хочу ящик» found the one thing with «ящик» in its name — the trap crate (trapcrate-wood: four
            # bismuth-bronze nails, a charcoal pit for them) — and Василиса set a bronze chain going for a store crate.
            raise ValueError(CRATE_WORD)
        found = self.matches(query)
        if len(found) == 1:
            return found[0]
        if found:
            said = self.natural_of(found)
            if said:
                raise Natural(said)
            raise ValueError(self.choices(found))
        q = str(query).strip().casefold()
        q = q[5:] if q.startswith('game:') else q
        # Keep exact custom codes accepted by work orders before name lookup existed.
        if allow_code and re.fullmatch('[a-z][a-z0-9_-]*', q):
            return q
        if not self.translated and re.search('[а-яё]', q):
            raise ValueError('Русская локализация игры недоступна; поиск по коду работает.')
        raise ValueError('«%s» не найдено в каталоге (сетка, ковка, бочка, работа на земле). Попробуй часть игрового '
                         'названия. Плавка в формы, обжиг, готовка — свои умения; это не означает, что вещь нельзя '
                         'изготовить.' % query)

    @staticmethod
    def merged(recipes):
        """Grid variants that differ only in which kind fills a slot, as one (18.10 e260: the game makes small bellows 140
        recipes — 10 metals × 14 woods — the book listed the first 6, all of aged planks, and Михаил asked for «древние
        доски», while any plank does). Alternatives of a slot go cheapest first: copper before bronze before iron,
        ordinary before aged."""
        rows, keys = [], {}
        for recipe in recipes:
            if workgraph.kind(recipe) != 'grid':
                rows.append(recipe)
                continue
            key = (recipe['quantity'], tuple((q['n'], bool(q.get('tool')), q.get('wear', 0)) for q in recipe['needs']))
            if key not in keys:
                keys[key] = dict(recipe, needs=[dict(q, options=list(q['options'])) for q in recipe['needs']], kinds=1)
                rows.append(keys[key])
                continue
            row = keys[key]
            row['kinds'] += 1
            for q, other in zip(row['needs'], recipe['needs']):
                q['options'] += [c for c in other['options'] if c not in q['options']]
        for row in rows:
            if row.get('kinds', 1) > 1:
                for q in row['needs']:
                    q['options'].sort(key=lambda c: (workgraph.metal_rank(c), workgraph.raw_cost(c),
                                                     any(p.endswith('aged') or p.startswith('rotten') for p in c.split('-'))))
        return rows

    def options(self, codes):
        text = ' / '.join(self.label(c) for c in codes[:4])
        return text + (' / ещё %d вариантов' % (len(codes) - 4) if len(codes) > 4 else '')

    def describe(self, query, n=1):
        if not 1 <= n <= 256:
            raise ValueError('Количество n=1..256.')
        found = self.matches(query)
        tool = self.mold_tool(found)
        path = self.mold_path(tool) if tool else None
        if path:
            return path                 # a clay mold (one, or its colours and states): its way from clay to the hafted tool
        if len(found) > 1:
            return self.natural_of(found) or self.choices(found)
        code = self.resolve(query)
        if code in WORLD:
            return WORLD[code].format(label=self.label(code))
        if code.startswith('nugget-') and not self.outputs.get(code):
            # 15.10 e130 Добрыня: «руду пока не дроблю, для этого у меня нет умения» — the grid recipe takes the hammer by its
            # tag, and its yield is counted in code (ItemNugget.OnCreatedByCrafting): not in the catalogue.
            ore = code[len('nugget-'):]
            # (n counts the nuggets made, not the chunks: CraftSkill; e401 — the chunks lie in the stores too)
            return ('Рецепт: %s — дробление руды в сетке: кусок руды ore-<poor|medium|rich|bountiful>-%s-<порода> и молот '
                    '(не тратится, изнашивается) → самородки по содержанию металла в куске (единицы металла / 5: у меди '
                    'бедный 3, средний 4, богатый 5, очень богатый 7). Приказ: craft what=%s n=<сколько самородков> — молот '
                    'и руда в сумке; без n дробит все куски, пока самородкам есть место. Кусков нет в сумке — возьми со '
                    'склада: «склады руда» покажет сундук, потом take what=ore-rich-%s-… pos=….' % (self.label(code), ore, code, ore))
        recipes = self.merged(self.outputs.get(code, []))
        if not recipes and natural_words(code):
            return natural_words(code, self.label(code))
        if not recipes:
            return (self.label(code) + ': в каталоге есть как материал, но рецепта сеточного крафта нет, как нет и ковки, бочки '
                    'или работы на земле, которые его дают. Проверь запасы или соответствующее умение добычи/производства.')
        lines = ['Рецепт: %s. Нужно %d. Справка; работа не запущена.' % (self.label(code), n)]
        for i, recipe in enumerate(recipes[:6], 1):
            kind = workgraph.kind(recipe)
            batches = math.ceil(n / recipe['quantity'])
            made = batches * recipe['quantity']
            if kind == 'smith':
                ingot = recipe['needs'][0]
                # n= the pieces in a row (24.11 e290: the forge heats up to 4 ingots at once — the order with n does that)
                lines.append('Вариант %d — ковка на наковальне (горн, молот, клещи): из %s ×%d → %d шт.; %d ковок дадут %d. '
                             'Приказ: smith what=%s recipe=%s%s' % (i, self.options(ingot['options']), ingot['n'], recipe['quantity'],
                                                                 batches, made, ingot['options'][0], recipe.get('recipe') or code,
                                                                 ' n=%d (в горн по 4 слитка за раз)' % batches if batches > 1 else ''))
                continue
            if kind == 'ground':
                src = recipe['needs'][0]['options']
                lines.append('Вариант %d — на земле: положить %s и обработать (%s, %g с) → %d шт. Приказ: groundwork what==%s'
                             % (i, self.options(src), {'knife': 'нож'}.get(recipe.get('tool'), recipe.get('tool') or 'руками'),
                                recipe.get('seconds') or 0, recipe['quantity'], src[0]))
                continue
            if kind == 'barrel':
                hours = float(recipe.get('sealHours') or 0)
                unit = ' л' if recipe.get('liquid') else ' шт.'
                lines.append('Вариант %d — бочка, %s: выход %g%s за замес.' % (
                    i, 'запечатать на %g игровых ч' % hours if hours else 'смешивается сразу', recipe['quantity'], unit))
                for need in recipe['needs']:
                    if need.get('litres'):
                        lines.append('  Раствор в бочке: %s %g л на замес%s' % (self.options(need['options']), need['n'],
                                     '' if need.get('exact') else ' (расходуется %g л, остаток остаётся)' % need.get('consume', need['n'])))
                    else:
                        lines.append('  Положить: %s ×%d на замес' % (self.options(need['options']), need['n']))
                continue
            if kind in PROCESS:
                head, order = PROCESS[kind]
                lines.append('Вариант %d — %s: выход %g за раз; %d раз(а) дадут %g. Приказ: %s' % (
                    i, head, recipe['quantity'], batches, made, order.format(code=code, src=recipe['needs'][0]['options'][0],
                                                                         metal=recipe.get('metal', ''), mold=recipe.get('mold', ''), q=recipe['quantity'])))
                if kind == 'kiln':
                    lines.append('  В одну печь — до %d шт. (трава, палки и топливо — на печь целиком).' % recipe.get('cap', 1))
                for need in workgraph.group_needs(recipe, batches):
                    lines.append('  %s: %s ×%g' % ('Инструмент' if need['tool'] else 'Материал', self.options(need['options']), need['n']))
                continue
            lines.append('Вариант %d: выход %d за один крафт; %d крафт(а) дадут %d.' %
                         (i, recipe['quantity'], batches, made))
            for need in workgraph.group_needs(recipe, batches):
                kind = 'Инструмент' if need['tool'] else 'Материал'
                lines.append('  %s: %s ×%d%s' % (kind, self.options(need['options']), need['n'],
                             ' (износ %d)' % need['wear'] if need['tool'] else ''))
            if recipe.get('kinds', 1) > 1:
                lines.append('  Где через «/» — подойдёт любой вид из списка (первым — самый дешёвый), но в одном крафте '
                             'все такие ячейки одного вида: %d сочетаний.' % recipe['kinds'])
        if len(recipes) > 6:
            lines.append('Ещё %d вариантов; расчёт выбирает по доступным ресурсам.' % (len(recipes) - 6))
        # A cast head: its own mold, step by step (e404); a tool hafted of one: where the head comes from.
        mold = next((r.get('mold') for r in recipes if workgraph.kind(r) == 'cast' and str(r.get('mold') or '').startswith('toolmold-')), None)
        path = self.mold_path(mold.split('-fired-', 1)[-1], head=code) if mold and '-fired-' in mold else None
        if path:
            lines += ['Отливка по шагам (своя форма — %s):' % mold] + path.split('\n')
        for recipe in recipes:
            heads = [o for q in recipe['needs'] for o in q['options'] if any(workgraph.kind(r) == 'cast' for r in self.outputs.get(o, []))]
            if workgraph.kind(recipe) == 'grid' and heads:
                lines.append('Головка — %s: её отливают в свою глиняную форму или куют (рецепт %s).' % (self.label(heads[0]), heads[0]))
                break
        lines += ['Расчёт с учётом сумки и складов: дело расчёт what=%s n=%d' % (code, n),
                  'Поручить изготовление: дело цель what=%s n=%d' % (code, n)]
        return '\n'.join(lines)


def load(data):
    recipes = workgraph.catalog(data, every=True)
    book = Path(data) / 'claudebots/work-recipes.json'
    # The game itself falls back to English for untranslated newly added items.
    paths = [ASSETS / domain / ('lang/' + lang + '.json')
             for lang in ('en', 'ru') for domain in ('game', 'survival', 'creative')]
    def stamp(path):
        try:
            stat = path.stat()
            return (str(path.resolve()), stat.st_mtime_ns, stat.st_size)
        except FileNotFoundError:
            return (str(path), None, None)
    signature = (stamp(book), *(stamp(path) for path in paths))
    key = str(book.resolve())
    if key not in _cache or _cache[key][0] != signature:
        lang, fallback = {}, {}
        for path in paths:
            texts = jsonio.read(path, kind=dict, encoding='utf-8-sig')
            if texts is not None:
                (fallback if path.name == 'en.json' else lang).update(texts)
        _cache[key] = signature, Index(recipes, lang, fallback)
    return _cache[key][1]
