using System;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.MathTools;

namespace ClaudeBot
{
    /// <summary>
    /// A tool worn out in the hand: the game's DamageItem sets its durability to 0 and DestroyItem empties the slot with a
    /// sound and nothing else — no event (25.10 Железный Брод: Забава's flint hoe, durability 40, broke at the 40th cell of
    /// 53; `till` then said «need hoe: not in my bag…» and the village went looking for a lost hoe). Each job tick the hands
    /// are looked at: the stack that was in a hand, gone from both hands and the bag with its durability at 0, broke —
    /// a notice «worn» for the soul, and the next «need …» says so.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        readonly ItemStack[] wearSeen = new ItemStack[2];
        string wornCode;
        double wornAt = -1;
        BlockPos wornPos;

        void WearTick()
        {
            if (bot == null) return;
            ItemSlot[] hands = { bot.RightHandItemSlot, bot.LeftHandItemSlot };
            for (int h = 0; h < 2; h++)
            {
                ItemStack was = wearSeen[h], now = hands[h]?.Itemstack;
                if (was != null && now != was && was.Attributes.HasAttribute("durability") && was.Attributes.GetInt("durability", 1) <= 0 && !StillHeld(was))
                    WornOut(was);
                wearSeen[h] = now;
            }
        }

        bool StillHeld(ItemStack st)
        {
            if (bot.RightHandItemSlot.Itemstack == st || bot.LeftHandItemSlot.Itemstack == st) return true;
            for (int i = 0; i < bag.Count; i++) if (bag[i].Itemstack == st) return true;
            return false;
        }

        void WornOut(ItemStack st)
        {
            wornCode = CodeOf(st);
            wornAt = Seconds;
            wornPos = bot.ServerPos.AsBlockPos;
            JObject e = NoticeEv("worn");
            e["code"] = wornCode;
            e["pos"] = new JArray(wornPos.X, wornPos.Y, wornPos.Z);
            Notice(e);
            if (job != null) Progress("my " + wornCode + " broke: worn out");
            Log("worn out: " + wornCode);
        }

        /// <summary>For a «need …» answer: the tool of that kind that broke in my hand lately, in words, or "".</summary>
        string WornNote(string what)
        {
            if (wornCode == null || Seconds - wornAt > 1800 || string.IsNullOrEmpty(what)) return "";
            string kind = what.TrimEnd('-');
            if (!wornCode.StartsWith(kind)) return "";
            return " — my " + wornCode + " broke " + (int)((Seconds - wornAt) / 60) + " min ago (worn out" + (wornPos != null ? " at " + P(wornPos) : "")
                + "): make or get a new one";
        }
    }
}
