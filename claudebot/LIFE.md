# Слои жизни деревни (12.10): код → агенты Haiku → смотритель → инженер

Пользователь согласовал 12.10: деревня живёт сама (мод, распорядок, дерево мыслей, агенты Haiku по ниточкам), раз в 30–60
мин смотритель (Sonnet, сначала только наблюдает), проблемы — в очередь инженеру (сессия Claude/Codex вручную по брифу).
Работу ведут четыре помощника параллельно; общие файлы правит только их владелец.

## Кто что правит

- **A — жизнь и уголок админа**: новый `claudebot/life.py`; правит `claudebot/admin/admin_panel.py`, `claudebot/admin/panel.html`,
  `claudebot/brains.py` (только потолок расхода). Настройки панели — `admin-panel-settings.json` в папке данных сервера.
- **B — смотритель**: новые `claudebot/overseer.py`, `claudebot/OVERSEER.md`; данные — `claudebots/overseer.json`
  (настройки), `claudebots/overseer/log.jsonl` (отчёты), `claudebots/overseer/engineer.jsonl` (очередь). Общих файлов не трогает.
- **C — мод**: только `claudebot/src/*.cs` (+ по строке на новый приказ в `claudebot/ORDERS.md`); проверка в песочнице
  `%TEMP%\claude_vs_sandbox9` (порт 42429); на живой не выкатывает — выкатывает главная сессия.
- **D — крючки**: `claudebot/routine.py` (только места крючков), модули областей (gardenwork, forest_scout, merchant,
  excavation, prospectwork, smithwork…), `claudebot/handles_*.py`; тесты — `operations/hooks/`.

## Стыки

`life.py` (A):
```
LIFE = claudebots/life.json  {"version": 3, "places": {"<деревня>|base": {"on": true|false|null}},
                              "bots": {"<id>": {"on": true, "model": "haiku", "wander": true, "routine": true}}}
class Life:                                 # 12.10: выключатель у каждого места («НПС → Деревня»), жители — по village.json
    __init__(data)
    tick(server_running: bool) -> None      # раз в 30 с из потока панели; не бросает; щелчок выключателя — все жители
                                            # места разом в этом шаге, дальше не больше одного приказа за шаг
    set(on=None, bot=None, place=None, **fields) -> str   # пишет life.json; ответ — одна строка по-русски
    mark_hand(bot, why)                     # житель изменён вручную: Life его не трогает до следующего включения места
    spots(place) -> [(x, z)]                # где появляются жители деревни при включении (кольцо у центра)
    status() -> dict                        # {"on", "places": {key: {on, name, bots, inWorld, rush}},
                                            #  "bots": {id: {name, place, inWorld, brain, model, routine, wander, want, hand}}, "last"}
```

`overseer.py` (B):
```
CONFIG = claudebots/overseer.json {"on": false, "mode": "watch", "model": "sonnet", "intervalMin": 45, "budgetDayUsd": 1.0}
class Overseer:
    __init__(data, cli=None)                # cli — путь к claude.exe (как в brains.py); None — найти так же, как brains
    tick() -> None                          # раз в 30 с из потока панели; сам решает, пора ли; не бросает
    set(**fields) -> str
    status() -> dict  # {"on","mode","model","intervalMin","next","spentDay","last": {"t","summary","suggestions":[…],"cost"},"queue": n}
    report() -> str                         # сжатая сводка без модели (что смотритель видит сейчас)
    queue() -> list                         # [{"id","t","bots","title","evidence","count","state"}]
    brief() -> str                          # markdown для сессии инженера
    resolve(item_id, note="") -> str
```

Мод (C): в `state.json` бота — `"stuck": {"since", "reason", "where", "fails"}`, пока он застрял; приказ `unstuck`; у
событий `failed` — поле `"reason"` (no_path, not_loaded, no_item, busy, hazard, blocked, other); у бота в `bots.json` —
`nightFree` (`ctl.py set bot=N nightFree=true`): такой бот не держит ускорение ночи.

## Расход (калибровка 11.10)

5-часовое окно Max 5x ≈ $200 по ценам API, неделя ≈ $1300. Haiku 5.5 — $0.10/$0.50 за млн токенов (кэш $0.01),
Sonnet 5.5 — $2/$10 (кэш $0.2), Opus 5.5 — $4/$20 (кэш $0.2). Ход агента Haiku ≈ $0.0015, жителя в час ≈ $0.03.
