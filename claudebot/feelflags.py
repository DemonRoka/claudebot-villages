"""The two switches of the feelings (layer 1 «foundation»: scene.py reads them, feelings.py and turnfacts.py too; they
lived in feelings.py, which sits above the scene)."""

# The words of cold (22.11, the owner's decision by the audit, docs/audit-2026-11-22.md 5.6 and 8.2): off until the cold is
# real for a resident. Its body has no temperature of its own, the frost does it no harm and it cannot put clothes on, yet
# every winter turn read «Мороз пробирает до костей, а огня рядом нет» — and the only way to mend that feeling was to stand
# by a fire: 40 % of «Проба»'s turn results of 19–21.11 were about the fire, the dark and «до утра». Wet and heat are said
# as before. On again together with the body's temperature and the order to wear clothes (the plan's stage Ж).
COLD_WORDS = False

# The words of the dark (22.11, by the audit's night measure, docs/audit-2026-11-22.md): off while the dark does nothing to
# a resident. No gate of the body uses the light, the body takes a lit torch by itself (Night.cs TorchTick), and with the
# world's switch hostileToBots off no creature starts a fight with it — yet on «Проба» 19–22.11 36 % of the night turns'
# results said «до утра / до рассвета не пойду / в темноте не …» (9 % by day) and 32 % of the night turns waited or rested
# (6 % by day). «Светает» is said as before. On again when the dark has a cost for the body.
DARK_WORDS = False
