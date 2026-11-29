"""The purpose of the bot's village as a line of its turn, with the garden's seed gap (village.purpose_line is the
foundation's; the gap is seedwork's, which sits above it)."""
import village


def purpose_line(data, bot, board=None):
    """village.purpose_line and, at its end, the garden's seed gap while it lasts, with what the residents remember (e17)."""
    b = board if board is not None and "villages" in board and "members" in board else village.load(data)
    v = village.village_of(b, village.place_of(b, bot))
    p = (v or {}).get("purpose")
    gap = ""
    if v and p and p.get("text"):
        try:
            import seedwork
            gap = seedwork.gap_words(data, b, v)
        except Exception:      # noqa: BLE001 — the purpose without it
            pass
    return village.purpose_line(data, bot, b, gap=gap)
