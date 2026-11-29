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
    /// Bread and pies as a player makes them (research/cooking/baking.md): grain ground on a quern, a bucket of fresh water,
    /// dough of flour and water, bread baked in a clay oven heated with firewood, a pie formed on a table (two dough, four
    /// fillings of two each, a top crust of two dough), baked in the oven and cut into four slices with a knife.
    /// The game's own calls where they work without a player: filling a bucket (TryFillFromBlock), the oven's fuel, fire and
    /// putting in (TryAddFuel, TryIgnite, TryPut), the pie's fillings (TryAddIngredientFrom), cutting (TakeSlice). What
    /// the game does only for a player is done here: turning the quern, taking out of the oven, the pie's base on the table
    /// and taking the pie off it.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        static readonly AssetLocation QuernSound = new AssetLocation("game:sounds/block/quern");
        static readonly AssetLocation WaterFillSound = new AssetLocation("game:sounds/effect/water-fill");
        static readonly AssetLocation DoughSound = new AssetLocation("game:sounds/player/build");

        // Hot enough to put new things in (they bake above 160 °C and need a minute and more of it), and cool enough
        // that things inside stop baking: then they come out, the oven is heated again and they go back in.
        const float OvenHot = 185f, OvenCold = 160f;

        static FieldInfo quernPlayersField, quernAutomatedField;
        static MethodInfo quernUpdateMethod, ovenAddFuelMethod, ovenPutMethod, pieAddMethod;

        static bool IsOvenFuel(ItemStack st) =>
            st != null && st.Collectible.Attributes != null && st.Collectible.Attributes["isClayOvenFuel"].AsBool(false);

        /// <summary>Something the oven bakes further: it has a next stage, is not done (perfect or charred), a pie has its fillings.</summary>
        static bool Bakeable(ItemStack st)
        {
            if (st == null) return false;
            BakingProperties bp = BakingProperties.ReadFrom(st);
            if (bp == null || string.IsNullOrEmpty(bp.ResultCode)) return false;
            if (st.Attributes.HasAttribute("bakeable") && !st.Attributes.GetBool("bakeable", true)) return false;
            string path = st.Collectible.Code.Path;
            return !path.EndsWith("-perfect", StringComparison.Ordinal) && !path.EndsWith("-charred", StringComparison.Ordinal);
        }

        static bool Baked(ItemStack st)
        {
            string path = st == null ? "" : st.Collectible.Code.Path;
            return path.EndsWith("-perfect", StringComparison.Ordinal) || path.EndsWith("-charred", StringComparison.Ordinal);
        }

        /// <summary>A pie in one piece (not a slice), raw or baked.</summary>
        static bool WholePie(ItemStack st) => st != null && st.Collectible is BlockPie && st.Attributes.GetAsInt("pieSize", 0) > 1;

        static bool PiePart(ItemStack st, string part)
        {
            JsonObject ip = st == null || st.Collectible.Attributes == null ? null : st.Collectible.Attributes["inPieProperties"];
            return ip != null && ip.Exists && string.Equals(ip["partType"].AsString(""), part, StringComparison.OrdinalIgnoreCase);
        }

        /// <summary>The block to use: at=[x,y,z] under the order's key, else the nearest within 16 m; null when there is none.</summary>
        BlockPos BlockToUse(JObject o, string key, System.Func<Block, bool> match, string name)
        {
            var a = o[key] as JArray;
            if (a != null && a.Count >= 3)
            {
                var p = new BlockPos((int)a[0], (int)a[1], (int)a[2], 0);
                if (!match(sapi.World.BlockAccessor.GetBlock(p))) throw new TaskFail("no " + name + " at " + P(p));
                return p;
            }
            foreach (BlockPos p in FindBlocks(bot.ServerPos.XYZ, 16, 6, match, 1)) return p;
            return null;
        }

        /// <summary>A lock or a claim on a block the bot would use (a player could not either).</summary>
        string UseCheck(BlockPos pos, JObject o, string name)
        {
            string why = UseBlocked(pos, ForPlayer(o));
            return why == null ? null : why.Replace("the rack at", "the " + name + " at");
        }

        // ---- quern ----

        /// <summary>
        /// grind what=grain-spelt [n=] [quern=[x,y,z]]: into the quern's input, turned by hand (4 s a piece) as a player
        /// holds the right button on it, the flour (or salt, bone meal, flint powder) out into the bag. A quern turned by a
        /// windmill grinds by itself: the bot only puts in and waits.
        /// </summary>
        IEnumerable<object> GrindSkill(JObject o)
        {
            string what = What(o, "grain");
            System.Func<ItemStack, bool> named = Matcher(what);
            System.Func<ItemStack, bool> match = st => named(st) && st.Collectible.GetGrindingProperties(sapi.World, st) != null;
            int n = (int?)o["n"] ?? Math.Max(1, CountCarried(match));
            n = Math.Max(1, Math.Min(64, n));
            BlockPos qp = BlockToUse(o, "quern", b => b is BlockQuern, "quern");
            if (qp == null) throw new TaskFail("no quern within 16 m (quern=[x,y,z]); it is made of 2 sticks and 4 stone blocks of granite, andesite, basalt or peridotite with a hammer and a chisel");
            string blocked = UseCheck(qp, o, "quern");
            if (blocked != null) throw new TaskFail(blocked);
            bool resume = (bool?)o["resume"] ?? false;
            // Resume is a remaining OUTPUT quota, including what is already in
            // this quern. Only the known one-grain/one-flour recipe uses it.
            if (resume && !what.StartsWith("grain-")) throw new TaskFail("resume grind needs an exact grain kind, e.g. grain-spelt");
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var be = ba.GetBlockEntity(qp) as BlockEntityQuern;
            if (be == null) throw new TaskFail("the quern at " + P(qp) + " has no inside (block entity)");
            foreach (object s in ReachToUse(qp)) yield return s;
            if (!be.InputSlot.Empty && !match(be.InputSlot.Itemstack)) throw new TaskFail("the quern holds something else to grind: " + CodeOf(be.InputSlot));
            int stocked = 0;
            if (resume)
            {
                if (!be.OutputSlot.Empty && be.OutputSlot.Itemstack.Collectible.Code.Path != "flour-" + what.Substring(6))
                    throw new TaskFail("the quern holds another output: " + CodeOf(be.OutputSlot));
                stocked = be.InputSlot.StackSize + be.OutputSlot.StackSize;
                if (stocked > n) throw new TaskFail("quern remainder exceeds requested output; inspect before resuming");
            }
            int add = resume ? n - stocked : n;
            if (add > 0) foreach (object s in Gather(what + " (something a quern grinds)", match, add)) yield return s;
            var top = new Vec3d(qp.X + 0.5, qp.Y + 0.7, qp.Z + 0.5);
            FaceTowards(top);
            var got = new Dictionary<string, int>();
            TakeQuernOutput(be, got);               // what lies in its output first, as a player empties it
            if (!be.InputSlot.Empty && !match(be.InputSlot.Itemstack)) throw new TaskFail("the quern holds something else to grind: " + CodeOf(be.InputSlot));
            PlayAnim("interactstatic");
            yield return 0.4;
            StopAnim("interactstatic");
            int put = 0;
            for (int i = 0; i < bag.Count && put < add; i++)
            {
                if (bag[i].Empty || !match(bag[i].Itemstack)) continue;
                put += bag[i].TryPutInto(sapi.World, be.InputSlot, add - put);
                bag[i].MarkDirty();
            }
            SaveBag();
            be.MarkDirty(true);
            if (be.InputSlot.Empty)
            {
                if (!resume || got.Count == 0) throw new TaskFail("the quern took none of the " + what);
                job.Status = "recovered quern output " + Summary(got) + "; " + CarriedText();
                yield break;
            }
            int pieces = be.InputSlot.StackSize;
            if (quernAutomatedField == null)
            {
                quernAutomatedField = typeof(BlockEntityQuern).GetField("automated", BindingFlags.NonPublic | BindingFlags.Instance);
                quernPlayersField = typeof(BlockEntityQuern).GetField("quantityPlayersGrinding", BindingFlags.NonPublic | BindingFlags.Instance);
                quernUpdateMethod = typeof(BlockEntityQuern).GetMethod("updateGrindingState", BindingFlags.NonPublic | BindingFlags.Instance);
            }
            bool automated = quernAutomatedField != null && (bool)quernAutomatedField.GetValue(be);
            if (!automated && quernPlayersField == null) throw new TaskFail("this game's quern cannot be turned by the mod (no quantityPlayersGrinding)");
            Progress((automated ? "the windmill grinds " : "grinding ") + pieces + " " + CodeOf(be.InputSlot) + " at " + P(qp));
            double until = Seconds + pieces * 4.5 + 15;
            double nextSound = 0, stillSince = -1;
            try
            {
                if (!automated) TurnQuern(be, true);
                while (Seconds < until && !be.InputSlot.Empty)
                {
                    be = ba.GetBlockEntity(qp) as BlockEntityQuern;
                    if (be == null) throw new TaskFail("the quern at " + P(qp) + " is gone");
                    if (!automated)
                    {
                        // The hand on the stone's handle, round and round: the game counts the bot as one player turning it.
                        TurnQuern(be, true);
                        FaceTowards(top);
                        PlayAnim("interactstatic");
                        if (Seconds >= nextSound)
                        {
                            sapi.World.PlaySoundAt(QuernSound, qp.X + 0.5, qp.Y + 0.5, qp.Z + 0.5, null, true, 16f, 0.7f);
                            nextSound = Seconds + 2.2;
                        }
                    }
                    else if (be.GrindSpeed <= 0)
                    {
                        if (stillSince < 0) stillSince = Seconds;
                        if (Seconds - stillSince > 30) throw new TaskFail("the windmill does not turn the quern at " + P(qp) + " (no wind?); " + be.InputSlot.StackSize + " left in it");
                    }
                    else stillSince = -1;
                    // A full output stack stops the quern: take it out on the way.
                    if (!be.OutputSlot.Empty && be.OutputSlot.StackSize >= be.OutputSlot.Itemstack.Collectible.MaxStackSize) TakeQuernOutput(be, got);
                    yield return 0.5;
                }
            }
            finally
            {
                // Never left turning: the game would grind on by itself until a player turned it again.
                var q = ba.GetBlockEntity(qp) as BlockEntityQuern;
                if (!automated && q != null) TurnQuern(q, false);
                StopAnim("interactstatic");
            }
            be = ba.GetBlockEntity(qp) as BlockEntityQuern;
            if (be != null) TakeQuernOutput(be, got);
            string left = be != null && !be.InputSlot.Empty ? "; " + be.InputSlot.StackSize + " " + CodeOf(be.InputSlot) + " still in the quern" : "";
            // What the bag had no room for stays in the quern's output (TakeQuernOutput): said so, not «into nothing» (16.11
            // «Проба» Марфа: 64 limestone «ground into nothing» with the bag full — the 64 lime lay in the quern's output).
            if (be != null && !be.OutputSlot.Empty)
                left += "; my bag is full: " + be.OutputSlot.StackSize + " " + CodeOf(be.OutputSlot) + " left in the quern's output (take it when there is room)";
            job.Status = "ground " + (pieces - (be != null ? be.InputSlot.StackSize : 0)) + " into " + (got.Count == 0 ? (be != null && !be.OutputSlot.Empty ? "the quern's output" : "nothing") : Summary(got))
                + " at " + P(qp) + left + "; " + CarriedText();
        }

        void TurnQuern(BlockEntityQuern be, bool on)
        {
            if (quernPlayersField == null) return;
            if ((int)quernPlayersField.GetValue(be) == (on ? 1 : 0)) return;
            quernPlayersField.SetValue(be, on ? 1 : 0);
            if (quernUpdateMethod != null) quernUpdateMethod.Invoke(be, null);
        }

        void TakeQuernOutput(BlockEntityQuern be, Dictionary<string, int> got)
        {
            if (be.OutputSlot.Empty) return;
            ItemStack st = be.OutputSlot.TakeOutWhole();
            be.OutputSlot.MarkDirty();
            be.MarkDirty(true);
            Count(got, CodeOf(st), st.StackSize);
            ItemStack rest = PutInBag(st);
            if (rest != null)
            {
                Count(got, CodeOf(rest), -rest.StackSize);
                be.OutputSlot.Itemstack = rest;         // no room in the bag: it stays in the quern
                be.OutputSlot.MarkDirty();
            }
            sapi.World.PlaySoundAt(CollectSound, bot, null, true, 12, 0.6f);
        }

        static void Count(Dictionary<string, int> got, string code, int n)
        {
            if (code == null || n == 0) return;
            int c;
            got.TryGetValue(code, out c);
            if (c + n <= 0) got.Remove(code);
            else got[code] = c + n;
        }

        // ---- water ----

        /// <summary>Litres of fresh water in a container stack (a bucket, a jug, a bowl).</summary>
        static float WaterIn(ItemStack st)
        {
            var lc = st == null ? null : st.Collectible as BlockLiquidContainerBase;
            if (lc == null) return 0;
            ItemStack c = lc.GetContent(st);
            if (c == null || c.Collectible.Code.Path != "waterportion") return 0;
            return lc.GetCurrentLitres(st);
        }

        /// <summary>A container that takes fresh water: empty, or with fresh water and room for more.</summary>
        static bool WaterContainer(ItemStack st)
        {
            var lc = st == null ? null : st.Collectible as BlockLiquidContainerBase;
            if (lc == null || st.Collectible is BlockCookingContainer) return false;
            ItemStack c = lc.GetContent(st);
            return c == null || c.Collectible.Code.Path == "waterportion";
        }

        /// <summary>
        /// water [what=bucket|jug|bowl] [at=[x,y,z]]: fills a container from the bag with fresh water at the nearest pond or
        /// river bank within 32 m, as a player right-clicks the water with it (not salt water).
        /// </summary>
        IEnumerable<object> WaterSkill(JObject o)
        {
            if ((bool?)o["pour"] ?? false)
            {
                foreach (object step in PourWater(o)) yield return step;
                yield break;
            }
            if ((bool?)o["open"] ?? false)
            {
                var opened = new BlockPos[1];
                foreach (object step in ReachFreshWater(o, opened, 32)) yield return step;
                job.Status = "fresh water accessible from dry land at " + P(opened[0]);
                yield break;
            }
            string what = (string)o["what"];
            System.Func<ItemStack, bool> named = what == null ? (System.Func<ItemStack, bool>)(st => st != null) : Matcher(what);
            System.Func<ItemStack, bool> usable = st => named(st) && WaterContainer(st)
                && ((BlockLiquidContainerBase)st.Collectible).GetCurrentLitres(st) < ((BlockLiquidContainerBase)st.Collectible).CapacityLitres;
            if (CountCarried(usable) == 0)
            {
                foreach (object s in Gather(what ?? "a bucket, jug or bowl for water", usable, 1)) yield return s;
            }
            // The biggest one first: a bucket holds ten doughs' water.
            ItemSlot vessel = null;
            float cap = 0;
            var carried = new List<ItemSlot> { bot.RightHandItemSlot, bot.LeftHandItemSlot };
            for (int i = 0; i < bag.Count; i++) carried.Add(bag[i]);
            foreach (ItemSlot slot in carried)
            {
                if (slot.Empty || !usable(slot.Itemstack)) continue;
                float c = ((BlockLiquidContainerBase)slot.Itemstack.Collectible).CapacityLitres;
                if (c > cap) { cap = c; vessel = slot; }
            }
            if (vessel == null) throw new TaskFail("no container for water in my bag or hands (a wooden bucket, a fired jug or bowl)");
            var source = new BlockPos[1];
            foreach (object step in ReachFreshWater(o, source, 32)) yield return step;
            BlockPos water = source[0];
            FaceTowards(new Vec3d(water.X + 0.5, water.Y + 0.6, water.Z + 0.5));
            PlayAnim("interactstatic");
            try { yield return 0.6; }
            finally { StopAnim("interactstatic"); }
            // Cancellation during movement/animation must leave the vessel in a saved inventory.
            if (vessel.Empty || !usable(vessel.Itemstack)) throw new TaskFail("the water container changed while I walked");
            if (!PondSurface(water, false)) throw new TaskFail("the water is no longer open; the container stays with me");
            var lc = (BlockLiquidContainerBase)vessel.Itemstack.Collectible;
            var one = new DummySlot(vessel.TakeOut(1));
            bool ok = false;
            string filled = null;
            float litres = 0;
            try
            {
                ok = lc.TryFillFromBlock(one, bot, water);
                filled = CodeOf(one.Itemstack);
                litres = WaterIn(one.Itemstack);
            }
            finally
            {
                ItemStack rest = PutInBag(one.Itemstack);
                if (rest != null) sapi.World.SpawnItemEntity(rest, bot.ServerPos.XYZ.AddCopy(0, 0.5, 0));
                vessel.MarkDirty();
                SyncGear();
                SaveBag();
            }
            if (!ok) throw new TaskFail("the water at " + P(water) + " did not go into the " + filled);
            sapi.World.PlaySoundAt(WaterFillSound, water, 0, null);
            job.Status = "filled a " + filled + " with fresh water at " + P(water) + " (" + litres + " l); " + CarriedText();
        }

        // ---- dough ----

        /// <summary>
        /// dough [what=flour-spelt] [n=]: a dough of each flour with a litre of fresh water (as the crafting grid does with
        /// a bucket, jug or bowl of water); with too little water, the bot fills its container at the nearest water first.
        /// </summary>
        IEnumerable<object> DoughSkill(JObject o)
        {
            string what = What(o, "flour");
            System.Func<ItemStack, bool> named = Matcher(what);
            System.Func<ItemStack, bool> flour = st => named(st) && st.Collectible.Code.Path.StartsWith("flour-", StringComparison.Ordinal) && DoughOf(st) != null;
            int n = (int?)o["n"] ?? Math.Max(1, CountCarried(flour));
            n = Math.Max(1, Math.Min(32, n));
            foreach (object s in Gather(what + " (flour)", flour, n)) yield return s;
            System.Func<ItemStack, bool> withWater = st => WaterIn(st) >= 1f;
            int made = 0;
            string doughCode = null;
            while (made < n)
            {
                if (CountCarried(flour) == 0) break;
                if (BagFind(withWater) < 0)
                {
                    foreach (object s in WaterSkill(new JObject())) yield return s;
                    if (BagFind(withWater) < 0) throw new TaskFail("no water for the dough");
                }
                int wi = BagFind(withWater);
                int fi = BagFind(flour);
                if (fi < 0)
                {
                    Unequip();
                    fi = BagFind(flour);
                    if (fi < 0) break;
                }
                ItemStack dough = DoughOf(bag[fi].Itemstack);
                PlayAnim("interactstatic");
                yield return 0.8;
                StopAnim("interactstatic");
                // The grid's own way with the water: a litre (100 portions) out of the container, the container stays.
                var lc = (BlockLiquidContainerBase)bag[wi].Itemstack.Collectible;
                ItemStack taken = lc.TryTakeContent(bag[wi].Itemstack, 100);
                if (taken == null || taken.StackSize < 100) throw new TaskFail("the water would not come out of the " + CodeOf(bag[wi]));
                bag[wi].MarkDirty();
                bag[fi].TakeOut(1);
                bag[fi].MarkDirty();
                sapi.World.PlaySoundAt(DoughSound, bot, null, true, 12, 0.5f);
                doughCode = CodeOf(dough);
                ItemStack rest = PutInBag(dough);
                if (rest != null) sapi.World.SpawnItemEntity(rest, bot.ServerPos.XYZ.Add(0, 0.5, 0));
                made++;
                SaveBag();
                if (made % 4 == 0) Progress("made " + made + " " + doughCode);
            }
            if (made == 0) throw new TaskFail("made no dough (" + CarriedText() + ")");
            job.Status = "made " + made + " " + doughCode + "; " + CarriedText();
        }

        /// <summary>The dough a flour makes (dough-spelt of flour-spelt), or null.</summary>
        ItemStack DoughOf(ItemStack flourStack)
        {
            string type = flourStack.Collectible.Variant["type"] ?? flourStack.Collectible.Code.Path.Substring("flour-".Length);
            Item d = sapi.World.GetItem(new AssetLocation("game:dough-" + type));
            return d == null ? null : new ItemStack(d);
        }

        // ---- the clay oven ----

        BlockEntityOven OvenAt(BlockPos p) => sapi.World.BlockAccessor.GetBlockEntity(p) as BlockEntityOven;

        static int OvenBakeables(BlockEntityOven be)
        {
            int n = 0;
            for (int i = 0; i < 4; i++) if (!be.Inventory[i].Empty && !IsOvenFuel(be.Inventory[i].Itemstack)) n++;
            return n;
        }

        string OvenText(BlockEntityOven be)
        {
            var parts = new List<string>();
            for (int i = 0; i < 4; i++) if (!be.Inventory[i].Empty) parts.Add(CodeOf(be.Inventory[i]) + (be.Inventory[i].StackSize > 1 ? " x" + be.Inventory[i].StackSize : ""));
            return "oven " + (int)be.ovenTemperature + " °C" + (be.IsBurning ? ", burning" : "") + (parts.Count > 0 ? ", in it: " + string.Join(", ", parts.ToArray()) : ", empty");
        }

        /// <summary>Out of the oven into the bag (the game's TryTake needs a player).</summary>
        void TakeFromOven(BlockEntityOven be, int i, Dictionary<string, int> got)
        {
            ItemStack st = be.Inventory[i].TakeOutWhole();
            be.Inventory[i].MarkDirty();
            be.MarkDirty(true);
            if (st == null) return;
            if (got != null) Count(got, CodeOf(st), st.StackSize);
            ItemStack rest = PutInBag(st);
            if (rest != null) sapi.World.SpawnItemEntity(rest, bot.ServerPos.XYZ.Add(0, 0.5, 0));
            sapi.World.PlaySoundAt(CollectSound, bot, null, true, 12, 0.6f);
        }

        /// <summary>Firewood in (3 to 6: more gets it hotter for longer), the fire lit, and waits until it has burnt down.</summary>
        IEnumerable<object> HeatOven(BlockPos op, int wood)
        {
            BlockEntityOven be = OvenAt(op);
            if (ovenAddFuelMethod == null)
            {
                ovenAddFuelMethod = typeof(BlockEntityOven).GetMethod("TryAddFuel", BindingFlags.NonPublic | BindingFlags.Instance);
                ovenPutMethod = typeof(BlockEntityOven).GetMethod("TryPut", BindingFlags.NonPublic | BindingFlags.Instance);
            }
            if (ovenAddFuelMethod == null) throw new TaskFail("this game's oven takes no fuel from the mod (no TryAddFuel)");
            int need = Math.Max(0, wood - (be.HasFuel ? be.FuelSlot.StackSize : 0));
            if (need > 0)
            {
                foreach (object s in Gather("firewood", IsOvenFuel, need)) yield return s;
                foreach (object s in ReachToUse(op)) yield return s;
            }
            be = OvenAt(op);
            while (be != null && (!be.HasFuel || be.FuelSlot.StackSize < wood))
            {
                ItemStack one = TakeOut(IsOvenFuel, 1);
                if (one == null) break;
                var slot = new DummySlot(one);
                bool ok = (bool)ovenAddFuelMethod.Invoke(be, new object[] { slot });
                if (!slot.Empty)
                {
                    ItemStack back = PutInBag(slot.Itemstack);
                    if (back != null) sapi.World.SpawnItemEntity(back, bot.ServerPos.XYZ.Add(0, 0.5, 0));
                }
                if (!ok) break;
                be.MarkDirty(true);
                FaceTowards(new Vec3d(op.X + 0.5, op.Y + 0.4, op.Z + 0.5));
                PlayAnim("interactstatic");
                sapi.World.PlaySoundAt(PlanksSound, op, -0.5, null);
                yield return 0.35;
                StopAnim("interactstatic");
            }
            if (be == null || !be.HasFuel) throw new TaskFail("the oven took no firewood (" + (be == null ? "it is gone" : OvenText(be)) + ")");
            int logs = be.FuelSlot.StackSize;
            if (logs < 3) Progress("only " + logs + " firewood in the oven: it will hardly get hot enough to bake");
            bool lit = false;
            BlockEntityOven oven = be;
            foreach (object s in Ignite(op, () => oven.CanIgnite() && oven.TryIgnite(), ok => lit = ok)) yield return s;
            if (!lit && !oven.IsBurning) throw new TaskFail("the oven's fire would not catch");
            Progress("the oven burns " + logs + " firewood, about a minute; things go in once it has burnt down");
            double until = Seconds + 120;
            while (Seconds < until)
            {
                be = OvenAt(op);
                if (be == null) throw new TaskFail("the clay oven at " + P(op) + " is gone");
                if (!be.IsBurning) break;
                FaceTowards(new Vec3d(op.X + 0.5, op.Y + 0.4, op.Z + 0.5));
                yield return 1.0;
            }
        }

        /// <summary>
        /// bake [what=dough|pie|bread-*-partbaked] [n=] [oven=[x,y,z]] [wood=5]: bakes in a clay oven as the handbook says:
        /// firewood in, light it, and once the fire has burnt down, the dough (up to four at once) or one pie in; what is
        /// done comes out at once (perfect lasts some 25 s), more goes in while the oven is hot, and it is heated again
        /// when it cools. The bot stays by the oven until all is baked.
        /// </summary>
        IEnumerable<object> BakeSkill(JObject o)
        {
            string what = What(o, "dough");
            if (what == "bread") what = "dough";
            System.Func<ItemStack, bool> named = Matcher(what);
            System.Func<ItemStack, bool> match = st => named(st) && Bakeable(st);
            int n = (int?)o["n"] ?? Math.Max(1, CountCarried(match));
            n = Math.Max(1, Math.Min(32, n));
            int wood = Math.Max(3, Math.Min(6, (int?)o["wood"] ?? 5));
            BlockPos op = BlockToUse(o, "oven", b => b is BlockClayOven, "clay oven");
            if (op == null) throw new TaskFail("no clay oven within 16 m (oven=[x,y,z]); it is formed of about 70 fire clay: form what=clayoven clay=fire");
            string blocked = UseCheck(op, o, "clay oven");
            if (blocked != null) throw new TaskFail(blocked);
            bool resume = (bool?)o["resume"] ?? false;
            bool resumePie=resume && what=="pie";
            if (resume && !resumePie && !what.StartsWith("dough-")) throw new TaskFail("resume bake needs an exact dough kind or pie");
            string resumedBread = resume && !resumePie ? "bread-" + what.Substring(6) + "-" : "";
            if (resume && !resumePie) match = st => Bakeable(st) && (named(st) || st.Collectible.Code.Path == resumedBread + "partbaked");
            BlockEntityOven first = OvenAt(op);
            if (first == null) throw new TaskFail("the clay oven at " + P(op) + " has no inside (block entity)");
            // Someone else's baking stays theirs: only the same kind of thing as ours is taken to be ours (a bake broken off).
            int stocked = 0;
            for (int i = 0; i < 4; i++)
            {
                ItemSlot s0 = first.Inventory[i];
                if (s0.Empty || IsOvenFuel(s0.Itemstack)) continue;
                string kind = s0.Itemstack.Collectible.Code.Path.Split('-')[0];
                bool ours = named(s0.Itemstack) || (what == "dough" && kind == "bread") || (what == "pie" && kind == "pie")
                    || (resume && !resumePie && s0.Itemstack.Collectible.Code.Path.StartsWith(resumedBread));
                if (!ours) throw new TaskFail("the clay oven at " + P(op) + " bakes something else: " + OvenText(first));
                stocked += s0.StackSize;
            }
            if (resume && stocked > n) throw new TaskFail("oven remainder exceeds requested output; inspect before resuming");
            int add = resume ? n - stocked : n;
            if (add > 0) foreach (object s in Gather(what + " (something an oven bakes)", match, add)) yield return s;
            if (ovenPutMethod == null)
            {
                ovenAddFuelMethod = typeof(BlockEntityOven).GetMethod("TryAddFuel", BindingFlags.NonPublic | BindingFlags.Instance);
                ovenPutMethod = typeof(BlockEntityOven).GetMethod("TryPut", BindingFlags.NonPublic | BindingFlags.Instance);
            }
            if (ovenPutMethod == null) throw new TaskFail("this game's oven takes nothing from the mod (no TryPut)");
            foreach (object s in ReachToUse(op)) yield return s;
            var got = new Dictionary<string, int>();
            int toPut = add, heats = 0;
            double deadline = Seconds + 25 * 60;
            var face = new Vec3d(op.X + 0.5, op.Y + 0.4, op.Z + 0.5);
            while (true)
            {
                BlockEntityOven be = OvenAt(op);
                if (be == null) throw new TaskFail("the clay oven at " + P(op) + " is gone");
                if (Seconds > deadline) throw new TaskFail("baking took over 25 minutes: " + OvenText(be) + "; baked " + (got.Count == 0 ? "nothing" : Summary(got)));
                FaceTowards(face);
                // What is done comes out at once: "perfect" lasts some 25 s, then it chars.
                for (int i = 0; i < 4; i++)
                {
                    if (!be.Inventory[i].Empty && !IsOvenFuel(be.Inventory[i].Itemstack) && Baked(be.Inventory[i].Itemstack)) TakeFromOven(be, i, got);
                }
                int inOven = OvenBakeables(be);
                int left = Math.Min(toPut, CountCarried(match));
                if (inOven == 0 && left == 0) break;
                if (be.IsBurning)
                {
                    yield return 1.0;
                    continue;
                }
                float t = be.ovenTemperature;
                if (inOven > 0 && t < OvenCold)
                {
                    // Too cool to go on: out with them (they keep their stage), heat it again, back in.
                    Progress("the oven cooled to " + (int)t + " °C: taking the things out to heat it again");
                    for (int i = 0; i < 4; i++) if (!be.Inventory[i].Empty && !IsOvenFuel(be.Inventory[i].Itemstack)) TakeFromOven(be, i, null);
                    toPut += inOven;
                    continue;
                }
                if (be.HasFuel || (inOven == 0 && t < OvenHot))
                {
                    if (++heats > 4) throw new TaskFail("heated the oven four times and still not done: " + OvenText(be));
                    foreach (object s in HeatOven(op, wood)) yield return s;
                    continue;
                }
                if (left > 0 && t >= OvenHot)
                {
                    // In, one at a time as with the right click: up to four loaves, or one pie into an empty oven.
                    bool any = false;
                    while (left > 0)
                    {
                        ItemStack one = TakeOut(match, 1);
                        if (one == null) break;
                        var slot = new DummySlot(one);
                        bool ok = (bool)ovenPutMethod.Invoke(be, new object[] { slot });
                        if (!slot.Empty)
                        {
                            ItemStack back = PutInBag(slot.Itemstack);
                            if (back != null) sapi.World.SpawnItemEntity(back, bot.ServerPos.XYZ.Add(0, 0.5, 0));
                        }
                        if (!ok) break;
                        any = true;
                        toPut--;
                        left--;
                        PlayAnim("interactstatic");
                        yield return 0.35;
                        StopAnim("interactstatic");
                    }
                    if (any)
                    {
                        be.MarkDirty(true);
                        Progress(OvenText(be));
                    }
                }
                yield return 0.5;
            }
            BlockEntityOven last = OvenAt(op);
            job.Status = "baked " + (got.Count == 0 ? "nothing" : Summary(got)) + " in the clay oven at " + P(op)
                + (last != null ? " (" + (int)last.ovenTemperature + " °C now)" : "") + "; " + CarriedText();
        }

        // ---- pies ----

        /// <summary>A table to form a pie on (pieFormingSurface) with room on top, or one with an unfinished raw pie on it.</summary>
        BlockPos PieTable(JObject o)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            System.Func<Block, bool> surface = b => b.Attributes != null && b.Attributes["pieFormingSurface"].AsBool(false);
            System.Func<BlockPos, bool, bool> free = (p, rawOk) =>
            {
                Block up = ba.GetBlock(p.UpCopy());
                if (up is BlockPie) return rawOk && ((BlockPie)up).State == "raw";
                return up.Replaceable >= 6000 && ba.GetBlock(p.UpCopy(), BlockLayersAccess.Fluid).Id == 0;
            };
            var a = o["table"] as JArray;
            if (a != null && a.Count >= 3)
            {
                // A raw pie on the table named in the order is finished: a pie the bot left unfinished (or was asked to finish).
                var p = new BlockPos((int)a[0], (int)a[1], (int)a[2], 0);
                if (!surface(ba.GetBlock(p))) throw new TaskFail("no table at " + P(p) + " (a pie is formed on a table)");
                if (!free(p, true)) throw new TaskFail("something stands on the table at " + P(p));
                return p;
            }
            // Otherwise a free table: a raw pie on a table may be a player's work in progress.
            foreach (BlockPos p in FindBlocks(bot.ServerPos.XYZ, 16, 6, surface, 12))
            {
                if (free(p, false)) return p;
            }
            return null;
        }

        /// <summary>
        /// pie fill=fruit-redapple | fill=vegetable-cabbage,redmeat-raw [top=true] [crust=full|square|diagonal|slit]
        /// [dough=dough-spelt] [table=[x,y,z]] [bake=true] [oven=…]: two dough on a table, four fillings of two each (fruit
        /// goes with fruit; vegetables, beans, meat and fish together; cheese with cheese), a top crust of two dough, the
        /// pie off the table into the bag and (bake=true) into the clay oven. A raw pie left unfinished on the table named
        /// in table= is finished (an unnamed table with a pie on it may be a player's work).
        /// </summary>
        IEnumerable<object> PieSkill(JObject o)
        {
            var fills = new List<string>();
            JToken ft = o["fill"];
            if (ft is JArray)
            {
                foreach (JToken t in (JArray)ft) if (((string)t ?? "").Trim().Length > 0) fills.Add(((string)t).Trim());
            }
            else if (ft != null)
            {
                foreach (string s in ((string)ft).Split(',')) if (s.Trim().Length > 0) fills.Add(s.Trim());
            }
            if (fills.Count == 0) throw new TaskFail("fill=what goes into the pie: 2 for each of the 4 places, e.g. fill=fruit-redapple, or fill=vegetable-cabbage,redmeat-raw");
            if (fills.Count > 4) throw new TaskFail("a pie has 4 filling places");
            var pattern = fills.ToArray();
            while (fills.Count < 4) fills.Add(pattern[fills.Count % pattern.Length]);
            bool top = (bool?)o["top"] ?? true;
            string doughWhat = (string)o["dough"] ?? "dough-";
            var check = CheckPie(fills, doughWhat == "dough-" ? "dough-spelt" : doughWhat, top);
            if ((bool?)o["check"] ?? false) { job.Status=check.ToString(Newtonsoft.Json.Formatting.None); yield break; }
            if (!(bool)check["valid"]) throw new TaskFail((string)check["reason"]);
            System.Func<ItemStack, bool> dnamed = Matcher(doughWhat);
            System.Func<ItemStack, bool> dough = st => dnamed(st) && PiePart(st, "Crust");
            IBlockAccessor ba = sapi.World.BlockAccessor;
            BlockPos table = PieTable(o);
            if (table == null) throw new TaskFail("no table within 16 m with room on it (a pie is formed on a table: 7 planks)");
            BlockPos at = table.UpCopy();
            string blocked = WorkBlocked(at, ForPlayer(o));
            if (blocked != null) throw new TaskFail(blocked);
            var raw = sapi.World.GetBlock(new AssetLocation("game:pie-raw")) as BlockPie;
            if (raw == null) throw new TaskFail("the game has no pie-raw block");
            bool goOn = ba.GetBlock(at) is BlockPie;
            // What the pie still needs, gathered first (from the chests within 16 m).
            var unfinished = goOn ? ba.GetBlockEntity(at) as BlockEntityPie : null;
            var existing = unfinished == null ? null : ((BlockPie)unfinished.Inventory[0].Itemstack.Collectible).GetContents(sapi.World,unfinished.Inventory[0].Itemstack);
            for(int k=0;k<4;k++)
                if(existing != null && existing.Length>k+1 && existing[k+1]!=null && !Matcher(fills[k])(existing[k+1]))
                    throw new TaskFail("unfinished pie contains another filling at place "+(k+1)+"; inspect it before resuming");
            int doughNeed = (goOn ? 0 : 2) + (top && !(unfinished?.HasCrust ?? false) ? 2 : 0);
            if (doughNeed > 0)
            {
                foreach (object s in Gather("dough", dough, doughNeed)) yield return s;
            }
            var need = new Dictionary<string, int>();
            for(int k=0;k<4;k++) if(existing==null || existing.Length<=k+1 || existing[k+1]==null) Count(need,fills[k],2);
            foreach (var kv in need)
            {
                System.Func<ItemStack, bool> m = Matcher(kv.Key);
                foreach (object s in Gather(kv.Key + " (a pie filling)", st => m(st) && PiePart(st, "Filling"), kv.Value)) yield return s;
            }
            foreach (object s in ReachToUse(table)) yield return s;
            var face = new Vec3d(at.X + 0.5, at.Y + 0.1, at.Z + 0.5);
            FaceTowards(face);
            if (!goOn)
            {
                // The base: two dough on the table (the game's ItemDough → BlockPie.TryPlacePie needs a player's hand).
                ItemStack two = TakeOut(dough, 2);
                if (two == null || two.StackSize < 2)
                {
                    if (two != null) PutInBag(two);
                    throw new TaskFail("I need 2 dough for the pie's base");
                }
                PlayAnim("interactstatic");
                yield return 0.6;
                StopAnim("interactstatic");
                var pieStack = new ItemStack(raw);
                raw.SetContents(pieStack, new ItemStack[] { two, null, null, null, null, null });
                pieStack.Attributes.SetInt("pieSize", 4);
                pieStack.Attributes.SetBool("bakeable", false);
                ba.SetBlock(raw.BlockId, at, pieStack);
                sapi.World.PlaySoundAt(DoughSound, at, 0, null);
            }
            var pbe = ba.GetBlockEntity(at) as BlockEntityPie;
            if (pbe == null || pbe.Inventory[0].Empty)
            {
                if (!goOn && pbe == null) ba.SetBlock(0, at);
                throw new TaskFail("the pie's base did not come out on the table at " + P(table));
            }
            if (pieAddMethod == null) pieAddMethod = typeof(BlockEntityPie).GetMethod("TryAddIngredientFrom", BindingFlags.NonPublic | BindingFlags.Instance);
            if (pieAddMethod == null) throw new TaskFail("this game's pie takes nothing from the mod (no TryAddIngredientFrom)");
            BlockPie pieBlock = (BlockPie)pbe.Inventory[0].Itemstack.Collectible;
            for (int k = 0; k < 4; k++)
            {
                ItemStack[] cont = pieBlock.GetContents(sapi.World, pbe.Inventory[0].Itemstack);
                if (cont != null && cont.Length > k + 1 && cont[k + 1] != null) continue;      // filled before (an unfinished pie)
                System.Func<ItemStack, bool> m = Matcher(fills[k]);
                ItemStack two = TakeOut(st => m(st) && PiePart(st, "Filling"), 2);
                if (two == null || two.StackSize < 2)
                {
                    if (two != null) PutInBag(two);
                    throw new TaskFail("I need 2 " + fills[k] + " for the filling place " + (k + 1) + "; the raw pie waits on the table at " + P(table) + " (pie table=[" + table.X + "," + table.Y + "," + table.Z + "] fill=... finishes it)");
                }
                var slot = new DummySlot(two);
                bool ok = (bool)pieAddMethod.Invoke(pbe, new object[] { slot, null });
                if (!slot.Empty) PutInBag(slot.Itemstack);
                if (!ok)
                {
                    throw new TaskFail("the pie would not take " + fills[k] + " at place " + (k + 1)
                        + " (fruit goes with fruit; vegetables, beans, raw meat and fish together; cheese with cheese); the raw pie waits on the table at " + P(table) + " (pie table=[" + table.X + "," + table.Y + "," + table.Z + "] fill=... finishes it)");
                }
                pbe.MarkDirty(true);
                PlayAnim("interactstatic");
                yield return 0.5;
                StopAnim("interactstatic");
            }
            if (top && !pbe.HasCrust)
            {
                ItemStack two = TakeOut(dough, 2);
                if (two != null && two.StackSize >= 2)
                {
                    var slot = new DummySlot(two);
                    pieAddMethod.Invoke(pbe, new object[] { slot, null });
                    if (!slot.Empty) PutInBag(slot.Itemstack);
                    string want = (string)o["crust"];
                    for (int c = 0; c < 4 && want != null && pbe.Inventory[0].Itemstack.Attributes.GetAsString("topCrustType", "full") != want; c++)
                    {
                        BlockPie.CycleTopCrustType(pbe.Inventory[0].Itemstack);
                    }
                    pbe.MarkDirty(true);
                    PlayAnim("interactstatic");
                    yield return 0.5;
                    StopAnim("interactstatic");
                }
                else if (two != null) PutInBag(two);
            }
            pbe.Inventory[0].Itemstack.Attributes.SetBool("bakeable", pbe.HasAllFilling);
            // Off the table with an empty hand, as a player picks it up (the game's OnInteract needs the player).
            ItemStack made = pbe.Inventory[0].Itemstack;
            pbe.Inventory[0].Itemstack = null;
            ba.SetBlock(0, at);
            ItemStack rest = PutInBag(made);
            if (rest != null) sapi.World.SpawnItemEntity(rest, bot.ServerPos.XYZ.Add(0, 0.5, 0));
            string name = made.GetName();
            Progress("formed " + name + " on the table at " + P(table));
            if ((bool?)o["bake"] ?? true)
            {
                var bake = new JObject { ["what"] = "pie", ["n"] = 1 };
                if (o["oven"] != null) bake["oven"] = o["oven"];
                if (o["wood"] != null) bake["wood"] = o["wood"];
                if (o["for"] != null) bake["for"] = o["for"];
                foreach (object s in BakeSkill(bake)) yield return s;
                job.Status = "made " + name + "; " + job.Status;
            }
            else job.Status = "made " + name + " (raw); " + CarriedText();
        }

        /// <summary>
        /// slice [n=]: cuts whole baked pies from the bag into four slices each with a knife (the grid's pie slice
        /// recipe: the knife wears by one a cut). Slices are eaten as meals; a whole pie is not.
        /// </summary>
        IEnumerable<object> SliceSkill(JObject o)
        {
            System.Func<ItemStack, bool> whole = st => WholePie(st) && ((BlockPie)st.Collectible).State != "raw";
            int n = (int?)o["n"] ?? CountCarried(whole);
            if (n <= 0) throw new TaskFail("I have no whole baked pie to cut (" + CarriedText() + ")");
            System.Func<ItemStack, bool> knife = Matcher("knife");
            if (!Equip(knife))
            {
                foreach (object s in Fetch("knife")) yield return s;
                if (!Equip(knife)) throw new TaskFail("no knife to cut the pie with");
            }
            int pies = 0, slices = 0;
            for (int k = 0; k < n; k++)
            {
                ItemStack pie = TakeOut(whole, 1);
                if (pie == null) break;
                pies++;
                while (pie != null)
                {
                    PlayAnim("interactstatic");
                    yield return 0.4;
                    StopAnim("interactstatic");
                    ItemStack slice = BlockPie.TakeSlice(ref pie);
                    if (slice == null) break;
                    slices++;
                    ItemStack rest = PutInBag(slice);
                    if (rest != null) sapi.World.SpawnItemEntity(rest, bot.ServerPos.XYZ.Add(0, 0.5, 0));
                    ItemSlot hand = bot.RightHandItemSlot;
                    if (!hand.Empty && knife(hand.Itemstack))
                    {
                        hand.Itemstack.Collectible.DamageItem(sapi.World, bot, hand, 1);
                        hand.MarkDirty();
                    }
                }
            }
            SyncGear();
            SaveBag();
            job.Status = "cut " + pies + " pie" + (pies == 1 ? "" : "s") + " into " + slices + " slices; " + CarriedText();
        }

        /// <summary>Hungry with only whole pies: cuts one into slices on the spot (a knife in the bag or hand), as a player would.</summary>
        bool SliceForFood()
        {
            System.Func<ItemStack, bool> whole = st => WholePie(st) && ((BlockPie)st.Collectible).State != "raw" && !FoodIsReserved(st);
            System.Func<ItemStack, bool> knife = Matcher("knife");
            if (CountCarried(whole) == 0 || CountCarried(knife) == 0) return false;
            ItemStack pie = TakeOut(whole, 1);
            if (pie == null) return false;
            while (pie != null)
            {
                ItemStack slice = BlockPie.TakeSlice(ref pie);
                if (slice == null) break;
                ItemStack rest = PutInBag(slice);
                if (rest != null) sapi.World.SpawnItemEntity(rest, bot.ServerPos.XYZ.Add(0, 0.5, 0));
            }
            int ki = BagFind(knife);
            ItemSlot ks = ki >= 0 ? bag[ki] : (!bot.RightHandItemSlot.Empty && knife(bot.RightHandItemSlot.Itemstack) ? bot.RightHandItemSlot : null);
            if (ks != null && !ks.Empty)
            {
                ks.Itemstack.Collectible.DamageItem(sapi.World, bot, ks, 4);
                ks.MarkDirty();
            }
            SaveBag();
            SyncGear();
            return true;
        }
    }
}
