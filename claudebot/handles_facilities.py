"""Read-only requests for the automatic memory of a settlement's installed objects."""
import handles
from handles import handle
import facilities
import stocks


@handle("обстановка", "[<что>|все|обновить] [место=база|Деревня|все] [страница=1]",
        "список оборудования, ёмкостей, вещей на стойках/полу/у стен: координаты, содержимое и давность осмотра",
        aliases=("facilities","окружение","оборудование"),
        help="""Что стоит на базе или в деревне, мод обновляет раз в минуту; что внутри закрытого (сундук, бочка), — каким
видел(а) сам(а), заглянув. Работает и пока занят распорядок.
  обстановка                     сводка установленного в своём месте
  обстановка все                 полный список, по 30 записей; страница=2 — продолжение
  обстановка наковальня          где работать; оборудование не расходный материал
  обстановка ведро               поставленные вёдра и вёдра на полу, включая жидкость
  обстановка стойки              стойки с висящими предметами
  обстановка 'у стены'           прислонённые вещи
  обстановка ёмкости место=база   бочки, вёдра и посуда базы
  обстановка обновить            пересмотреть сейчас; старые записи сохраняются при выгрузке чанка
Фильтры: оборудование, механизмы, ёмкости, предметы, хранилища, хозяйство, быт, проходы.
Память не обещает доступность пути, права или исправность оборудования: проверь inspect и результат действия.
Блоки стоят на месте; take относится только к содержимому подходящего хранилища, не к разборке оборудования.""")
def h_facilities(words,kv):
    data=handles.data(); bot=int(handles.me()["id"])
    what=" ".join(str(w) for w in words).strip()
    if what.lower() in ("обновить","refresh"):
        ok=stocks.rescan(data)
        return ("Перепись обновлена. " if ok else "Мод не ответил; прежние сведения. ")+facilities.brief(data,bot)
    if not what and not kv:return facilities.brief(data,bot)
    try:page=max(1,int(kv.get("страница",kv.get("page",1))))
    except (ValueError,TypeError):raise handles.Fail("страница должна быть целым числом")
    import storeknow
    return "\n".join(facilities.catalogue(data,bot,what,place=kv.get("место",kv.get("place")),page=page,view=storeknow.view(data,bot)))
