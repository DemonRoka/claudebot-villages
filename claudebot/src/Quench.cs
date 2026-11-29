using System;
using System.Collections.Generic;
using System.Reflection;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Datastructures;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// Quenching and tempering as the game's handbook has them, for tools and heads of iron, meteoric iron and steel:
    /// heated in the forge into the quench range and held in water until below 200 °C (power, or with a coat of fire
    /// clay durability; each quench adds a chance to shatter), or heated into the lower temper range and left to cool
    /// slowly in the air (less chance to shatter). The game's own CollectibleBehaviorQuenchable judges the result.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        static readonly FieldInfo QuenchMetal = typeof(CollectibleBehaviorQuenchable).GetField("metalProps", BindingFlags.NonPublic | BindingFlags.Instance);
        static readonly AssetLocation SizzleSound = new AssetLocation("game:sounds/sizzle");

        /// <summary>The metal's ranges: quench min/max, temper min/max, settled (from worldproperties/block/metal.json).</summary>
        static int[] QuenchRanges(ItemStack st)
        {
            CollectibleBehaviorQuenchable q = st == null ? null : st.Collectible.GetBehavior<CollectibleBehaviorQuenchable>();
            object m = q == null || QuenchMetal == null ? null : QuenchMetal.GetValue(q);
            if (m == null) return null;
            System.Func<string, int> f = name =>
            {
                FieldInfo fi = m.GetType().GetField(name);
                return fi == null ? 0 : (int)fi.GetValue(m);
            };
            return new[] { f("quenchMinTemp"), f("quenchMaxTemp"), f("temperMinTemp"), f("temperMaxTemp"), f("settledTemperature") };
        }

        static string QuenchReport(ItemStack st)
        {
            if (st == null) return "";
            ITreeAttribute a = st.Attributes;
            return "quenched " + a.GetInt("quenchIteration") + "x, tempered " + a.GetInt("temperIteration") + "x, power +" + Math.Round(a.GetFloat("powervalue") * 100) + "%, durability +"
                + Math.Round(a.GetFloat("durationbonus") * 100) + "%, chance to shatter on the next quench " + Math.Round(a.GetFloat("shatterchance", 0.05f) * 100) + "%";
        }

        /// <summary>The game's state of a quenchable piece: settled, quench, temper or overheat (CollectibleBehaviorQuenchable).</summary>
        static string MetalState(ItemStack st) => st == null ? "" : st.Attributes.GetString("metalworkingstate", "settled");

        // Used by crafting and delivery: a plain item with the same code must not
        // replace the head/tool that the commission actually hardened.
        static bool HeatRequirement(ItemStack st, JObject requirement)
        {
            if (requirement == null) return true;
            if (st == null) return false;
            if (st.Collectible.Code.Path != (string)requirement["code"]) return true;
            bool power = (string)requirement["mode"] == "power";
            float gain = st.Attributes.GetFloat(power ? "powervalue" : "durationbonus");
            ITreeAttribute buffs = st.Attributes.GetTreeAttribute("buffs");
            if (buffs != null)
                for (int i = 0; i < 32; i++)
                {
                    ITreeAttribute buff = buffs.GetTreeAttribute(i.ToString());
                    if (buff == null) continue;
                    if (buff.GetString("code") == "hardened" && buff.GetString("statcode") == (power ? "attackpower" : "maxdurability"))
                        gain = Math.Max(gain, buff.GetFloat("multiplier") - 1);
                }
            if (st.Collectible.GetBehavior<CollectibleBehaviorQuenchable>() != null
                && st.Attributes.GetInt("quenchIteration") > st.Attributes.GetInt("temperIteration")) return false;
            return gain + 0.0002f >= ((float?)requirement["min"] ?? 0);
        }

        static bool QuenchSelection(ItemStack st, JObject expected)
        {
            if (expected == null) return true;
            ITreeAttribute a = st.Attributes;
            return a.GetInt("quenchIteration") == (int?)expected["q"]
                && a.GetInt("temperIteration") == (int?)expected["t"]
                && Math.Abs(a.GetFloat("powervalue") - ((float?)expected["pow"] ?? 0)) < 0.00011f
                && Math.Abs(a.GetFloat("durationbonus") - ((float?)expected["dur"] ?? 0)) < 0.00011f;
        }

        /// <summary>One piece among several alike: its quench counts and when its state last changed.</summary>
        static string QuenchSig(ItemStack st) => st == null ? "" : st.Attributes.GetInt("quenchIteration") + "/" + st.Attributes.GetInt("temperIteration")
            + "/" + st.Attributes.GetDouble("statechangetotalhours") + "/" + st.Attributes.GetDouble("lastinquenchrangetotalhours");

        /// <summary>
        /// Which of several such pieces in the hand and the bag (14.10: the errand forges the next head while the last one
        /// cools): not one the forging left overheated, the one furthest along (the head quenched and tempered in turns);
        /// to temper — one quenched more often than tempered, to quench — one tempered after its last quench.
        /// </summary>
        ItemStack PickQuenchPiece(System.Func<ItemStack, bool> piece, bool temper)
        {
            var all = new List<ItemStack>();
            if (!bot.RightHandItemSlot.Empty && piece(bot.RightHandItemSlot.Itemstack)) all.Add(bot.RightHandItemSlot.Itemstack);
            foreach (ItemSlot s in bag) if (!s.Empty && piece(s.Itemstack)) all.Add(s.Itemstack);
            ItemStack best = null;
            int bestScore = int.MinValue;
            foreach (ItemStack st in all)
            {
                int q = st.Attributes.GetInt("quenchIteration"), t = st.Attributes.GetInt("temperIteration");
                if (temper && q <= t) continue;
                int score = (MetalState(st) == "overheat" ? 0 : 1000) + (!temper && q > t ? 0 : 500) + q * 10 + (st == bot.RightHandItemSlot.Itemstack ? 1 : 0);
                if (score > bestScore) { bestScore = score; best = st; }
            }
            return best ?? (all.Count > 0 ? all[0] : null);
        }

        /// <summary>Water to quench in near the bot: the surface of standing water or a barrel holding water.</summary>
        BlockPos QuenchWater(BlockPos feet, int r)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            BlockPos best = null;
            double bestD = double.MaxValue;
            for (int dx = -r; dx <= r; dx++)
            {
                for (int dz = -r; dz <= r; dz++)
                {
                    for (int dy = -4; dy <= 3; dy++)
                    {
                        var p = new BlockPos(feet.X + dx, feet.Y + dy, feet.Z + dz, 0);
                        bool ok = false;
                        Block fl = ba.GetBlock(p, BlockLayersAccess.Fluid);
                        if (fl.Id != 0 && fl.LiquidCode == "water" && ba.GetBlock(p.UpCopy(), BlockLayersAccess.Fluid).Id == 0) ok = true;
                        var barrel = ba.GetBlockEntity(p) as BlockEntityBarrel;
                        if (barrel != null && !barrel.Inventory[1].Empty && barrel.Inventory[1].Itemstack.Collectible.Code.Path.StartsWith("waterportion")) ok = true;
                        if (!ok) continue;
                        double d = dx * dx + dz * dz + dy * dy * 2;
                        if (d < bestD)
                        {
                            bestD = d;
                            best = p;
                        }
                    }
                }
            }
            return best;
        }

        /// <summary>Whether water may cool this piece: not iron, meteoric iron or steel — water on them is quenching (the
        /// game's CollectibleBehaviorQuenchable; QuenchSkill, only in its range), as 26.10: «все металлы вплоть до
        /// бронзы, железо так охлаждать нельзя».</summary>
        static bool WaterCools(ItemStack st)
        {
            if (st == null || st.Collectible.GetBehavior<CollectibleBehaviorQuenchable>() != null) return false;
            string path = st.Collectible.Code.Path;
            return path.IndexOf("iron", StringComparison.Ordinal) < 0 && path.IndexOf("steel", StringComparison.Ordinal) < 0;
        }

        const float CoolEnough = 40;        // °C a dipped piece comes out at (the water itself is 20)

        /// <summary>
        /// Hot casts and forgings of copper, tin, lead, silver, gold and the bronzes (which: what to look at in the hand and
        /// the bag), dipped one stack at a time in the nearest standing water or barrel of water within 16 m of `near`, as a
        /// player holds them in it (the game's held interaction: CoolToTemperature at 200 °C a second), instead of carrying
        /// them hot for hours (90 °C a game hour in the air; above 250 °C the game will not let a player hold one without tongs
        /// nor craft with it — InventoryBase.DropSlotIfHot, «Too hot to craft!»). Iron and steel stay as they are (WaterCools).
        /// said[0]: what was done or why not, for the status.
        /// </summary>
        IEnumerable<object> CoolInWater(System.Func<ItemStack, bool> which, Vec3d near, string[] said)
        {
            System.Func<ItemStack, bool> hot = st => st != null && which(st) && WaterCools(st)
                && st.Collectible.GetTemperature(sapi.World, st) > CoolEnough + 20;
            bool any = hot(bot.RightHandItemSlot.Itemstack) || BagFind(hot) >= 0;
            if (!any) yield break;
            BlockPos water = QuenchWater(near.AsBlockPos, 16);
            if (water == null)
            {
                ItemStack h = hot(bot.RightHandItemSlot.Itemstack) ? bot.RightHandItemSlot.Itemstack : bag[BagFind(hot)].Itemstack;
                said[0] = CodeOf(h) + " is still " + (int)h.Collectible.GetTemperature(sapi.World, h) + " °C: no water within 16 m to cool it in (a pond or a barrel of water)";
                yield break;
            }
            var wc = new Vec3d(water.X + 0.5, water.Y + 0.6, water.Z + 0.5);
            foreach (object s in ReachFor(water)) yield return s;
            var done = new List<string>();
            for (int round = 0; round < 8 && (hot(bot.RightHandItemSlot.Itemstack) || BagFind(hot) >= 0); round++)
            {
                if (!Equip(hot)) { said[0] = "no hand free to dip the hot pieces in the water"; break; }
                ItemSlot hand = bot.RightHandItemSlot;
                string code = CodeOf(hand);
                int n = hand.StackSize;
                float from = hand.Itemstack.Collectible.GetTemperature(sapi.World, hand.Itemstack);
                FaceTowards(wc);
                PlayAnim("interactstatic");
                sapi.World.PlaySoundAt(SizzleSound, wc.X, wc.Y, wc.Z, null, true, 16f, 1f);
                try
                {
                    for (int i = 0; i < 400 && !hand.Empty; i++)
                    {
                        if (hand.Itemstack.Collectible.GetTemperature(sapi.World, hand.Itemstack) <= CoolEnough) break;
                        CollectibleBehaviorQuenchable.CoolToTemperature(sapi.World, hand, wc, 0.05f, 20f);
                        hand.MarkDirty();
                        yield return null;
                    }
                }
                finally
                {
                    StopAnim("interactstatic");
                }
                float to = hand.Empty ? 20 : hand.Itemstack.Collectible.GetTemperature(sapi.World, hand.Itemstack);
                done.Add(code + " x" + n + " " + (int)from + " → " + (int)to + " °C");
                Unequip();
                if (!hand.Empty && hot(hand.Itemstack)) break;          // the bag is full: it stays in the hand
            }
            SaveBag();
            SyncGear();
            if (done.Count > 0)
            {
                said[0] = "cooled in the water at " + P(water) + ": " + string.Join(", ", done.ToArray());
                Progress(said[0]);
            }
        }

        /// <summary>
        /// quench what=shears (an iron or steel tool or head from the hand or the bag): clay=true coats it with fire clay
        /// first (durability instead of power); temper=true tempers a quenched piece instead. Forge: forge=[x,y,z] or the
        /// nearest; water: the nearest standing water or water barrel within 16 m of the forge.
        /// </summary>
        IEnumerable<object> QuenchSkill(JObject o)
        {
            bool temper = (bool?)o["temper"] ?? false;
            string mode = (string)o["mode"];
            if (mode != null && mode != "power" && mode != "durability") throw new TaskFail("quench mode=power|durability");
            if (mode != null && o["clay"] != null && ((bool)o["clay"] != (mode == "durability")))
                throw new TaskFail("quench mode and clay disagree");
            bool clay = mode == "durability" || (mode == null && ((bool?)o["clay"] ?? false));
            JObject expected = o["quenchState"] as JObject;
            System.Func<ItemStack, bool> named = o["what"] == null ? (st => true) : Matcher((string)o["what"]);
            System.Func<ItemStack, bool> piece = st => st != null && named(st) && st.Collectible.GetBehavior<CollectibleBehaviorQuenchable>() != null;
            System.Func<ItemStack, bool> selected = st => piece(st) && QuenchSelection(st, expected);
            ItemStack sample = PickQuenchPiece(selected, temper);
            if (sample == null)
            {
                if (expected != null) throw new TaskFail("the selected quench state is no longer in my hand or bag; inspect the piece before retrying");
                bool other = !bot.RightHandItemSlot.Empty && named(bot.RightHandItemSlot.Itemstack) || BagFind(named) >= 0;
                throw new TaskFail(other ? "only iron, meteoric iron and steel tools take quenching; copper and bronze gain nothing from it" : "nothing to quench: no such tool in my hand or bag");
            }
            int[] r = QuenchRanges(sample);
            if (r == null) throw new TaskFail("the game knows no quenching for " + CodeOf(sample));
            string code = CodeOf(sample);
            int beforeQuench = sample.Attributes.GetInt("quenchIteration"), beforeTemper = sample.Attributes.GetInt("temperIteration");
            if (!temper && mode == "power" && sample.Attributes.GetBool("clayCovered"))
                throw new TaskFail("the selected piece has a clay coat: it would gain durability, not power");
            if (temper && sample.Attributes.GetInt("quenchIteration") <= sample.Attributes.GetInt("temperIteration"))
                throw new TaskFail(code + " has nothing to temper: it is tempered as many times as it was quenched (" + QuenchReport(sample) + ")");
            // That very piece in the hand (others alike stay in the bag).
            string sig = QuenchSig(sample);
            System.Func<ItemStack, bool> one = st => selected(st) && QuenchSig(st) == sig;
            if (!Equip(one)) throw new TaskFail("no hand free for " + code);
            if (MetalState(bot.RightHandItemSlot.Itemstack) == "overheat")
            {
                // Forged above the quench range (14.10: a hammer head off the anvil at 1085 °C, iron's range ends at 1050):
                // the game counts no quench until the piece has cooled below 200 °C once — heating it back into the range
                // does not help, and the water would only risk shattering it (the first quench said «quenched 0x»).
                ItemStack hot = bot.RightHandItemSlot.Itemstack;
                Progress(code + " is overheated from the forging (" + (int)hot.Collectible.GetTemperature(sapi.World, hot) + " °C): a quench counts only after it has cooled below "
                    + r[4] + " °C — letting it cool in the air first");
                double until = Seconds + 900;
                while (true)
                {
                    ItemSlot h = bot.RightHandItemSlot;
                    if (h.Empty || !piece(h.Itemstack)) throw new TaskFail("the piece left my hand while cooling");
                    float t = h.Itemstack.Collectible.GetTemperature(sapi.World, h.Itemstack);      // lets the game settle it
                    if (MetalState(h.Itemstack) != "overheat") break;
                    if (Seconds > until) throw new TaskFail(code + " is still overheated from the forging at " + (int)t + " °C after 15 minutes (is game time running?)");
                    job.Status = "letting " + code + " cool from the forging: " + (int)t + " °C";
                    yield return 5.0;
                }
                sig = QuenchSig(bot.RightHandItemSlot.Itemstack);
                Progress(code + " has cooled down; now " + (temper ? "tempering" : "quenching"));
            }
            // Clay coat (the game's grid recipe: the tool and a lump of fire clay; the coat goes in the next quench).
            if (clay && !sample.Attributes.GetBool("clayCovered"))
            {
                if (temper) throw new TaskFail("clay is for quenching, not tempering");
                System.Func<ItemStack, bool> fireClay = st => st != null && st.Collectible.Code.Path == "clay-fire";
                if (CountCarried(fireClay) == 0)
                {
                    var some = new int[1];
                    foreach (object s in GatherSome(fireClay, 1, some)) yield return s;
                }
                int ci = BagFind(fireClay);
                if (ci < 0) throw new TaskFail("no fire clay for the coat (none in my bag, on the ground or in the chests within 16 m)");
                if (!Equip(one)) throw new TaskFail("no hand free for " + code);
                PlayAnim("interactstatic");
                yield return 0.8;
                StopAnim("interactstatic");
                bag[ci].TakeOut(1);
                bag[ci].MarkDirty();
                bot.RightHandItemSlot.Itemstack.Attributes.SetBool("clayCovered", true);
                bot.RightHandItemSlot.MarkDirty();
                sapi.World.PlaySoundAt(ClayFormSound, bot, null, true, 16, 1f);
                SaveBag();
            }
            BlockPos forgePos = StationArg<BlockEntityForge>(o, "forge", "forge");
            BlockPos water = null;
            if (!temper)
            {
                // The water must be close to the forge: the piece has to be in it within a short while.
                water = QuenchWater(forgePos, 16);
                if (water == null) throw new TaskFail("no water within 16 m of the forge to quench in (a pond or a barrel of water)");
            }
            // Into the forge until it is in the right range: the middle of it, so it is still there at the water.
            float want = temper ? (r[2] + r[3]) / 2f : Math.Min(r[1] - 25, r[0] + (r[1] - r[0]) * 0.6f);
            if (!one(bot.RightHandItemSlot.Itemstack)) Equip(one);
            foreach (object s in HeatAtForge(forgePos, selected, want)) yield return s;
            ItemSlot hand = bot.RightHandItemSlot;
            if (hand.Empty || !piece(hand.Itemstack)) throw new TaskFail("the piece is not in my hand after the forge");
            float t0 = hand.Itemstack.Collectible.GetTemperature(sapi.World, hand.Itemstack);
            if (t0 <= (temper ? r[2] : r[0]) || t0 >= (temper ? r[3] : r[1]))
                throw new TaskFail(code + " is outside the " + (temper ? "temper" : "quench") + " range at " + (int)t0 + " °C; check the forge and bellows");
            if (temper)
            {
                // Tempering: slow cooling in the air, an hour of game time at least below the temper range.
                Progress("tempering " + code + " from " + (int)t0 + " °C: it cools slowly in my hand");
                double until = Seconds + 1800;
                while (Seconds < until)
                {
                    hand = bot.RightHandItemSlot;
                    if (hand.Empty || !piece(hand.Itemstack)) throw new TaskFail("the piece left my hand while cooling");
                    float t = hand.Itemstack.Collectible.GetTemperature(sapi.World, hand.Itemstack);
                    if (t <= r[4]) break;
                    job.Status = "tempering " + code + ": " + (int)t + " °C, cooling in the air";
                    yield return 5.0;
                }
                hand = bot.RightHandItemSlot;
                if (hand.Empty || hand.Itemstack.Attributes.GetInt("temperIteration") <= beforeTemper)
                    throw new TaskFail("tempering was not counted by the game; " + QuenchReport(hand.Itemstack));
                job.Status = "tempered " + code + ": " + QuenchReport(hand.Itemstack) + "; " + CarriedText();
                yield break;
            }
            // Quenching: straight into the water and held there until it is below 200 °C.
            var wc = new Vec3d(water.X + 0.5, water.Y + 0.6, water.Z + 0.5);
            foreach (object s in ReachFor(water)) yield return s;
            FaceTowards(wc);
            hand = bot.RightHandItemSlot;
            float t1 = hand.Itemstack.Collectible.GetTemperature(sapi.World, hand.Itemstack);
            if (t1 < r[0] - 150) throw new TaskFail(code + " cooled to " + (int)t1 + " °C on the way: too cold for quenching (" + r[0] + "-" + r[1] + " °C)");
            Progress("quenching " + code + " at " + (int)t1 + " °C");
            PlayAnim("interactstatic");
            double nextSizzle = 0;
            try
            {
                for (int i = 0; i < 400; i++)
                {
                    hand = bot.RightHandItemSlot;
                    if (hand.Empty) break;                                     // shattered
                    float t = hand.Itemstack.Collectible.GetTemperature(sapi.World, hand.Itemstack);
                    if (t <= r[4] - 1) break;
                    if (Seconds >= nextSizzle && t > 200)
                    {
                        nextSizzle = Seconds + 1.5;
                        sapi.World.PlaySoundAt(SizzleSound, wc.X, wc.Y, wc.Z, null, true, 16f, 1f);
                    }
                    CollectibleBehaviorQuenchable.CoolToTemperature(sapi.World, hand, wc, 0.05f, 20f);
                    hand.MarkDirty();
                    yield return null;
                }
            }
            finally
            {
                StopAnim("interactstatic");
            }
            hand = bot.RightHandItemSlot;
            SyncGear();
            if (hand.Empty || !piece(hand.Itemstack))
            {
                job.Status = code + " shattered in the water (the chance was " + Math.Round(sample.Attributes.GetFloat("shatterchance", 0.05f) * 100) + "%)";
                throw new TaskFail(job.Status);
            }
            hand.Itemstack.Collectible.GetTemperature(sapi.World, hand.Itemstack);       // lets the game settle it and count the quench
            if (hand.Itemstack.Attributes.GetInt("quenchIteration") <= beforeQuench)
                throw new TaskFail("quenching was not counted by the game; " + QuenchReport(hand.Itemstack));
            job.Status = "quenched " + code + ": " + QuenchReport(hand.Itemstack) + "; " + CarriedText();
        }
    }
}
