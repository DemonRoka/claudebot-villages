using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Datastructures;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// What a stack of food says of itself, for the village's count of food and its spoiling (foodbudget.py): a meal's
    /// servings, recipe and seal (a crock, a cooked pot, a bowl — their code alone says nothing of it), and how long a
    /// perishing food stays fresh yet («fresh», game hours) or how far it has spoiled («spoil», 0–1). Read off the stack's
    /// attributes as the game last updated them (transitionstate), no world needed.
    /// </summary>
    static class FoodInfo
    {
        public static bool Add(JObject j, ItemStack st)
        {
            if (st == null || st.Attributes == null) return false;
            bool any = false;
            if (st.Collectible is BlockCookedContainerBase)
            {
                double sv = st.Attributes.GetDecimal("quantityServings", 0);
                if (sv > 0)
                {
                    j["servings"] = Math.Round(sv, 2);
                    string rc = st.Attributes.GetString("recipeCode", null);
                    if (rc != null) j["recipe"] = rc;
                    any = true;
                }
                if (st.Attributes.GetBool("sealed", false)) { j["sealed"] = true; any = true; }
            }
            TransitionableProperties[] props = st.Collectible.TransitionableProps;
            ITreeAttribute ts = st.Attributes.GetTreeAttribute("transitionstate");
            if (props == null || ts == null) return any;
            float[] fresh = (ts["freshHours"] as FloatArrayAttribute)?.value;
            float[] span = (ts["transitionHours"] as FloatArrayAttribute)?.value;
            float[] gone = (ts["transitionedHours"] as FloatArrayAttribute)?.value;
            for (int k = 0; k < props.Length; k++)
            {
                if (props[k] == null || props[k].Type != EnumTransitionType.Perish) continue;
                if (fresh == null || gone == null || k >= fresh.Length || k >= gone.Length) break;
                float left = fresh[k] - gone[k];
                if (left >= 0) j["fresh"] = Math.Round(left, 1);
                else j["spoil"] = Math.Round(Math.Min(1.0, -left / Math.Max(1f, span != null && k < span.Length ? span[k] : 1f)), 3);
                return true;
            }
            return any;
        }
    }

    /// <summary>
    /// crock: a meal kept for the winter as a player keeps it (02.11, the player «голод как у игрока», пакет 3; food-survival
    /// §9: «4–5 полок запечатанных кроков рагу на человека»). The game's own operations on the bag's stacks:
    ///   crock [look]          the crocks carried: servings, recipe, sealed
    ///   crock fill [n=]       a carried cooked pot served into empty crocks (BlockCookedContainerBase.ServeIntoStack — a
    ///                         crock takes 4 servings, crock.json servingCapacity)
    ///   crock seal [n=]       each filled crock not sealed yet sealed with a piece of rendered fat or beeswax from the bag
    ///                         (BlockCrock.TryMergeStacks: an item with canSealCrock; the meal then perishes ×0.1)
    ///   crock serve [n=]      a crock's meal, or a carried cooked clay pot's, served into empty bowls to be eaten (serving opens
    ///                         a crock's seal, as the game does; an emptied pot becomes the empty fired pot)
    ///   crock store pos=      the crocks with a meal carried put into a store (the cellar's vessel): by their meal, not code
    ///   crock take [pos=] [n=1]  crocks with a meal taken from a store (nearest within 16 m without pos=)
    /// </summary>
    public partial class ClaudeBotSystem
    {
        static bool IsCrock(ItemStack st) => st != null && st.Collectible is BlockCrock;

        bool CrockFilled(ItemStack st) => IsCrock(st) && ((BlockCrock)st.Collectible).GetQuantityServings(sapi.World, st) > 0;

        static bool SealsCrock(ItemStack st) => st != null && st.Collectible.Attributes != null
            && st.Collectible.Attributes["canSealCrock"].AsBool(false);

        static bool IsEmptyBowl(ItemStack st) => st != null && st.Collectible.Code.Path.StartsWith("bowl-") && st.Collectible.Code.Path.EndsWith("-fired");

        string CrocksText()
        {
            var parts = new List<string>();
            int empty = 0;
            for (int i = 0; i < bag.Count; i++)
            {
                ItemStack st = bag[i].Itemstack;
                if (!IsCrock(st)) continue;
                var c = (BlockCrock)st.Collectible;
                float s = c.GetQuantityServings(sapi.World, st);
                if (s <= 0) { empty += st.StackSize; continue; }
                parts.Add("slot " + i + " " + Math.Round(s, 2) + " servings of " + (c.GetRecipeCode(sapi.World, st) ?? "?")
                          + (st.Attributes.GetBool("sealed", false) ? ", sealed" : ", not sealed"));
            }
            if (empty > 0) parts.Add(empty + " empty");
            return parts.Count == 0 ? "no crocks carried" : string.Join(" | ", parts);
        }

        IEnumerable<object> CrockSkill(JObject o)
        {
            string act = ((string)o["text"] ?? (string)o["act"] ?? "look").Trim().ToLowerInvariant();
            int limit = Math.Max(1, Math.Min(16, (int?)o["n"] ?? 16));
            int done = 0;
            if (act == "store" || act == "take")
            {
                // Crocks with a meal kept in a store (the cellar's vessel or shelf) and fetched from it — by their meal, not
                // their code: an empty crock has the same code (pos= the store; take without pos: the nearest within 16 m).
                System.Func<ItemStack, bool> full = st => CrockFilled(st);
                int before = 0;
                for (int i = 0; i < bag.Count; i++) if (full(bag[i].Itemstack)) before += bag[i].StackSize;
                BlockPos at = null;
                if (o["pos"] != null || o["x"] != null)
                {
                    Vec3d t = TargetOf(o);
                    at = new BlockPos((int)Math.Floor(t.X), (int)Math.Floor(t.Y), (int)Math.Floor(t.Z), 0);
                }
                else if (act == "take") at = NearestContainerWith(bot.ServerPos.XYZ, 16, full);
                if (at == null) throw new TaskFail(act == "store" ? "crock store pos=x,y,z: the store to keep them in"
                                                                    : "no crock with a meal in the stores within 16 m");
                if (act == "store")
                {
                    if (before == 0) throw new TaskFail("no crock with a meal carried (" + CrocksText() + ")");
                    foreach (object s in PutInto(at, full, Math.Min(limit, before))) yield return s;
                }
                else
                {
                    int k = Math.Max(1, Math.Min(16, (int?)o["n"] ?? 1));
                    foreach (object s in TakeFrom(at, full, k, false)) yield return s;
                }
                int after = 0;
                for (int i = 0; i < bag.Count; i++) if (full(bag[i].Itemstack)) after += bag[i].StackSize;
                done = act == "store" ? before - after : after - before;
                if (done <= 0) throw new TaskFail((act == "store" ? "stored" : "took") + " 0 crocks with a meal at " + P(at));
                job.Status = (act == "store" ? "stored " : "took ") + done + " crocks with a meal " + (act == "store" ? "into " : "from ")
                    + P(at) + "; " + CrocksText();
                yield break;
            }
            if (act == "look" || act == "")
            {
                job.Status = CrocksText();
                yield break;
            }
            if (act == "fill")
            {
                System.Func<ItemStack, bool> isCookedPot = st => st != null && st.Collectible.Code.Path.StartsWith("claypot-")
                    && st.Collectible is BlockCookedContainerBase;
                int pi = -1;
                for (int i = 0; i < bag.Count; i++) if (isCookedPot(bag[i].Itemstack) && EdibleMealPot(bag[i])) { pi = i; break; }
                if (pi < 0) throw new TaskFail("no edible cooked pot carried: cook a meal first (meal slots=… bowls=false)");
                System.Func<ItemStack, bool> emptyCrock = st => IsCrock(st) && !CrockFilled(st);
                while (done < limit && isCookedPot(bag[pi].Itemstack) && EdibleMealPot(bag[pi]) && BagFind(emptyCrock) >= 0)
                {
                    PlayAnim("interactstatic");
                    yield return 0.5;
                    StopAnim("interactstatic");
                    int ci = BagFind(emptyCrock);
                    if (ci < 0 || !isCookedPot(bag[pi].Itemstack) || !EdibleMealPot(bag[pi])) break;
                    var pot = (BlockCookedContainerBase)bag[pi].Itemstack.Collectible;
                    // One crock out of its stack: ServeIntoStack puts a new stack of one into the slot it fills.
                    var crock = new DummySlot(bag[ci].TakeOut(1));
                    bag[ci].MarkDirty();
                    bool ok = pot.ServeIntoStack(crock, bag[pi], sapi.World);
                    ItemStack over = PutInBag(crock.Itemstack);
                    if (over != null) sapi.World.SpawnItemEntity(over, bot.ServerPos.XYZ.AddCopy(0, 0.25, 0));
                    bag[pi].MarkDirty();
                    SaveBag();
                    if (!ok) break;
                    done++;
                }
                SaveBag();
                if (done == 0) throw new TaskFail("filled 0 crocks: need an empty fired crock in the bag (crock: 3 clay, fired)");
                job.Status = "filled " + done + " crocks; " + CrocksText();
                yield break;
            }
            if (act == "seal")
            {
                System.Func<ItemStack, bool> open = st => IsCrock(st) && CrockFilled(st) && ((BlockCrock)st.Collectible).IsFullAndUnsealed(st);
                if (BagFind(open) < 0) throw new TaskFail("no filled crock to seal carried (" + CrocksText() + ")");
                if (BagFind(SealsCrock) < 0) throw new TaskFail("nothing to seal a crock with: rendered fat (fat-rendered) or beeswax");
                while (done < limit)
                {
                    int ci = BagFind(open), wi = BagFind(SealsCrock);
                    if (ci < 0 || wi < 0) break;
                    PlayAnim("interactstatic");
                    yield return 0.5;
                    StopAnim("interactstatic");
                    ci = BagFind(open); wi = BagFind(SealsCrock);
                    if (ci < 0 || wi < 0) break;
                    // As a player drags the fat onto the crock (BlockCrock.TryMergeStacks, DirectMerge): sealed, one piece used.
                    bag[ci].Itemstack.Attributes.SetBool("sealed", true);
                    bag[wi].TakeOut(1);
                    bag[ci].MarkDirty();
                    bag[wi].MarkDirty();
                    SaveBag();
                    done++;
                }
                if (done == 0) throw new TaskFail("sealed 0 crocks");
                job.Status = "sealed " + done + " crocks; " + CrocksText();
                yield break;
            }
            if (act == "serve")
            {
                // A crock's meal or a cooked clay pot's (the pot, as a player's right click with an empty bowl): both go
                // through the game's ServeIntoStack (16.11 «Проба»: Путята carried a cooked pot of porridge and a bowl and
                // could not eat it — `crock serve` knew only crocks). An emptied pot comes back as the game's empty fired pot.
                if (ServeSource(null, true, true) < 0) throw new TaskFail("no crock or cooked pot with a meal carried");
                var count = new int[1];
                foreach (object s in ServeBowls(null, true, true, limit, count)) yield return s;
                done = count[0];
                if (done == 0) throw new TaskFail("served 0 bowls: need an empty fired bowl in the bag");
                job.Status = "served " + done + " bowls from crocks and pots; " + CrocksText();
                yield break;
            }
            throw new TaskFail("crock look | fill | seal | serve [n=] | store pos=x,y,z | take [pos=x,y,z] [n=]");
        }

        static bool IsCookedPotStack(ItemStack st) => st != null && st.Collectible.Code.Path.StartsWith("claypot-")
            && st.Collectible is BlockCookedContainerBase;

        /// <summary>
        /// The bag slot of a meal to serve into a bowl: a filled crock (crocks=true) or a cooked clay pot with an edible
        /// meal in it (not rot). named narrows it by what the order said; with anyReserved=false a meal the village keeps
        /// back (FoodIsReserved) is passed over (an order that names the meal itself passes true: the choice is the agent's).
        /// </summary>
        int ServeSource(System.Func<ItemStack, bool> named, bool crocks, bool anyReserved)
        {
            for (int i = 0; i < bag.Count; i++)
            {
                ItemStack st = bag[i].Itemstack;
                if (st == null || (named != null && !named(st))) continue;
                if (!anyReserved && FoodIsReserved(st)) continue;
                if (crocks && CrockFilled(st)) return i;
                if (IsCookedPotStack(st) && EdibleMealPot(bag[i])) return i;
            }
            return -1;
        }

        /// <summary>
        /// Serves up to limit portions of ServeSource's meals into empty fired bowls from the bag, one portion per bowl;
        /// done[0] = how many. An emptied pot is left to the game (SetServingsMaybeEmpty: the empty fired pot).
        /// </summary>
        IEnumerable<object> ServeBowls(System.Func<ItemStack, bool> named, bool crocks, bool anyReserved, int limit, int[] done)
        {
            while (done[0] < limit && ServeSource(named, crocks, anyReserved) >= 0 && BagFind(IsEmptyBowl) >= 0)
            {
                PlayAnim("interactstatic");
                yield return 0.5;
                StopAnim("interactstatic");
                // Re-read after yielding: eating and inventory changes may have happened meanwhile.
                int ci = ServeSource(named, crocks, anyReserved), bi = BagFind(IsEmptyBowl);
                if (ci < 0 || bi < 0) break;
                var c = (BlockCookedContainerBase)bag[ci].Itemstack.Collectible;
                var bowl = new DummySlot(bag[bi].TakeOut(1));
                bag[bi].MarkDirty();
                bool ok = c.ServeIntoStack(bowl, bag[ci], sapi.World);
                ItemStack over = PutInBag(bowl.Itemstack);
                if (over != null) sapi.World.SpawnItemEntity(over, bot.ServerPos.XYZ.AddCopy(0, 0.25, 0));
                bag[ci].MarkDirty();
                SaveBag();
                if (!ok) break;
                done[0]++;
            }
            SaveBag();
        }
    }
}
