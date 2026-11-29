"""Render a checked candidate for the architect's next bounded design turn."""
import json
from pathlib import Path


def prepare(plan, out, definitions):
    # Imported only for vision: missing optional renderer dependencies must not
    # prevent the service from accepting an otherwise buildable plan.
    import archrender
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    source = out / "candidate.json"
    source.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
    cells, micro, doors, beams, bounds, notes = archrender.load_source(plan_path=source)
    scene = archrender.Scene(Path(definitions)).build(cells, bounds, micro, doors, beams)
    scene["title"] = plan.get("title") or "Проверка композиции"
    scene["report"]["warnings"] += notes
    html = archrender.write_viewer(scene, out, scene["title"])
    report = scene["report"]
    unknown = sum(report.get("unknownBlocks", {}).values())
    total = report.get("stats", {}).get("inputCells", 0)
    if not total or unknown / total > .05:
        raise ValueError("визуальная проверка пропущена: слишком много блоков без модели (%d/%d)" % (unknown, total))
    files = archrender.capture(html, out, ["overview", "front"], 1100, 850)
    return {"images": [str(files[v]) for v in ("overview", "front")], "report": report,
            "html": str(html), "views": ["overview", "front"]}


def instruction(vision):
    report = vision["report"]
    return ("\n# Визуальная проверка твоего технически исправного чертежа\n"
        "Прикреплены два настоящих рендера этого кандидата: обзор и фасад с уровня игрока. "
        "Осмотри пропорции, главный и второстепенные объёмы, читаемость входа, места стыков и меру деталей. "
        "Сначала — удобство и масштаб: войдёт ли игрок в проём и встанет ли внутри в рост (2 блока воздуха над полом, "
        "низкий край крыши над входом — не ниже); не выше ли крыша стен и не велика ли постройка для своего дела "
        "(дровяник, навес, лавка, курятник — низкие и скромные). Высокая крыша на маленькой хозяйственной постройке — "
        "ошибка, а не «защита от ветра»: исправь пролёт ската или форму крыши. "
        "Меняй только то, что заметно на изображении и улучшает назначение. Не усложняй ради усложнения. "
        "Если вариант уже убедителен, сохрани его. Верни полный JSON по прежней схеме; "
        "в building.design.visualReview дай 2–4 конкретных наблюдения о видимом и кратко укажи изменение либо почему его нет. "
        "Не выдавай рендер за скриншот игры: динамический свет и окружение упрощены. "
        "Не исправляй в здании артефакты от отсутствующих моделей. Ограничения рендера: " +
        json.dumps({"unknown": report.get("unknownBlocks"), "warnings": report.get("warnings")}, ensure_ascii=False))
