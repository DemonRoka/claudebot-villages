using System;
using System.Collections.Generic;
using System.IO;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.Config;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// The campfire like a player: a firepit from a bundle of dry grass and four pieces of firewood
    /// (BlockFirepit.TryConstruct takes a null player; the four pieces become its first fuel), lit with a lit torch
    /// (always, after 3 s) or a firestarter (a 25 % chance per 3 s try, wearing it), fed with more fuel while it
    /// cooks. Roasting: food in the input slot, one piece at a time into the output. A meal: a clay pot in the
    /// input, the ingredients in the firepit's four cooking slots (the same count in each = the servings), checked
    /// against the game's recipes first, then served into bowls (ServeIntoStack needs no player).
    /// </summary>
    public partial class ClaudeBotSystem
    {
        static readonly AssetLocation PlantPlaceSound = new AssetLocation("game:sounds/block/plant");
        static readonly AssetLocation PlanksSound = new AssetLocation("game:sounds/block/planks");
        static readonly AssetLocation TorchIgniteSound = new AssetLocation("game:sounds/torch-ignite");
        static readonly AssetLocation HandDrillSound = new AssetLocation("game:sounds/player/handdrill");

        static bool IsFirewood(ItemStack st) =>
            st != null && st.Collectible.Attributes != null && st.Collectible.Attributes["firepitConstructable"].AsBool(false);

        static bool IsCampfireFuel(ItemStack st)
        {
            CombustibleProperties cp = st == null ? null : st.Collectible.CombustibleProps;
            return cp != null && cp.BurnTemperature > 0 && cp.BurnDuration > 0 && !(st.Collectible is BlockCookingContainer);
        }

        /// <summary>A peat brick (the game's block-item «peatbrick»: a peat block dug drops 1–3, no drying; it burns 25 s at 900°
        /// — firewood 24 s at 700° — and a pit kiln takes it as its fuel).</summary>
        static bool IsPeat(ItemStack st) =>
            st != null && st.Collectible.Code.Path.StartsWith("peatbrick", StringComparison.Ordinal);

        /// <summary>A fire's main fuel: peat or firewood, piece for piece the same.</summary>
        static bool IsFireLoad(ItemStack st) => IsPeat(st) || IsFirewood(st);

        /// <summary>
        /// The order a fire is fed in (12.11: «использовать для розжига палки, а не брёвна, хотя лучше накопать торфа,
        /// который тоже есть в округе»): 0 peat, 1 firewood, 2 other fuel (coal from the ground, wood bits), 3 sticks —
        /// the wattle's, burnt only when nothing better is carried, 4 charcoal and coke — the smith's. -1 never: food, tools,
        /// pots, blocks but peat (logs are split first), dry grass and reed tops (firepits, kilns, torches and baskets are
        /// made of them), planks and boards, a firestarter.
        /// </summary>
        static int FireFuelRank(ItemStack st)
        {
            if (!IsCampfireFuel(st) || Roastable(st) || st.Collectible.Tool != null) return -1;
            string c = st.Collectible.Code.Path;
            if (IsPeat(st)) return 0;
            if (st.Block != null) return -1;
            if (IsFirewood(st)) return 1;
            if (c == "stick") return 3;
            if (c == "charcoal" || c == "coke") return 4;
            if (c.StartsWith("drygrass", StringComparison.Ordinal) || c.StartsWith("cattailtops", StringComparison.Ordinal)
                || c.StartsWith("papyrustops", StringComparison.Ordinal) || c.StartsWith("plank", StringComparison.Ordinal)
                || c.StartsWith("firestarter", StringComparison.Ordinal)) return -1;
            return 2;
        }

        /// <summary>n pieces of a fire's main fuel in the bag — peat first, then firewood — from the chests within 16 m.</summary>
        IEnumerable<object> GatherFireLoad(int n, bool must, int min = -1)
        {
            if (min < 0) min = n;
            foreach (object s in Gather("peat", IsPeat, n, false)) yield return s;
            int left = n - CountCarried(IsFireLoad);
            if (left > 0)
                foreach (object s in Gather("firewood", IsFirewood, CountCarried(IsFirewood) + left, false)) yield return s;
            if (must && CountCarried(IsFireLoad) < min)
                throw new TaskFail("I need " + min + " firewood and have " + CountCarried(IsFireLoad)
                    + " (peat counts as firewood; no more in the chests within 16 m)");
        }

        static bool IsLitTorch(ItemStack st) =>
            st != null && st.Collectible.Code.Path.StartsWith("torch-") && st.Collectible.Code.Path.Contains("-lit");

        /// <summary>Food the firepit roasts by itself: it turns into something at a cook's heat (not ore, that needs a crucible).</summary>
        static bool Roastable(ItemStack st)
        {
            CombustibleProperties cp = st == null ? null : st.Collectible.CombustibleProps;
            return cp != null && cp.SmeltedStack != null && cp.MeltingPoint > 0 && cp.MeltingPoint < 400;
        }

        /// <summary>Makes sure the bag holds n of something: what is missing comes from the chests around, as a player fetches supplies.</summary>
        IEnumerable<object> Gather(string what, System.Func<ItemStack, bool> match, int n, bool must = true)
        {
            for (int tries = 0; tries < 6 && CountCarried(match) < n; tries++)
            {
                BlockPos chest = NearestContainerWith(bot.ServerPos.XYZ, 16, match);
                if (chest == null) break;
                foreach (object s in TakeFrom(chest, match, n - CountCarried(match), false)) yield return s;
            }
            if (must && CountCarried(match) < n)
                throw new TaskFail("I need " + n + " " + what + " and have " + CountCarried(match) + " (no more in the chests within 16 m)" + NeedTag(match, n));
        }

        static int RoastFuel(int pieces) => Math.Min(32, (int)Math.Ceiling(Math.Max(1, pieces) * 32 / 24.0) + 2);

        static bool IsLogItem(ItemStack st) => st != null && st.Collectible.Code.Path.StartsWith("log-placed-");

        static bool IsAxeItem(ItemStack st) => st != null && st.Collectible.Tool == EnumTool.Axe;

        /// <summary>
        /// The firewood a roast of n pieces takes: from the chests near, then split from the logs carried when there is an
        /// axe, as a player does (18.10 e205: Чеслава with 22 pine logs and a flint axe — «I need 13 firewood and have 5»,
        /// and the roast went no further). Still short with the number not given: as many pieces as it roasts (17:12
        /// Богумила three times «I need 10 firewood and have 7» for 6 roots — 3 would have roasted). n[0] is the pieces.
        /// </summary>
        IEnumerable<object> RoastFirewood(int[] n, bool given, JObject o)
        {
            int fuel = RoastFuel(n[0]);
            foreach (object s in GatherFireLoad(fuel, false)) yield return s;       // peat first, then firewood (12.11)
            int want = fuel - CountCarried(IsFireLoad);
            if (want > 0 && BagFind(IsAxeItem) >= 0 && BagFind(IsLogItem) >= 0)
            {
                Progress("splitting logs for the roast: " + want + " firewood");
                string trouble = null;
                using (IEnumerator<object> split = CraftSkill(new JObject { ["what"] = "firewood", ["n"] = want }).GetEnumerator())
                    while (true)
                    {
                        try { if (!split.MoveNext()) break; }
                        catch (TaskFail f) { trouble = f.Message; break; }
                        yield return split.Current;
                    }
                if (trouble != null) Progress("could not split the logs: " + trouble);
            }
            int have = CountCarried(IsFirewood) + OtherFuelAsFirewood() + BurningFireAsFirewood(o);
            if (have < fuel && !given)
            {
                int fit = 0;
                while (fit < n[0] && RoastFuel(fit + 1) <= have) fit++;
                if (fit >= 1)
                {
                    Progress(have + " firewood roasts " + fit + " of the " + n[0] + " pieces");
                    n[0] = fit;
                    fuel = RoastFuel(fit);
                }
            }
            if (have < fuel)
                throw new TaskFail("I need " + fuel + " firewood and have " + have + " (no more in the chests within 16 m"
                    + (BagFind(IsLogItem) >= 0 ? "" : ", no logs in my bag to split") + "): firewood n=… splits logs with an axe, chop fells a tree", "no_item");
        }

        /// <summary>
        /// The other fuel carried (peat, sticks, charcoal…) as so many firewood by how long it burns — the fire is fed
        /// with it too (Feed, peat first). 21.10 lab: Будимир starving with 6 raw meat, 55 sticks and a burning fire by him —
        /// «I need 10 firewood and have 0». What Feed never burns (FireFuelRank −1) does not count.
        /// </summary>
        int OtherFuelAsFirewood()
        {
            CollectibleObject fw = sapi.World.GetItem(new AssetLocation("game:firewood"));
            float per = fw?.CombustibleProps?.BurnDuration ?? 0;
            if (per <= 0) return 0;
            float sum = 0;
            for (int i = 0; i < bag.Count; i++)
            {
                ItemStack st = bag[i].Itemstack;
                int rank = FireFuelRank(st);
                if (rank < 0 || rank == 1) continue;
                // a peat brick is a piece of firewood (25 s against 24: the roast's count stays piece for piece)
                sum += IsPeat(st) ? st.StackSize * per : st.StackSize * st.Collectible.CombustibleProps.BurnDuration;
            }
            return (int)(sum / per);
        }

        /// <summary>
        /// A fire already burning where the roast will be (firepit=, else the nearest within 16 m) as so many firewood: the
        /// wood in its fuel slot and what still burns, and the two a cold fire takes to heat up. 21.10 lab: Любава twelve
        /// times «I need 6 firewood and have 3» by the fire Велимир had lit for her, three raw meats in her bag.
        /// </summary>
        int BurningFireAsFirewood(JObject o)
        {
            CollectibleObject fw = sapi.World.GetItem(new AssetLocation("game:firewood"));
            float per = fw?.CombustibleProps?.BurnDuration ?? 0;
            if (per <= 0) return 0;
            IBlockAccessor ba = sapi.World.BlockAccessor;
            // round the firepit named (the workplace step names it, maybe by the cell one stands at), else round the bot
            var a = o["firepit"] as JArray;
            bool named = a != null && a.Count >= 3;
            Vec3d around = named ? new Vec3d((double)a[0], (double)a[1], (double)a[2]) : bot.ServerPos.XYZ;
            BlockEntityFirepit fire = null;
            foreach (BlockPos p in FindBlocks(around, named ? 2 : 16, named ? 2 : 8, b => b is BlockFirepit, 20))
            {
                var f = ba.GetBlockEntity(p) as BlockEntityFirepit;
                if (f != null && f.IsBurning) { fire = f; break; }
            }
            if (fire == null || !fire.IsBurning) return 0;
            ItemStack fuel = fire.Inventory[0].Itemstack;
            float sum = fire.fuelBurnTime + (fuel?.Collectible.CombustibleProps == null ? 0 : fuel.StackSize * fuel.Collectible.CombustibleProps.BurnDuration);
            return (int)(sum / per) + 2;
        }

        /// <summary>A cell a firepit can stand in: air or tall grass on firm ground, no water, the bot allowed to build.</summary>
        bool FirepitSpot(BlockPos cell, string forPlayer)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Block c1 = sapi.World.GetBlock(new AssetLocation("game:firepit-construct1"));
            Block at = ba.GetBlock(cell, BlockLayersAccess.Solid);
            if (c1 == null || (at.Id != 0 && at.Replaceable < 6000)) return false;
            if (ba.GetBlock(cell, BlockLayersAccess.Fluid).Id != 0) return false;
            BlockPos below = cell.DownCopy();
            if (!ba.GetBlock(below).CanAttachBlockAt(ba, c1, below, BlockFacing.UP)) return false;
            return !Occupied(cell) && WorkBlocked(cell, forPlayer) == null;
        }

        JArray VillageKitchenFire()
        {
            string path = Path.Combine(GamePaths.DataPath, "claudebots", "village.json");
            if (!File.Exists(path)) return null;
            try
            {
                var board = JObject.Parse(File.ReadAllText(path));
                JToken villageId = board["members"]?[def.Id.ToString()]?["village"];
                if (villageId == null || villageId.Type == JTokenType.Null) return null;
                foreach (JObject village in board["villages"] as JArray ?? new JArray())
                    if ((string)village["id"] == (string)villageId) return village["done"]?["campfire"] as JArray;
                return null;
            }
            catch (Exception) { throw new TaskFail("cannot read the village kitchen location safely; no new firepit built"); }
        }

        /// <summary>The top solid block of a column under the trees' crowns and trunks (the rain map stops at the crown:
        /// 11.10 a pine grew by the village's kitchen fire, its crown stood 9+ blocks above the fire, and the cook's search
        /// round the rain map height never reached the fire — «no usable existing kitchen firepit» at every supper).</summary>
        int GroundUnderCrowns(int x, int z)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var q = new BlockPos(x, ba.GetRainMapHeightAt(x, z), z, 0);
            for (int i = 0; i < 48 && q.Y > 1; i++, q.Y--)
            {
                Block b = ba.GetBlock(q, BlockLayersAccess.Solid);
                if (b.Id != 0 && !IsTreeWood(b) && !(b.Code != null && b.Code.Path.StartsWith("leaves"))) return q.Y;
            }
            return ba.GetRainMapHeightAt(x, z);
        }

        /// <summary>Use an explicit or designated kitchen fire, otherwise a nearby existing fire.
        /// Only build=true permits a new firepit; ordinary cooking must not scatter fires around the village.</summary>
        static bool IsRot(ItemStack st)
        {
            return st != null && st.Collectible != null && st.Collectible.Code != null && st.Collectible.Code.Path == "rot";
        }

        /// <summary>
        /// Rot left in a firepit's cooking place (a roast cut off by a restart: 12.10 twelve raw meat rotted on the village's
        /// kitchen fire, and the supper refused that fire for 14 hours) into the bag, as a player clears the fire; rot makes
        /// compost, it is kept .
        /// </summary>
        void ClearRot(BlockEntityFirepit be, BlockPos fp)
        {
            if (be == null || !IsRot(be.Inventory[1].Itemstack)) return;
            ItemStack rot = be.Inventory[1].TakeOutWhole();
            be.Inventory[1].MarkDirty();
            ItemStack left = PutInBag(rot);
            if (left != null) sapi.World.SpawnItemEntity(left, new Vec3d(fp.X + 0.5, fp.Y + 1.0, fp.Z + 0.5));
            SaveBag();
            SyncGear();
            be.MarkDirty(true);
            Progress("took the rot off the fire at " + P(fp));
        }

        /// <summary>
        /// A pot left standing on a firepit with nothing cooking in it, taken off as a player takes it (12.11 «Проба»: a
        /// claypot-blue-fired on the village's cold kitchen fire — every roast «a pot stands on that firepit», every supper
        /// «something is cooking on that firepit already», for hours; a meal cut off by a restart or a new order, or «did not
        /// get done in 7 minutes», leaves its pot so). The food in the pot's slots first into the bag (the game drops it on
        /// the ground when the pot comes out: InventorySmelting.discardCookingSlots), then the pot. A pot cooking — a burning
        /// fire, a recipe in it — or one a cook is at (a bot at its meal within 5 blocks, a player within 3) is left alone:
        /// null. Otherwise what was taken off, or "" with no pot there.
        /// </summary>
        string PotOffIdle(BlockEntityFirepit be, BlockPos fp)
        {
            // A cooked pot — a finished meal standing on the fire — is a pot left there too (15.11 «Проба», e141: Василиса,
            // «something is cooking on that firepit already: claypot-earthyorange-cooked», the same kitchen fire five times
            // in ten minutes: only a fired empty pot was ever taken off, the pot with a meal stood and blocked every stew).
            // It comes off as a player takes it, meal and all, into the bag; nothing cooks in it — it is done.
            bool cookedPot = be != null && be.Inventory[1].Itemstack?.Collectible is BlockCookedContainerBase;
            if (be == null || !(cookedPot || be.Inventory[1].Itemstack?.Collectible is BlockCookingContainer)) return "";
            var pot = be.Inventory[1].Itemstack.Collectible as BlockCookingContainer;
            var mid = new Vec3d(fp.X + 0.5, fp.Y + 0.5, fp.Z + 0.5);
            foreach (ClaudeBotSystem b in mgr.Bots)
                if (b != this && b.bot != null && b.bot.Alive && b.job != null && b.job.Verb == "meal" && b.bot.ServerPos.XYZ.DistanceTo(mid) <= 5) return null;
            foreach (IPlayer pl in sapi.World.AllOnlinePlayers)
                if (pl.Entity != null && pl.Entity.ServerPos.XYZ.DistanceTo(mid) <= 3) return null;
            if (be.IsBurning && pot != null)
            {
                var stacks = new ItemStack[4];
                for (int k = 0; k < 4; k++) stacks[k] = be.Inventory[3 + k].Itemstack;
                int q;
                if (pot.GetMatchingCookingRecipe(sapi.World, stacks, out q) != null) return null;
            }
            var took = new List<string>();
            var drop = new Vec3d(fp.X + 0.5, fp.Y + 1.0, fp.Z + 0.5);
            for (int k = 3; k <= 6; k++)
            {
                if (be.Inventory[k].Empty) continue;
                ItemStack st = be.Inventory[k].TakeOutWhole();
                be.Inventory[k].MarkDirty();
                took.Add(CodeOf(st) + " x" + st.StackSize);
                ItemStack rest = PutInBag(st);
                if (rest != null) sapi.World.SpawnItemEntity(rest, drop);
            }
            ItemStack potOff = be.Inventory[1].TakeOutWhole();
            be.Inventory[1].MarkDirty();
            if (potOff != null)
            {
                took.Insert(0, CodeOf(potOff));
                ItemStack rest = PutInBag(potOff);
                if (rest != null) sapi.World.SpawnItemEntity(rest, drop);
            }
            SaveBag();
            SyncGear();
            be.MarkDirty(true);
            string text = string.Join(", ", took.ToArray());
            Progress("took the pot left on the fire at " + P(fp) + " off (nothing cooking in it): " + text);
            return text;
        }

        /// <summary>
        /// A raw roast standing in a firepit's input with no one at the fire (16.11 «Проба», e147: «something is cooking on
        /// that firepit already: cattailroot» ×12 for Путята — a root left raw, cold or half cooked, by a roast a new order
        /// cut off), taken out as a player takes his forgotten food from the fire: into the bag. One someone is at (a bot at
        /// work or a player within 5 blocks) is theirs: null, and the cook goes to another fire or waits. "" — nothing of the
        /// kind there; otherwise what was taken.
        /// </summary>
        string RawOffIdle(BlockEntityFirepit be, BlockPos fp)
        {
            if (be == null || be.Inventory[1].Empty) return "";
            ItemStack st = be.Inventory[1].Itemstack;
            if (st.Collectible is BlockCookingContainer || st.Collectible is BlockCookedContainerBase || st.Collectible is BlockSmeltingContainer
                || IsRot(st) || !Roastable(st)) return "";
            if (FireTended(fp)) return null;
            ItemStack raw = be.Inventory[1].TakeOutWhole();
            be.Inventory[1].MarkDirty();
            string text = CodeOf(raw) + " x" + raw.StackSize;
            ItemStack rest = PutInBag(raw);
            if (rest != null) sapi.World.SpawnItemEntity(rest, new Vec3d(fp.X + 0.5, fp.Y + 1.0, fp.Z + 0.5));
            SaveBag();
            SyncGear();
            be.MarkDirty(true);
            Progress("took the raw " + text + " nobody is roasting off the fire at " + P(fp) + " (the cooking place is wanted for a pot)");
            return text;
        }

        /// <summary>
        /// For a refusal with no fire: the nearest firepit standing within 160 m (how far, burning or cold — sticks and dry
        /// grass feed one), and who of the bots near carries firewood or an axe to ask.
        /// </summary>
        string FireHelp()
        {
            var parts = new List<string>();
            try
            {
                string note;
                List<BlockPos> fires = FindFar(bot.ServerPos.XYZ, 160, b => b is BlockFirepit && b.Code.Path.IndexOf("construct", StringComparison.Ordinal) < 0, false, 1, out note);
                if (fires.Count > 0)
                {
                    var be = sapi.World.BlockAccessor.GetBlockEntity(fires[0]) as BlockEntityFirepit;
                    parts.Add("the nearest firepit standing: " + P(fires[0]) + ", " + (int)Math.Round(HorizDist(bot.ServerPos.XYZ, new Vec3d(fires[0].X + 0.5, fires[0].Y, fires[0].Z + 0.5)))
                        + " m, " + (be != null && be.IsBurning ? "burning" : "cold (sticks or dry grass light it again)") + " — campfire firepit=x,y,z, or go there");
                }
                else parts.Add("no firepit standing within 160 m");
            }
            catch (Exception) { }
            var who = new List<string>();
            foreach (ClaudeBotSystem b in mgr.Bots)
            {
                if (b == this || b.bot == null || !b.bot.Alive || HorizDist(bot.ServerPos.XYZ, b.bot.ServerPos.XYZ) > 600) continue;
                int fw = b.CountCarried(IsFirewood);
                bool axe = b.BagFind(IsAxeItem) >= 0 || IsAxeItem(b.bot.RightHandItemSlot?.Itemstack);
                if (fw == 0 && !axe) continue;
                who.Add(b.botName + " (" + (fw > 0 ? "firewood x" + fw : "") + (fw > 0 && axe ? ", " : "") + (axe ? "an axe" : "") + ")");
            }
            parts.Add(who.Count > 0 ? "firewood or an axe: " + string.Join(", ", who.ToArray()) + " — ask them" : "no one near carries firewood or an axe");
            return "; " + string.Join("; ", parts.ToArray());
        }

        IEnumerable<object> UseFirepit(JObject o, BlockPos[] pos, System.Func<BlockEntityFirepit, bool> prefer = null)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            string forPlayer = ForPlayer(o);
            var a = o["firepit"] as JArray;
            if (a != null && a.Count >= 3)
            {
                pos[0] = new BlockPos((int)a[0], (int)a[1], (int)a[2], 0);
                if (!(ba.GetBlockEntity(pos[0]) is BlockEntityFirepit)) throw new TaskFail("no firepit at " + P(pos[0]));
            }
            else
            {
                bool build = (bool?)o["build"] ?? false;
                // x z given: that very fire, not the kitchen's (23.10 «Рудный Ключ»: «roast … x=512140 z=513807» — «no usable
                // existing kitchen firepit», the place named was put aside for the kitchen's).
                JArray kitchen = build || o["x"] != null ? null : VillageKitchenFire();
                Vec3d near = o["x"] != null ? TargetOf(o) : bot.ServerPos.XYZ;
                int radius = o["x"] != null ? 4 : 16;
                if (kitchen != null && kitchen.Count >= 2)
                {
                    int x = (int)kitchen[0], z = (int)kitchen[kitchen.Count - 1];
                    for (int i = 0; i < 40 && LoadArea(x - 4, z - 4, x + 4, z + 4) > 0; i++) yield return 0.25;
                    near = new Vec3d(x + 0.5, GroundUnderCrowns(x, z) + 1, z + 0.5);
                    radius = 4;
                }
                else if (build && o["x"] != null) radius = 3; // repeating construction reuses the hearth already there
                // The nearest that fits (prefer: a free one for a smelt — 12.10 two fires by the base's forge, the nearer
                // held a clay pot and the smelt gave up on it while the other stood empty), else the nearest.
                // A burning one first, as a player cooks on the fire that burns (23.10 «Рудный Ключ»: four firepits by the
                // village — burning, gone out, half built, cold — and roast took the nearest, cold, «nothing to light the
                // fire with», while one burned 17 m off): burning and free, free, burning, then the nearest.
                BlockPos nearest = null;
                int bestRank = int.MaxValue;
                foreignFire = null;
                // (a cold one is lit only with a firestarter or a lit torch at hand: without, a burning one taken by another's
                // food — waited for — beats it)
                bool canLight = BagFind(st => st.Collectible.Code.Path.StartsWith("firestarter") || IsLitTorch(st)) >= 0
                    || IsLitTorch(bot.LeftHandItemSlot?.Itemstack) || (bot.RightHandItemSlot?.Itemstack?.Collectible.Code.Path.StartsWith("firestarter") ?? false);
                foreach (BlockPos p in FindBlocks(near, radius, 8, b => b is BlockFirepit && b.Code.Path.IndexOf("construct", StringComparison.Ordinal) < 0, 20))
                {
                    var fbe = ba.GetBlockEntity(p) as BlockEntityFirepit;
                    if (fbe == null) continue;
                    // Another's (a trader's camp, a player's land) is not the bot's fire (25.10 «Железный Брод»: Лада lit the
                    // trader's firepit, and every roast after — «in Trader's claim … no usable alternative found»).
                    if (ForeignStore(p, forPlayer)) { if (foreignFire == null) foreignFire = p; continue; }
                    if (nearest == null) nearest = p;
                    bool fit = prefer == null || prefer(fbe);
                    int rank = fit && fbe.IsBurning ? 0 : fit && canLight ? 1 : fbe.IsBurning ? 2 : fit ? 3 : 4;
                    if (rank < bestRank) { bestRank = rank; pos[0] = p; }
                    if (rank == 0) break;
                }
                if (pos[0] == null) pos[0] = nearest;
            }
            if (pos[0] != null)
            {
                Block b0 = ba.GetBlock(pos[0]);
                if (b0.Code.Path.IndexOf("construct", StringComparison.Ordinal) < 0) yield break;
            }
            if (!((bool?)o["build"] ?? false) && pos[0] == null && foreignFire != null)
                throw new TaskFail("the firepit near at " + P(foreignFire) + " is not ours (" + ClaimOwner(foreignFire)
                    + "'s claim): a fire of my own — campfire build=true", "blocked");
            if (!((bool?)o["build"] ?? false))
                throw new TaskFail("no usable existing kitchen firepit; choose an existing firepit or explicitly order campfire build=true" + FireHelp());
            // Build one, as a player: a bundle of dry grass on the ground, then four pieces of firewood — the game builds a
            // firepit of nothing else (firepitConstructable: firewood, bamboo stakes); sticks and dry grass only burn in one.
            // No firewood but logs and an axe: split, as a player does (23.10 «Рудный Ключ»: the fishers by the lake with
            // sticks, dry grass and logs, «I need 4 firewood and have 0», and the village's fire 100 m off was not named).
            foreach (object s in Gather("dry grass", Matcher("drygrass"), 1)) yield return s;
            foreach (object s in Gather("firewood", IsFirewood, 4, false)) yield return s;
            if (CountCarried(IsFirewood) < 4 && BagFind(IsAxeItem) >= 0 && BagFind(IsLogItem) >= 0)
            {
                Progress("splitting logs for the firepit");
                string trouble = null;
                using (IEnumerator<object> split = CraftSkill(new JObject { ["what"] = "firewood", ["n"] = 4 - CountCarried(IsFirewood) }).GetEnumerator())
                    while (true)
                    {
                        try { if (!split.MoveNext()) break; }
                        catch (TaskFail f) { trouble = f.Message; break; }
                        yield return split.Current;
                    }
                if (trouble != null) Progress("could not split the logs: " + trouble);
            }
            if (CountCarried(IsFirewood) < 4)
                throw new TaskFail("a firepit is built of 4 firewood (or bamboo stakes), I have " + CountCarried(IsFirewood)
                    + " (none more in the chests within 16 m" + (BagFind(IsLogItem) >= 0 ? "; logs split only with an axe" : "")
                    + "); sticks and dry grass do not build one, they only burn in a standing fire" + FireHelp(), "no_item");
            if (pos[0] == null)
            {
                Vec3d c = o["x"] != null ? TargetOf(o)
                    : bot.ServerPos.XYZ.AddCopy(Math.Sin(bot.ServerPos.Yaw) * 2, 0, Math.Cos(bot.ServerPos.Yaw) * 2);
                int cx = (int)Math.Floor(c.X), cy = (int)Math.Floor(c.Y), cz = (int)Math.Floor(c.Z);
                double best = double.MaxValue;
                for (int dx = -3; dx <= 3; dx++)
                {
                    for (int dz = -3; dz <= 3; dz++)
                    {
                        for (int dy = -2; dy <= 2; dy++)
                        {
                            var cell = new BlockPos(cx + dx, cy + dy, cz + dz, 0);
                            double d = Sq(dx) + Sq(dz) + Sq(dy) * 3;
                            if (d >= best || !FirepitSpot(cell, forPlayer)) continue;
                            best = d;
                            pos[0] = cell;
                        }
                    }
                }
                if (pos[0] == null) throw new TaskFail("no place for a firepit near " + P(c) + " (firm ground, no water, not in someone's claim)");
            }
            BlockPos fp = pos[0];
            foreach (object s in ReachFor(fp)) yield return s;
            FaceTowards(new Vec3d(fp.X + 0.5, fp.Y, fp.Z + 0.5));
            if (!(ba.GetBlock(fp) is BlockFirepit))
            {
                PlayAnim("interactstatic");
                yield return 0.5;
                StopAnim("interactstatic");
                Block c1 = sapi.World.GetBlock(new AssetLocation("game:firepit-construct1"));
                Block at = ba.GetBlock(fp, BlockLayersAccess.Solid);
                if (at.Id != 0) ba.SetBlock(0, fp);                     // the tall grass goes, as under a player's bundle
                ba.SetBlock(c1.BlockId, fp);
                int gi = BagFind(Matcher("drygrass"));
                bag[gi].TakeOut(1);
                bag[gi].MarkDirty();
                SaveBag();
                sapi.World.PlaySoundAt(PlantPlaceSound, fp, -0.5, null);
            }
            for (int k = 0; k < 6; k++)
            {
                var block = ba.GetBlock(fp) as BlockFirepit;
                if (block == null) throw new TaskFail("the firepit at " + P(fp) + " is gone");
                if (block.Stage >= 5) break;
                int wi = BagFind(IsFirewood);
                if (wi < 0) throw new TaskFail("ran out of firewood while building the firepit");
                PlayAnim("interactstatic");
                yield return 0.5;
                StopAnim("interactstatic");
                if (!block.TryConstruct(sapi.World, fp, bag[wi].Itemstack.Collectible, null)) throw new TaskFail("the firepit would not take the firewood");
                bag[wi].TakeOut(1);
                bag[wi].MarkDirty();
                SaveBag();
                yield return 0.3;
            }
            var be = ba.GetBlockEntity(fp) as BlockEntityFirepit;
            if (be == null) throw new TaskFail("the firepit at " + P(fp) + " did not come out");
            be.MarkDirty(true);
        }

        /// <summary>
        /// Fuel into the firepit up to n pieces (and the bag has some): the best by FireFuelRank — peat, firewood, then
        /// the rest, sticks and charcoal last; allowOtherFuel=false: peat and firewood only. One kind in the fuel slot, as
        /// the game keeps it.
        /// </summary>
        bool Feed(BlockEntityFirepit be, int n, bool allowOtherFuel = true)
        {
            if (be.Inventory[0].StackSize >= n) return false;
            ItemStack inFire = be.Inventory[0].Itemstack;
            int fi = -1, best = int.MaxValue;
            for (int i = 0; i < bag.Count; i++)
            {
                ItemStack st = bag[i].Itemstack;
                int rank = FireFuelRank(st);
                if (rank < 0 || (!allowOtherFuel && rank > 1)) continue;
                if (inFire != null && inFire.Collectible != st.Collectible) continue;
                if (rank < best) { best = rank; fi = i; }
            }
            if (fi < 0) return false;
            int moved = bag[fi].TryPutInto(sapi.World, be.Inventory[0], n - be.Inventory[0].StackSize);
            bag[fi].MarkDirty();
            SaveBag();
            be.MarkDirty(true);
            if (moved > 0) sapi.World.PlaySoundAt(PlanksSound, be.Pos, -0.5, null);
            return moved > 0;
        }

        /// <summary>Lights a firepit with fuel in it: a lit torch (left hand or bag) always catches after 3 s, a firestarter one time in four.</summary>
        IEnumerable<object> LightFirepit(BlockPos pos, bool allowOtherFuel = true)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var be = ba.GetBlockEntity(pos) as BlockEntityFirepit;
            if (be == null) throw new TaskFail("no firepit at " + P(pos));
            if (be.IsBurning) yield break;
            if (be.Inventory[0].Empty && !Feed(be, 2, allowOtherFuel)) throw new TaskFail("no fuel for the fire: peat or firewood (sticks and charcoal only when nothing else)");
            ItemSlot igniter = null;
            bool torch = false;
            BlockPos borrowedFrom = null;          // the container a firestarter was taken from: it goes back there
            System.Func<ItemStack, bool> isFirestarter = Matcher("firestarter");
            if (!bot.LeftHandItemSlot.Empty && IsLitTorch(bot.LeftHandItemSlot.Itemstack)) { igniter = bot.LeftHandItemSlot; torch = true; }
            else if (Equip(IsLitTorch)) { igniter = bot.RightHandItemSlot; torch = true; }
            else
            {
                // None carried and none lying near: the one FetchTo takes from a container is borrowed (19.10 e336
                // the player: «должны их брать, разжигать и класть/ставить обратно» — they stayed in the bags, new ones
                // were made, and Ратибор at the village's fire found none while the neighbours each carried one).
                if (CountCarried(isFirestarter) == 0 && GroundItems(bot.ServerPos.XYZ, 16, isFirestarter).Count == 0)
                    borrowedFrom = NearestContainerWith(bot.ServerPos.XYZ, 16, isFirestarter);
                IEnumerator<object> f = FetchTo("firestarter", false, 16).GetEnumerator();
                string fail = null;
                while (true)
                {
                    try
                    {
                        if (!f.MoveNext()) break;
                    }
                    catch (TaskFail e)
                    {
                        fail = e.Message;
                        break;
                    }
                    yield return f.Current;
                }
                if (fail != null) throw new TaskFail("nothing to light the fire with: a lit torch or a firestarter (" + fail + ")");
                igniter = bot.RightHandItemSlot;
            }
            foreach (object s in ReachFor(pos)) yield return s;
            for (int attempt = 0; attempt < 16 && !be.IsBurning; attempt++)
            {
                FaceTowards(new Vec3d(pos.X + 0.5, pos.Y + 0.3, pos.Z + 0.5));
                PlayAnim("startfire", 4f);
                if (!torch) sapi.World.PlaySoundAt(HandDrillSound, bot, null, false, 16, 1f);
                yield return 3.2;
                StopAnim("startfire");
                if (igniter.Empty) throw new TaskFail("my firestarter is used up");
                if (!torch)
                {
                    if (sapi.World.Rand.NextDouble() > 0.25) continue;        // the bow drill did not catch this time
                    igniter.Itemstack.Collectible.DamageItem(sapi.World, bot, igniter);   // the game wears it only when it catches
                    igniter.MarkDirty();
                    SyncGear();
                }
                var ignitable = ba.GetBlock(pos) as IIgnitable;
                if (ignitable == null) throw new TaskFail("the firepit at " + P(pos) + " cannot be lit");
                EnumHandling h = EnumHandling.PassThrough;
                ignitable.OnTryIgniteBlockOver(bot, pos, 3.2f, ref h);
                if (torch) sapi.World.PlaySoundAt(TorchIgniteSound, pos, 0, null);
                yield return 0.6;                                          // the firepit's own tick lights the fuel
                if (be.Inventory[0].Empty && !be.IsBurning) Feed(be, 2, allowOtherFuel);
            }
            if (borrowedFrom != null && CountCarried(isFirestarter) > 0)
            {
                // Back into the container it came from, as a player puts the village's firestarter back by the fire.
                string status = job.Status, trouble = null;
                if (!bot.RightHandItemSlot.Empty && isFirestarter(bot.RightHandItemSlot.Itemstack)) Unequip();
                using (IEnumerator<object> put = PutInto(borrowedFrom, isFirestarter, 1).GetEnumerator())
                    while (true)
                    {
                        try { if (!put.MoveNext()) break; }
                        catch (TaskFail e) { trouble = e.Message; break; }
                        yield return put.Current;
                    }
                job.Status = status;
                Progress(trouble == null ? "put the firestarter back into the container at " + P(borrowedFrom)
                    : "kept the firestarter: " + trouble);
            }
            if (!be.IsBurning) throw new TaskFail("the fire would not catch");
            Progress("the fire is burning");
        }

        const int FireFull = 8;             // pieces a campfire's fuel is filled to when no fuel= is given (8 firewood: ~3 min)

        /// <summary>Builds (if needed) and lights a campfire, with fuel=n more pieces put in (else filled to FireFull).</summary>
        IEnumerable<object> CampfireSkill(JObject o)
        {
            var at = new BlockPos[1];
            foreach (object s in UseFirepit(o, at)) yield return s;
            // A fire that burns already (UseFirepit takes a burning one within 16 m before building a new one): said so in the
            // result — 19.11 «Проба» e231: Забава read «campfire … is burning» (the fire 3 m off, burning, no light made) as
            // «the fire does not catch», sent `take torch` and called the overseer.
            var be0 = sapi.World.BlockAccessor.GetBlockEntity(at[0]) as BlockEntityFirepit;
            bool wasLit = be0 != null && be0.IsBurning;
            int fuel = Math.Max(0, Math.Min(32, (int?)o["fuel"] ?? 0));
            if (fuel > 0)
            {
                foreach (object s in GatherFireLoad(fuel, true)) yield return s;        // peat first, then firewood (12.11)
                var be = sapi.World.BlockAccessor.GetBlockEntity(at[0]) as BlockEntityFirepit;
                if (be != null) Feed(be, Math.Min(32, be.Inventory[0].StackSize + fuel));
            }
            else
            {
                // A fire to cook on, not one log's worth (23.10 «Рудный Ключ» 15:44: Мирослав's fire caught with 1 piece and
                // went out before the fish came): its fuel filled up to FireFull from the bag, firewood first.
                var be = sapi.World.BlockAccessor.GetBlockEntity(at[0]) as BlockEntityFirepit;
                for (int k = 0; be != null && k < 4 && be.Inventory[0].StackSize < FireFull; k++)
                    if (!Feed(be, FireFull)) break;
            }
            if ((bool?)o["light"] ?? true)
            {
                foreach (object s in LightFirepit(at[0])) yield return s;
            }
            var b2 = sapi.World.BlockAccessor.GetBlockEntity(at[0]) as BlockEntityFirepit;
            double fireDist = Math.Sqrt(Sq(at[0].X + 0.5 - bot.ServerPos.X) + Sq(at[0].Z + 0.5 - bot.ServerPos.Z));
            string lit = b2 != null && b2.IsBurning
                ? " is burning" + (wasLit ? " (it was lit already: nothing to light, warm yourself at it)" : " (lit now)") + "; " + (int)fireDist + " m from me"
                : " is ready, not lit";
            job.Status = "campfire at " + P(at[0]) + lit + "; fuel "
                + (b2 == null ? 0 : b2.Inventory[0].StackSize) + "; " + CarriedText();
        }

        /// <summary>Whatever is in the firepit's output (a player takes it before cooking something else).</summary>
        void EmptyOutput(BlockEntityFirepit be, Dictionary<string, int> got)
        {
            ItemSlot outSlot = be.Inventory[2];
            if (outSlot.Empty) return;
            string code = CodeOf(outSlot);
            ItemStack st = outSlot.TakeOutWhole();
            int n = st.StackSize;
            ItemStack rest = PutInBag(st);
            if (rest != null) { outSlot.Itemstack = rest; n -= rest.StackSize; }
            outSlot.MarkDirty();
            be.MarkDirty(true);
            if (n > 0 && got != null)
            {
                int c;
                got.TryGetValue(code, out c);
                got[code] = c + n;
            }
        }

        /// <summary>Keeps the fire going (fed, relit when it goes out) till its input of n pieces is cooked through or the time is up.</summary>
        IEnumerable<object> TendRoast(BlockPos fp, int n)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            double start = Seconds, until = Seconds + n * 50 + 90;
            while (Seconds < until)
            {
                yield return 2.0;
                var be = ba.GetBlockEntity(fp) as BlockEntityFirepit;
                if (be == null) throw new TaskFail("the firepit is gone");
                // Not off while it still roasts (23.10 «Древо мыслей»: the cook went with the meat half done): as long as
                // the fire says it takes, ten minutes at most.
                if (be.IsBurning && !be.Inventory[1].Empty)
                {
                    double left = 0;
                    try { left = be.maxCookingTime() - be.inputStackCookingTime; } catch (Exception) { }
                    if (left > 0) until = Math.Min(start + 600, Math.Max(until, Seconds + left * 1.3 + 20));
                }
                if (!be.IsBurning && !be.Inventory[1].Empty)
                {
                    Feed(be, 2);
                    foreach (object s in LightFirepit(fp)) yield return s;
                }
                else if (be.Inventory[0].StackSize < 2) Feed(be, 2);
                if (be.Inventory[1].Empty) break;
            }
            yield return 1.0;
        }

        /// <summary>
        /// Roasts food on a campfire (the nearest one, firepit=[x,y,z], or a new one with build=true / at x,z): what=redmeat-raw
        /// n pieces into the input, the fire kept going, the done pieces taken out as they come.
        /// </summary>
        /// <summary>Someone at work by a firepit within 24 m (a bot with an order, or a player, within 3 blocks of it): a
        /// fire may catch there in a moment.</summary>
        bool FireBeingLit()
        {
            foreach (BlockPos p in FindBlocks(bot.ServerPos.XYZ, 24, 8, b => b is BlockFirepit, 12))
            {
                var mid = new Vec3d(p.X + 0.5, p.Y + 0.5, p.Z + 0.5);
                foreach (ClaudeBotSystem b in mgr.Bots)
                    if (b != this && b.bot != null && b.bot.Alive && b.job != null && b.bot.ServerPos.XYZ.DistanceTo(mid) <= 3) return true;
                foreach (IPlayer pl in sapi.World.AllOnlinePlayers)
                    if (pl.Entity != null && pl.Entity.ServerPos.XYZ.DistanceTo(mid) <= 3) return true;
            }
            return false;
        }

        const int RoastLookR = 16;          // fires this near are looked at for food already on them
        BlockPos roastFireAt;               // where this bot last put food on a fire, and when
        double roastFireT = -1e9;
        string roastFireCode;               // what this bot put in that fire (the code's path): `fireout` without what= takes that only (FireOut.cs)
        string roastFireJob;                // the order that put it there (Jobs.cs FinishJob: a stop of it says what is left in that fire)

        /// <summary>
        /// What this bot's own roast left in its fire, in words for the end of an order cut off or failed after it put food in
        /// (24.11 «Тест-100» e13: Велимир's roast «stopped: replaced by order …» with 11 bushmeat in the fire — «мясо из сумки
        /// пропало, и в журнале его нет»), or null: nothing of it there.
        /// </summary>
        string RoastLeftWords(string jobId)
        {
            if (roastFireAt == null || roastFireJob == null || roastFireJob != jobId || sapi == null) return null;
            var be = sapi.World.BlockAccessor.GetBlockEntity(roastFireAt) as BlockEntityFirepit;
            if (be == null) return null;
            var parts = new List<string>();
            if (!be.Inventory[1].Empty && !IsRot(be.Inventory[1].Itemstack))
                parts.Add(be.Inventory[1].StackSize + " " + CodeOf(be.Inventory[1]) + " in the fire" + (be.IsBurning ? " (roasting)" : " (the fire is out)"));
            if (!be.Inventory[2].Empty)
                parts.Add(be.Inventory[2].StackSize + " " + CodeOf(be.Inventory[2]) + " done in its output");
            if (parts.Count == 0) return null;
            return "left at the fire " + P(roastFireAt) + ": " + string.Join(", ", parts.ToArray()) + " — not in the bag; `roast take=true` takes them out";
        }

        /// <summary>
        /// Food already on a fire near (the bag holds none of it): this bot's own roast a later order cut off, or a cold fire
        /// left with raw food — tended to the end and the done pieces taken; done pieces lying in a fire's output when no one
        /// tends it — taken. Someone else's roast on a burning fire is theirs: `lastResort` says so with when it is done
        /// (rather than «nothing to roast»). handled[0]: the order is done here.
        /// </summary>
        IEnumerable<object> RoastOnFire(JObject o, System.Func<ItemStack, bool> wanted, bool[] handled, bool lastResort)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            System.Func<ItemStack, bool> doneFood = st => st != null && st.Collectible.NutritionProps != null;
            BlockPos best = null;
            double bestD = double.MaxValue;
            foreach (BlockPos p in FindBlocks(bot.ServerPos.XYZ, RoastLookR, 6, b => b is BlockFirepit, 20))
            {
                var f = ba.GetBlockEntity(p) as BlockEntityFirepit;
                if (f == null || f.Inventory[1].Itemstack?.Collectible is BlockCookingContainer) continue;
                bool raw = !f.Inventory[1].Empty && wanted(f.Inventory[1].Itemstack);
                bool done = doneFood(f.Inventory[2].Itemstack);
                if (!raw && !done) continue;
                bool mine = roastFireAt != null && roastFireAt.Equals(p) && Seconds - roastFireT < 1800;
                double d = bot.ServerPos.XYZ.DistanceTo(new Vec3d(p.X + 0.5, p.Y, p.Z + 0.5)) - (mine ? 1000 : 0);
                if (d < bestD) { bestD = d; best = p; }
            }
            if (best == null) yield break;
            var be = ba.GetBlockEntity(best) as BlockEntityFirepit;
            // Its own, or no one at it (another bot at work or a player within a few steps): left — a restart forgets whose
            // it was, and the food on it is nobody's to wait for.
            bool own = roastFireAt != null && roastFireAt.Equals(best) && Seconds - roastFireT < 1800 || ((bool?)o["takeOver"] ?? false)
                || !FireTended(best);
            bool rawIn = !be.Inventory[1].Empty && wanted(be.Inventory[1].Itemstack);
            if (!own && be.IsBurning)
            {
                if (!lastResort) yield break;
                string eta = "";
                try { eta = ", done in about " + (int)Math.Max(1, be.maxCookingTime() - be.inputStackCookingTime) + " s"; }
                catch (Exception) { }
                throw new TaskFail(rawIn
                    ? "nothing raw in my bag; " + CodeOf(be.Inventory[1]) + " x" + be.Inventory[1].StackSize + " is roasting on the fire at " + P(best) + eta
                      + " — someone's roast: wait for them, or ask; my food is not there"
                    : "nothing raw in my bag; " + CodeOf(be.Inventory[2]) + " x" + be.Inventory[2].StackSize + " lies done on the fire at " + P(best)
                      + " — someone is cooking there: ask them for it");
            }
            handled[0] = true;
            Progress((rawIn ? (own ? "my " : "") + CodeOf(be.Inventory[1]) + " x" + be.Inventory[1].StackSize + " is on the fire at " + P(best) + ": seeing it done"
                : CodeOf(be.Inventory[2]) + " x" + be.Inventory[2].StackSize + " lies done on the fire at " + P(best) + ": taking it"));
            foreach (object s in ReachFor(best)) yield return s;
            be = ba.GetBlockEntity(best) as BlockEntityFirepit;
            if (be == null) throw new TaskFail("the firepit is gone");
            var got = new Dictionary<string, int>();
            EmptyOutput(be, got);
            if (!be.Inventory[1].Empty && wanted(be.Inventory[1].Itemstack))
            {
                workplaceUntouched = false;
                roastFireAt = best.Copy();
                roastFireT = Seconds;
                roastFireCode = be.Inventory[1].Itemstack.Collectible.Code.Path;
                roastFireJob = job?.Id;
                Feed(be, 3);
                foreach (object s in LightFirepit(best)) yield return s;
                foreach (object s in TendRoast(best, be.Inventory[1].StackSize)) yield return s;
                be = ba.GetBlockEntity(best) as BlockEntityFirepit;
                if (be == null) throw new TaskFail("the firepit is gone");
                EmptyOutput(be, got);
            }
            string left = be.Inventory[1].Empty ? "" : "; " + be.Inventory[1].StackSize + " still in the fire (it went out or took too long)";
            job.Status = "roasted " + (got.Count == 0 ? "nothing" : Summary(got)) + " at " + P(best) + " (it was on the fire already)" + left + "; " + CarriedText();
        }

        /// <summary>Someone at the fire: another bot at work or a player within 5 blocks.</summary>
        bool FireTended(BlockPos p)
        {
            var mid = new Vec3d(p.X + 0.5, p.Y + 0.5, p.Z + 0.5);
            foreach (ClaudeBotSystem b in mgr.Bots)
                if (b != this && b.bot != null && b.bot.Alive && b.job != null && b.bot.ServerPos.XYZ.DistanceTo(mid) <= 5) return true;
            foreach (IPlayer pl in sapi.World.AllOnlinePlayers)
                if (pl.Entity != null && pl.Entity.ServerPos.XYZ.DistanceTo(mid) <= 5) return true;
            return false;
        }

        /// <summary>Whether a carried piece of what is ordered joins the stack roasting in the fire (the same thing, mergeable).</summary>
        bool RoastJoins(ItemStack inFire, System.Func<ItemStack, bool> match)
        {
            var slots = new List<ItemSlot>(bag) { bot.LeftHandItemSlot, bot.RightHandItemSlot };
            foreach (ItemSlot sl in slots)
            {
                ItemStack st = sl == null ? null : sl.Itemstack;
                if (st == null || !match(st) || !st.Collectible.Code.Equals(inFire.Collectible.Code)) continue;
                if (inFire.Collectible.GetMergableQuantity(inFire, st, EnumMergePriority.AutoMerge) > 0) return true;
            }
            return false;
        }

        /// <summary>The first carried stack that matches: the bag, then the left hand, then the right (CountCarried's places).</summary>
        ItemStack CarriedFirst(System.Func<ItemStack, bool> match)
        {
            int i = BagFind(match);
            if (i >= 0) return bag[i].Itemstack;
            foreach (ItemSlot sl in new[] { bot.LeftHandItemSlot, bot.RightHandItemSlot })
                if (sl != null && !sl.Empty && match(sl.Itemstack)) return sl.Itemstack;
            return null;
        }

        IEnumerable<object> RoastSkill(JObject o)
        {
            // `roast take=true`: what lies in a fire is taken out into the bag (FireOut.cs)
            if ((bool?)o["take"] == true)
            {
                foreach (object s in FireOutSkill(o)) yield return s;
                yield break;
            }
            // Not named: what of the bag the fire roasts for food (21.10 lab: «roast» alone — «what? give what=axe…» to
            // Тимофей and Никита with raw meat in their bags).
            string what = (string)o["what"] ?? (string)o["text"];
            bool bare = what == null;
            // Not food, and too hot for firewood: flint into calcined flint on charcoal (Calcining.cs, 14.11 «Проба»).
            if (!bare && CalcineWanted(what))
            {
                foreach (object s in CalcineSkill(o)) yield return s;
                yield break;
            }
            System.Func<ItemStack, bool> rawFood = st => Roastable(st) && st.Collectible.CombustibleProps.SmeltedStack?.ResolvedItemstack?.Collectible?.NutritionProps != null;
            // Nothing of it in the bag: what is on a fire near already — its own roast a new order cut off, done pieces in
            // the output — before «nothing to roast» (23.10 «Рудный Ключ»: Мирослав's second roast 32 s after the first put
            // 3 red meat on the fire — «nothing raw to roast in my bag»; his agent took it for «no meat» and he starved by it).
            System.Func<ItemStack, bool> wanted = what == null ? rawFood : (st => Matcher(what)(st) && Roastable(st));
            // The hands count as well as the bag: a fish just caught lies in the left hand (26.10 «Железный Брод»: Тихомир's
            // two perch in his left hand — a bare «roast» four times «nothing raw to roast in my bag», what= roasted them).
            if (CarriedFirst(wanted) == null)
            {
                var handled = new bool[1];
                foreach (object s in RoastOnFire(o, wanted, handled, what == null)) yield return s;
                if (handled[0]) yield break;
            }
            if (what == null)
            {
                ItemStack raw = CarriedFirst(rawFood);
                if (raw == null) throw new TaskFail("nothing raw to roast in my bag or hands (meat, fish, roots), and no fire within " + RoastLookR + " m roasts any");
                what = "=" + raw.Collectible.Code.Path;
            }
            System.Func<ItemStack, bool> named = Matcher(what);
            System.Func<ItemStack, bool> match = st => named(st) && Roastable(st);
            int n = (int?)o["n"] ?? Math.Max(1, CountCarried(match));
            n = Math.Max(1, Math.Min(64, n));
            foreach (object s in Gather(what + " (something a campfire roasts)", match, n)) yield return s;
            // Nothing to light a fire with: to a fire burning near, as a player walks to one (21.10 lab: Любава by her cold
            // firepit, no firestarter, «зажги, пожалуйста» four times while the village's fire burned 36 m off).
            // (the workplace step may have named the nearest firepit already, a cold one: a burning one is better then)
            var fpArg = o["firepit"] as JArray;
            var namedFire = fpArg != null && fpArg.Count >= 3
                ? sapi.World.BlockAccessor.GetBlockEntity(new BlockPos((int)fpArg[0], (int)fpArg[1], (int)fpArg[2], 0)) as BlockEntityFirepit : null;
            if (!(namedFire != null && namedFire.IsBurning) && o["x"] == null && BagFind(st => st.Collectible.Code.Path.StartsWith("firestarter") || IsLitTorch(st)) < 0
                && !(bot.LeftHandItemSlot != null && IsLitTorch(bot.LeftHandItemSlot.Itemstack))
                && !(bot.RightHandItemSlot != null && bot.RightHandItemSlot.Itemstack != null && bot.RightHandItemSlot.Itemstack.Collectible.Code.Path.StartsWith("firestarter")))
            {
                foreach (BlockPos p in FindBlocks(bot.ServerPos.XYZ, 64, 8, b => b is BlockFirepit, 40))
                {
                    var f = sapi.World.BlockAccessor.GetBlockEntity(p) as BlockEntityFirepit;
                    if (f == null || !f.IsBurning || f.Inventory[1].Itemstack?.Collectible is BlockCookingContainer) continue;
                    if (!f.Inventory[1].Empty && !IsRot(f.Inventory[1].Itemstack) && !match(f.Inventory[1].Itemstack)) continue;
                    o["firepit"] = new JArray(p.X, p.Y, p.Z);
                    Progress("no firestarter: to the fire burning at " + P(p));
                    break;
                }
                // None burns, and none lies about to light one with: a fire being lit near (someone at a firepit) is
                // waited for half a minute, as a player stands by while another strikes the fire (23.10 «Рудный Ключ»
                // 15:44: two roasts «nothing to light the fire with» a minute before Мирослав's fire caught beside them).
                var namedNow = o["firepit"] as JArray;
                if ((namedNow == null || namedNow == fpArg) && GroundItems(bot.ServerPos.XYZ, 16, Matcher("firestarter")).Count == 0)
                {
                    double waitTill = Seconds + 30;
                    bool told = false;
                    while (Seconds < waitTill && o["firepit"] == fpArg)
                    {
                        foreach (BlockPos p in FindBlocks(bot.ServerPos.XYZ, 24, 8, b => b is BlockFirepit, 20))
                        {
                            var f = sapi.World.BlockAccessor.GetBlockEntity(p) as BlockEntityFirepit;
                            if (f == null || !f.IsBurning || f.Inventory[1].Itemstack?.Collectible is BlockCookingContainer) continue;
                            o["firepit"] = new JArray(p.X, p.Y, p.Z);
                            Progress("a fire caught at " + P(p) + ": roasting there");
                            break;
                        }
                        if (o["firepit"] != fpArg || !FireBeingLit()) break;
                        if (!told) { Progress("no firestarter; someone is at a firepit near: waiting for the fire (30 s)"); told = true; }
                        yield return 2.0;
                    }
                }
            }
            var pieces = new[] { n };
            foreach (object s in RoastFirewood(pieces, o["n"] != null, o)) yield return s;
            n = pieces[0];
            var at = new BlockPos[1];
            // A fire free (or roasting the same, or with rot to take off) first, not the nearest whatever it holds.
            // «The same» is what stacks with a carried piece: 18.10 e214 «root» matched someone's cattailroot in the fire,
            // and Богумила's tuleroot would not go in.
            System.Func<BlockEntityFirepit, bool> fits = f => f.Inventory[1].Empty || IsRot(f.Inventory[1].Itemstack)
                || match(f.Inventory[1].Itemstack) && CarriedFirst(st => match(st) && st.Collectible.Code.Equals(f.Inventory[1].Itemstack.Collectible.Code)) != null;
            foreach (object s in UseFirepit(o, at, fits))
                yield return s;
            BlockPos fp = at[0];
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var be = ba.GetBlockEntity(fp) as BlockEntityFirepit;
            foreach (object s in ReachFor(fp)) yield return s;
            var got = new Dictionary<string, int>();
            ClearRot(be, fp);
            if (PotOffIdle(be, fp) == null)
                throw new TaskFail("a stew is cooking on that firepit (a pot on the burning fire, or its cook by it): one thing at a time — another fire, or the roast after the stew");
            EmptyOutput(be, got);
            Feed(be, 3);
            // Roots an interrupted roast left in the fire (this bot's, or a cold one released to it) are finished first, as a
            // player takes the fire over: 18.10 e212 Богумила's tuleroot went cold in the village fire after a give and a
            // restart, and her next roast of cattailroot was «unfinished work at roast» while Вышата saw it «occupied by 11».
            // A burning fire with roots not this bot's is someone cooking (a player too): not taken over.
            ItemStack left0 = be.Inventory[1].Itemstack;
            bool mine = (bool?)o["takeOver"] ?? false;
            if (left0 != null && (mine || !be.IsBurning) && !IsRot(left0) && Roastable(left0) && CarriedFirst(st => match(st) && st.Collectible.Code.Equals(left0.Collectible.Code)) == null)
            {
                workplaceUntouched = false;     // the fire holds roots this bot now looks after (Workplaces.cs)
                Progress("finishing " + CodeOf(be.Inventory[1]) + " x" + left0.StackSize + " left in the fire first");
                foreach (object s in TendRoast(fp, left0.StackSize)) yield return s;
                be = ba.GetBlockEntity(fp) as BlockEntityFirepit;
                if (be == null) throw new TaskFail("the firepit is gone");
                EmptyOutput(be, got);
                Feed(be, 3);
            }
            foreach (object s in LightFirepit(fp)) yield return s;
            // Into the input, as with shift + right click: the firepit cooks them one at a time.
            // Something else roasting in it, which ours does not stack with: waited for and ours put in after it, the fire
            // kept going, as a player waits his turn at the fire (23.10 «Рудный Ключ»: «the firepit took none of the fishraw
            // (its input holds crappie x1 …): wait till it is done» — the agent gave it up and asked for fire again, starving).
            ItemStack other = be.Inventory[1].Itemstack;
            // Another's food in it that ours will not join, and a long wait: a fire of my own beside it (Workplaces.cs
            // OwnFireBeside; 25.10 «Железный Брод»: one fire for the village, three cooks waiting with firewood in their bags).
            if (other != null && !IsRot(other) && (bool?)o["ownFire"] != false && !RoastJoins(other, match))
            {
                double wait0 = 60;
                try { wait0 = Math.Max(5, be.maxCookingTime() * Math.Max(1, other.StackSize) - be.inputStackCookingTime); } catch (Exception) { }
                if (wait0 > OwnFireAfter)
                {
                    var built = new BlockPos[1];
                    var noFire = new string[1];
                    foreach (object s in OwnFireBeside(new Vec3d(fp.X + 0.5, fp.Y, fp.Z + 0.5), o, built, noFire)) yield return s;
                    if (built[0] != null)
                    {
                        var o2 = (JObject)o.DeepClone();
                        o2["firepit"] = new JArray(built[0].X, built[0].Y, built[0].Z);
                        o2["ownFire"] = false;
                        o2.Remove("takeOver");
                        foreach (object s in RoastSkill(o2)) yield return s;
                        yield break;
                    }
                    Progress("no fire of my own (" + noFire[0] + "): waiting my turn here");
                    be = ba.GetBlockEntity(fp) as BlockEntityFirepit;
                    if (be == null) throw new TaskFail("the firepit is gone");
                }
            }
            if (other != null && !IsRot(other) && CarriedFirst(st => match(st) && st.Collectible.Code.Equals(other.Collectible.Code)) == null)
            {
                double waitFor = 60;
                try { waitFor = Math.Max(5, be.maxCookingTime() - be.inputStackCookingTime); } catch (Exception) { }
                Progress(CodeOf(be.Inventory[1]) + " x" + other.StackSize + " is roasting here: waiting my turn (about " + (int)waitFor + " s)");
                double until = Seconds + Math.Min(300, waitFor * 1.5 + 45);
                while (Seconds < until)
                {
                    yield return 2.0;
                    be = ba.GetBlockEntity(fp) as BlockEntityFirepit;
                    if (be == null) throw new TaskFail("the firepit is gone");
                    if (be.Inventory[1].Empty || IsRot(be.Inventory[1].Itemstack)) break;
                    if (!be.IsBurning) { Feed(be, 2); foreach (object s in LightFirepit(fp)) yield return s; }
                    else if (be.Inventory[0].StackSize < 2) Feed(be, 2);
                }
                ClearRot(be, fp);
                EmptyOutput(be, got);
                Feed(be, 3);
                foreach (object s in LightFirepit(fp)) yield return s;
            }
            FaceTowards(new Vec3d(fp.X + 0.5, fp.Y + 0.3, fp.Z + 0.5));
            PlayAnim("interactstatic");
            yield return 0.4;
            StopAnim("interactstatic");
            int put = 0;
            for (int i = 0; i < bag.Count && put < n; i++)
            {
                if (bag[i].Empty || !match(bag[i].Itemstack)) continue;
                put += bag[i].TryPutInto(sapi.World, be.Inventory[1], n - put);
                bag[i].MarkDirty();
            }
            // and from the hands, as a player puts in what he holds (25.10 «Железный Брод»: Тихомир's four crappies in his
            // left hand, none in the bag — «the firepit took none», the fire lit and its firewood burnt for nothing)
            foreach (ItemSlot hand in new[] { bot.LeftHandItemSlot, bot.RightHandItemSlot })
            {
                if (put >= n || hand.Empty || !match(hand.Itemstack)) continue;
                put += hand.TryPutInto(sapi.World, be.Inventory[1], n - put);
                hand.MarkDirty();
            }
            SaveBag();
            SyncGear();
            be.MarkDirty(true);
            // Nothing of this bot's in the fire: it is not its unfinished work (18.10 e214: Богумила's roast failed here and
            // the village fire stayed «occupied by 11:roast» for Чеслава, who went hungry with roots in her bag).
            if (put == 0 && !be.Inventory[1].Empty && (bool?)o["ownFire"] != false)
            {
                // The fire took none of ours: another's food fills it (the same kind that would not join, or no room) — a fire
                // of my own beside it rather than giving up (25.10 «Железный Брод»: one fire, three cooks).
                var built2 = new BlockPos[1];
                var noFire2 = new string[1];
                foreach (object s in OwnFireBeside(new Vec3d(fp.X + 0.5, fp.Y, fp.Z + 0.5), o, built2, noFire2)) yield return s;
                if (built2[0] != null)
                {
                    var o3 = (JObject)o.DeepClone();
                    o3["firepit"] = new JArray(built2[0].X, built2[0].Y, built2[0].Z);
                    o3["ownFire"] = false;
                    o3.Remove("takeOver");
                    foreach (object s in RoastSkill(o3)) yield return s;
                    yield break;
                }
                throw new TaskFail("the firepit took none of the " + what + " (its input holds " + CodeOf(be.Inventory[1]) + " x" + be.Inventory[1].StackSize
                    + ", another's roast) and no fire of my own: " + noFire2[0], "busy");
            }
            if (put == 0) throw new TaskFail("the firepit took none of the " + what + (be.Inventory[1].Empty ? " (none of it in my bag or hands now: " + CarriedText() + ")"
                : " (its input holds " + CodeOf(be.Inventory[1]) + " x" + be.Inventory[1].StackSize + ", which does not stack with mine: wait till it is done)"));
            workplaceUntouched = false;     // from here the fire holds this bot's roots (Workplaces.cs)
            roastFireAt = fp.Copy();        // its own roast there: a later order finishes it (RoastOnFire)
            roastFireT = Seconds;
            roastFireJob = job?.Id;
            if (!be.Inventory[1].Empty) roastFireCode = be.Inventory[1].Itemstack.Collectible.Code.Path;
            foreach (object s in TendRoast(fp, put)) yield return s;
            be = ba.GetBlockEntity(fp) as BlockEntityFirepit;
            if (be == null) throw new TaskFail("the firepit is gone");
            EmptyOutput(be, got);
            string left = be.Inventory[1].Empty ? "" : "; " + be.Inventory[1].StackSize + " still in the fire (it went out or took too long)";
            job.Status = "roasted " + (got.Count == 0 ? "nothing" : Summary(got)) + " at " + P(fp) + left + "; " + CarriedText();
            // A bare «roast»: the next kind of raw food in the bag too, at the same fire (07.11 «Железный Брод» №46: Лада's roast
            // did 6 cattail roots and said «done», 2 raw carp left in the bag — her agent took it for a roast that failed again).
            int kinds = (int?)o["kinds"] ?? 1;
            if (bare && left.Length == 0 && kinds < 4 && CarriedFirst(rawFood) != null)
            {
                string done = got.Count == 0 ? "" : Summary(got);
                var next = new JObject { ["firepit"] = new JArray(fp.X, fp.Y, fp.Z), ["kinds"] = kinds + 1 };
                string more = null;
                IEnumerator<object> go = RoastSkill(next).GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!go.MoveNext()) break;
                    }
                    catch (TaskFail f)
                    {
                        more = "; the next raw food not roasted: " + f.Message;
                        break;
                    }
                    yield return go.Current;
                }
                if (more != null) job.Status = "roasted " + (done.Length == 0 ? "nothing" : done) + " at " + P(fp) + more + "; " + CarriedText();
                else if (done.Length > 0 && job.Status.StartsWith("roasted ")) job.Status = "roasted " + done + ", " + job.Status.Substring(8);
            }
        }

        /// <summary>
        /// Cooks a meal in a clay pot: slots=[code, code, ...] (one ingredient per cooking slot, up to four, as in the pot's
        /// window), servings=n (n of each), checked against the game's recipes before the fire is lit; then serves it into
        /// bowls when there are bowls (bowls=false keeps the full pot).
        /// </summary>
        IEnumerable<object> MealSkill(JObject o)
        {
            if ((bool?)o["recipes"] ?? false) { foreach(object step in KitchenRecipeList()) yield return step; yield break; }
            if ((bool?)o["check"] ?? false) { job.Status=CheckMeal(o).ToString(Newtonsoft.Json.Formatting.None); yield break; }
            if ((bool?)o["wash"] ?? false)
            {
                foreach (object step in WashCarriedPot(o)) yield return step;
                yield break;
            }
            if ((bool?)o["look"] ?? false)
            {
                var pots = new List<string>();
                for (int i = 0; i < bag.Count; i++)
                {
                    if (bag[i].Empty || !(bag[i].Itemstack.Collectible is BlockCookedContainerBase)) continue;
                    var p = (BlockCookedContainerBase)bag[i].Itemstack.Collectible;
                    p.UpdateAndGetTransitionStates(sapi.World, bag[i]);
                    if (bag[i].Empty || !(bag[i].Itemstack.Collectible is BlockCookedContainerBase)) continue;
                    p = (BlockCookedContainerBase)bag[i].Itemstack.Collectible;
                    var parts = new List<string>();
                    foreach (ItemStack part in p.GetContents(sapi.World, bag[i].Itemstack) ?? new ItemStack[0])
                        if (part != null) parts.Add(part.Collectible.Code.ToShortString());
                    pots.Add("slot " + i + " " + p.Code.ToShortString() + ": servings="
                        + p.GetQuantityServings(sapi.World, bag[i].Itemstack) + ", recipe="
                        + (p.GetRecipeCode(sapi.World, bag[i].Itemstack) ?? "none") + ", contents=" + string.Join(",", parts));
                }
                SaveBag();
                job.Status = pots.Count == 0 ? "no cooked pots carried" : string.Join(" | ", pots);
                yield break;
            }
            if ((bool?)o["serve"] ?? false)
            {
                foreach (object step in ServeCarriedMeal(o)) yield return step;
                yield break;
            }
            var slotsArg = o["slots"] as JArray;
            if (slotsArg == null || slotsArg.Count == 0 || slotsArg.Count > 4) throw new TaskFail("slots=[code,code,...]: one to four ingredients, one per cooking slot");
            int servings = Math.Max(1, Math.Min(6, (int?)o["servings"] ?? 1));
            var codes = new List<string>();
            foreach (JToken t in slotsArg) codes.Add((string)t);
            // Validate exact ingredient combinations before taking stock or occupying a fire.
            bool exact=true;
            foreach(string code in codes) if(sapi.World.GetItem(new AssetLocation(code.TrimStart('=')))==null && sapi.World.GetBlock(new AssetLocation(code.TrimStart('=')))==null) exact=false;
            if(exact) { var check=CheckMeal(o); if(!(bool)check["valid"]) throw new TaskFail((string)check["reason"]); }
            // What to gather: each ingredient as many times as slots it fills, times the servings.
            var need = new Dictionary<string, int>();
            foreach (string c in codes)
            {
                int k;
                need.TryGetValue(c, out k);
                need[c] = k + servings;
            }
            System.Func<ItemStack, bool> isPot = st => st != null && st.Collectible is BlockCookingContainer;
            foreach (object s in Gather("clay cooking pot", isPot, 1)) yield return s;
            foreach (var kv in need)
            {
                foreach (object s in Gather(kv.Key, Matcher(kv.Key), kv.Value)) yield return s;
            }
            foreach (object s in GatherFireLoad(8, true, 4)) yield return s;           // peat first, then firewood (12.11); 8 taken, 4 will do: the fire is fed 4 and topped up as it burns (15.11 e141)
            var at = new BlockPos[1];
            // A fire free for the pot first (13.10 the supper refused the kitchen fire for 14 hours over rot in it while the
            // fire beside it stood free); one with rot in it will do as well — the rot comes off.
            foreach (object s in UseFirepit(o, at, f => f.Inventory[1].Empty || IsRot(f.Inventory[1].Itemstack))) yield return s;
            BlockPos fp = at[0];
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var be = ba.GetBlockEntity(fp) as BlockEntityFirepit;
            foreach (object s in ReachFor(fp)) yield return s;
            var got = new Dictionary<string, int>();
            ClearRot(be, fp);
            PotOffIdle(be, fp);              // a pot left there with nothing cooking: off it comes (12.11 «Проба»)
            RawOffIdle(be, fp);              // a raw roast nobody is at: taken out into the bag (16.11 «Проба», e147)
            if (!be.Inventory[1].Empty)
            {
                // Someone's roast or pot is on it and they are by it: a player cooks at another fire, as there is one free
                // (16.11 «Проба», e147: Путята, «something is cooking on that firepit already: cattailroot» ×12 — the kitchen
                // fire named by the order, a roast of someone's on it, and the fires beside it empty).
                BlockPos other = null;
                string forPl = ForPlayer(o);
                foreach (BlockPos p in FindBlocks(bot.ServerPos.XYZ, 40, 8, b => b is BlockFirepit && b.Code.Path.IndexOf("construct", StringComparison.Ordinal) < 0, 30))
                {
                    if (p.Equals(fp) || ForeignStore(p, forPl)) continue;
                    var f2 = ba.GetBlockEntity(p) as BlockEntityFirepit;
                    if (f2 == null) continue;
                    if (f2.Inventory[1].Empty || IsRot(f2.Inventory[1].Itemstack)) { other = p; break; }
                }
                if (other != null)
                {
                    Progress("the firepit at " + P(fp) + " is taken (" + CodeOf(be.Inventory[1]) + " on it, someone by it): cooking at the free one at " + P(other));
                    fp = other;
                    foreach (object s in ReachFor(fp)) yield return s;
                    be = ba.GetBlockEntity(fp) as BlockEntityFirepit;
                    if (be == null) throw new TaskFail("the firepit is gone");
                    ClearRot(be, fp);
                    PotOffIdle(be, fp);
                }
            }
            if (!be.Inventory[1].Empty)
                throw new TaskFail("something is cooking on that firepit already: " + CodeOf(be.Inventory[1])
                    + (be.Inventory[1].Itemstack.Collectible is BlockCookedContainerBase
                        ? " (a finished meal stands in it, and someone is at the fire — wait for them to take it, or cook at another firepit: firepit=x,y,z)"
                        : Roastable(be.Inventory[1].Itemstack)
                            ? " (someone's roast is on it and they are at the fire, and no other firepit within 40 m stands free — wait until it is done, or build another: campfire build=true)"
                            : ""));
            EmptyOutput(be, got);                                          // a finished pot would overwrite it
            FaceTowards(new Vec3d(fp.X + 0.5, fp.Y + 0.3, fp.Z + 0.5));
            PlayAnim("interactstatic");
            yield return 0.4;
            StopAnim("interactstatic");
            int pi = BagFind(isPot);
            if (bag[pi].TryPutInto(sapi.World, be.Inventory[1], 1) <= 0) throw new TaskFail("the firepit would not take the pot");
            workplaceUntouched = false;     // the pot stands on the fire now: unfinished work is this bot's (Workplaces.cs)
            bag[pi].MarkDirty();
            be.Inventory[1].MarkDirty();
            yield return 0.3;
            for (int k = 0; k < codes.Count; k++)
            {
                System.Func<ItemStack, bool> m = Matcher(codes[k]);
                int moved = 0;
                // One stack big enough first: stacks of other freshness do not join in the pot's slot (11.10: an onion
                // of one stack and three of another made «no meal comes of …»).
                int whole = -1;
                for (int i = 0; i < bag.Count && whole < 0; i++)
                {
                    if (!bag[i].Empty && m(bag[i].Itemstack) && bag[i].StackSize >= servings) whole = i;
                }
                if (whole >= 0)
                {
                    moved += bag[whole].TryPutInto(sapi.World, be.Inventory[3 + k], servings);
                    bag[whole].MarkDirty();
                }
                for (int i = 0; i < bag.Count && moved < servings; i++)
                {
                    if (bag[i].Empty || !m(bag[i].Itemstack)) continue;
                    moved += bag[i].TryPutInto(sapi.World, be.Inventory[3 + k], servings - moved);
                    bag[i].MarkDirty();
                }
                yield return 0.2;
            }
            SaveBag();
            be.MarkDirty(true);
            // The game's own check, as the pot window shows it.
            var pot = be.Inventory[1].Itemstack.Collectible as BlockCookingContainer;
            var stacks = new ItemStack[4];
            for (int k = 0; k < 4; k++) stacks[k] = be.Inventory[3 + k].Itemstack;
            int q;
            CookingRecipe recipe = pot.GetMatchingCookingRecipe(sapi.World, stacks, out q);
            if (recipe == null || q != servings)
            {
                // Take it all back: no meal comes of this mix.
                for (int k = 3; k <= 6; k++)
                {
                    if (be.Inventory[k].Empty) continue;
                    ItemStack back = be.Inventory[k].TakeOutWhole();
                    ItemStack rest = PutInBag(back);
                    if (rest != null) sapi.World.SpawnItemEntity(rest, new Vec3d(fp.X + 0.5, fp.Y + 0.6, fp.Z + 0.5));
                    be.Inventory[k].MarkDirty();
                }
                ItemStack potBack = be.Inventory[1].TakeOutWhole();
                if (potBack != null) PutInBag(potBack);
                be.Inventory[1].MarkDirty();
                be.MarkDirty(true);
                throw new TaskFail("no meal comes of " + string.Join(" + ", codes.ToArray()) + " x" + servings + " (each slot needs the same count, and the mix must fit a recipe)");
            }
            Progress("cooking " + recipe.Code + ", " + servings + " servings");
            Feed(be, 4);
            foreach (object s in LightFirepit(fp)) yield return s;
            double until = Seconds + 420;
            while (Seconds < until)
            {
                yield return 2.0;
                be = ba.GetBlockEntity(fp) as BlockEntityFirepit;
                if (be == null) throw new TaskFail("the firepit is gone");
                if (!be.Inventory[2].Empty && be.Inventory[2].Itemstack.Collectible is BlockCookedContainerBase) break;
                if (recipe.CooksInto != null && CookedInto(be, recipe)) break;
                if (!be.IsBurning)
                {
                    Feed(be, 2);
                    foreach (object s in LightFirepit(fp)) yield return s;
                }
                else if (be.Inventory[0].StackSize < 2) Feed(be, 2);
            }
            if (recipe.CooksInto != null)
            {
                // A recipe that cooks into things, not a meal (oil.json «rendered fat»: fat → fat-rendered, what seals a
                // crock): the game leaves the product in the pot's first cooking slot and the pot in the input slot
                // (BlockCookingContainer.DoSmelt) — taken out as a player takes them.
                if (!CookedInto(be, recipe)) throw new TaskFail(recipe.Code + " did not get done in 7 minutes");
                foreach (object s in ReachFor(fp)) yield return s;
                var made = new List<string>();
                for (int k = 3; k <= 6; k++)
                {
                    if (be.Inventory[k].Empty) continue;
                    ItemStack st = be.Inventory[k].TakeOutWhole();
                    made.Add(CodeOf(st) + " x" + st.StackSize);
                    ItemStack rest = PutInBag(st);
                    if (rest != null) sapi.World.SpawnItemEntity(rest, bot.ServerPos.XYZ.AddCopy(0, 0.25, 0));
                    be.Inventory[k].MarkDirty();
                }
                ItemStack potLeft = be.Inventory[1].TakeOutWhole();
                be.Inventory[1].MarkDirty();
                if (potLeft != null)
                {
                    // An emptied cooked pot is the fired one again (the game's emptiedBlockCode, SetServingsMaybeEmpty).
                    var cc = potLeft.Collectible as BlockCookedContainerBase;
                    string empty = cc == null || cc.Attributes == null ? null : cc.Attributes["emptiedBlockCode"].AsString(null);
                    if (cc != null && empty != null && cc.GetQuantityServings(sapi.World, potLeft) <= 0)
                    {
                        Block fired = sapi.World.GetBlock(new AssetLocation(empty));
                        if (fired != null) potLeft = new ItemStack(fired, 1);
                    }
                    made.Add("the pot back: " + CodeOf(potLeft));
                    ItemStack rest = PutInBag(potLeft);
                    if (rest != null) sapi.World.SpawnItemEntity(rest, bot.ServerPos.XYZ.AddCopy(0, 0.25, 0));
                }
                be.MarkDirty(true);
                SaveBag();
                job.Status = "cooked " + recipe.Code + " into " + string.Join(", ", made.ToArray()) + "; " + CarriedText();
                yield break;
            }
            ItemSlot cooked = be.Inventory[2];
            if (cooked.Empty || !(cooked.Itemstack.Collectible is BlockCookedContainerBase)) throw new TaskFail("the meal did not get done in 7 minutes");
            var meal = (BlockCookedContainerBase)cooked.Itemstack.Collectible;
            int served = 0;
            if ((bool?)o["bowls"] ?? true)
            {
                System.Func<ItemStack, bool> isBowl = st => st != null && st.Collectible.Code.Path.StartsWith("bowl-") && st.Collectible.Code.Path.EndsWith("-fired");
                while (!cooked.Empty && cooked.Itemstack.Collectible is BlockCookedContainerBase)
                {
                    int bi = BagFind(isBowl);
                    if (bi < 0)
                    {
                        BlockPos chest = NearestContainerWith(bot.ServerPos.XYZ, 16, isBowl);
                        if (chest == null) break;
                        // A full bag takes no bowl: the rest stays in the pot (served later), not the whole meal failed
                        // (12.10 Ждана cooked 4 servings and failed on «my bag is full» fetching a bowl).
                        bool noBowl = false;
                        IEnumerator<object> take = TakeFrom(chest, isBowl, 1, false).GetEnumerator();
                        while (true)
                        {
                            try
                            {
                                if (!take.MoveNext()) break;
                            }
                            catch (TaskFail)
                            {
                                noBowl = true;
                                break;
                            }
                            yield return take.Current;
                        }
                        if (noBowl) break;
                        bi = BagFind(isBowl);
                        if (bi < 0) break;
                        foreach (object s in ReachFor(fp)) yield return s;
                    }
                    PlayAnim("interactstatic");
                    yield return 0.5;
                    StopAnim("interactstatic");
                    // Keep the bowl in the saved inventory until after the animation: a stop/restart may
                    // cancel a coroutine at a yield. No yield is allowed while an item is in a DummySlot.
                    var bowl = new DummySlot(bag[bi].TakeOut(1));
                    bag[bi].MarkDirty();
                    if (!meal.ServeIntoStack(bowl, cooked, sapi.World)) { PutInBag(bowl.Itemstack); break; }
                    ItemStack overflow = PutInBag(bowl.Itemstack);
                    if (overflow != null) sapi.World.SpawnItemEntity(overflow, bot.ServerPos.XYZ.AddCopy(0, 0.25, 0));
                    served++;
                    cooked.MarkDirty();
                    be.MarkDirty(true);
                    SaveBag();
                }
                SaveBag();
            }
            if (!cooked.Empty) EmptyOutput(be, got);                       // the pot itself, full or emptied
            job.Status = "cooked " + recipe.Code + " (" + servings + " servings)" + (served > 0 ? ", served into " + served + " bowls" : "")
                + (got.Count > 0 ? "; took " + Summary(got) : "") + "; " + CarriedText();
        }

        /// <summary>Resume a supper from a cooked pot already carried. Uses the game's serving operation;
        /// needs neither another pot, ingredients nor a fire. Partial pots remain for the next call.</summary>
        IEnumerable<object> ServeCarriedMeal(JObject o)
        {
            System.Func<ItemStack, bool> isCookedPot = st => st != null
                && st.Collectible.Code.Path.StartsWith("claypot-") && st.Collectible is BlockCookedContainerBase;
            System.Func<ItemStack, bool> isBowl = st => st != null
                && st.Collectible.Code.Path.StartsWith("bowl-") && st.Collectible.Code.Path.EndsWith("-fired");
            int pi = -1;
            for (int i = 0; i < bag.Count; i++)
            {
                if (isCookedPot(bag[i].Itemstack) && EdibleMealPot(bag[i])) { pi = i; break; }
            }
            SaveBag();
            if (pi < 0) throw new TaskFail("no edible cooked pot: inspect with meal look=true; rotten cookware needs washing in water");
            int limit = Math.Max(1, Math.Min(6, (int?)o["n"] ?? 6));
            int served = 0;
            while (pi >= 0 && served < limit && isCookedPot(bag[pi].Itemstack))
            {
                var meal = (BlockCookedContainerBase)bag[pi].Itemstack.Collectible;
                if (!EdibleMealPot(bag[pi])) break;
                if (BagFind(isBowl) < 0) break;
                PlayAnim("interactstatic");
                yield return 0.5;
                StopAnim("interactstatic");
                // Re-read after yielding: eating and inventory changes may have happened meanwhile.
                int bi = BagFind(isBowl);
                if (bi < 0 || !isCookedPot(bag[pi].Itemstack) || !EdibleMealPot(bag[pi])) break;
                meal = (BlockCookedContainerBase)bag[pi].Itemstack.Collectible;
                var bowl = new DummySlot(bag[bi].TakeOut(1));
                bool ok = meal.ServeIntoStack(bowl, bag[pi], sapi.World);
                ItemStack overflow = PutInBag(bowl.Itemstack);
                if (overflow != null) sapi.World.SpawnItemEntity(overflow, bot.ServerPos.XYZ.AddCopy(0, 0.25, 0));
                bag[bi].MarkDirty();
                bag[pi].MarkDirty();
                SaveBag();
                if (!ok) break;
                served++;
            }
            SaveBag();
            if (served == 0) throw new TaskFail("served 0 bowls: need an empty bowl and edible food in the cooked pot");
            job.Status = "served " + served + " bowls from carried pot; " + CarriedText();
        }

        bool RottenPot(ItemSlot slot)
        {
            // Only cooked pots: a bowl/crock has different emptying rules. Never discard an edible meal.
            if (slot.Empty || !(slot.Itemstack.Collectible is BlockCookedContainer)) return false;
            var pot = (BlockCookedContainerBase)slot.Itemstack.Collectible;
            pot.UpdateAndGetTransitionStates(sapi.World, slot);
            foreach (ItemStack part in pot.GetContents(sapi.World, slot.Itemstack) ?? new ItemStack[0])
                if (part != null && part.Collectible.Code.Path == "rot") return true;
            return false;
        }

        /// <summary>Physically drop one rotten pot into open water, wait for the game's OnGroundIdle cleaning,
        /// then pick it up from dry land. Cancellation leaves the actual item in the world, not a temporary slot.</summary>
        IEnumerable<object> WashCarriedPot(JObject o)
        {
            int pi = -1;
            for (int i = 0; i < bag.Count; i++) if (RottenPot(bag[i])) { pi = i; break; }
            SaveBag();
            if (pi < 0) throw new TaskFail("no rotten cooked pot in my bag; edible meals are kept");
            var source = new BlockPos[1];
            foreach (object step in ReachFreshWater(o, source, 24)) yield return step;
            BlockPos water = source[0];
            FaceTowards(Center(water));
            PlayAnim("interactstatic");
            yield return 0.7;
            StopAnim("interactstatic");
            if (!RottenPot(bag[pi])) throw new TaskFail("the rotten pot is no longer in its slot");
            if (!PondSurface(water, false) || !DryWaterBank(bot.ServerPos.AsBlockPos))
                throw new TaskFail("the water access changed; the pot stays in my bag");
            string oldCode = CodeOf(bag[pi].Itemstack);
            string emptyCode = bag[pi].Itemstack.Collectible.Attributes["emptiedBlockCode"].AsString(null);
            if (emptyCode == null) throw new TaskFail("this cooked pot has no empty container definition");
            Block emptyPot = sapi.World.GetBlock(new AssetLocation(emptyCode));
            if (emptyPot == null) throw new TaskFail("unknown empty container: " + emptyCode);
            // Do not yield with the item outside a real inventory/entity.
            ItemStack one = bag[pi].TakeOut(1);
            EntityItem dropped = null;
            try { dropped = PutDown(one, new Vec3d(water.X + 0.5, water.Y + 0.15, water.Z + 0.5), 90) as EntityItem; }
            catch
            {
                PutInBag(one);
                SaveBag();
                throw;
            }
            if (dropped == null)
            {
                PutInBag(one);
                SaveBag();
                throw new TaskFail("could not put the pot in water");
            }
            bag[pi].MarkDirty();
            SaveBag();
            bool wasAlwaysActive = dropped.AlwaysActive;
            dropped.AlwaysActive = true;   // the item uses its own physics/cleaning, even without a nearby player
            dropped.State = EnumEntityState.Active;
            Progress("washing " + oldCode + " in water at " + P(water));
            try
            {
                double until = Seconds + 60;
                while (dropped.Alive && dropped.Itemstack != null && dropped.Itemstack.Collectible.Id != emptyPot.Id && Seconds < until)
                    yield return 0.5;
                if (!dropped.Alive || dropped.Itemstack == null) throw new TaskFail("the pot is no longer in the water; someone may have picked it up");
                bool clean = dropped.Itemstack.Collectible.Id == emptyPot.Id;
                if (bot.ServerPos.DistanceTo(dropped.ServerPos.XYZ) > 2.5)
                    throw new TaskFail("the pot drifted out of reach at " + P(dropped.ServerPos.XYZ) + "; it remains there");
                // Pick it up within arm's reach; never walk into the pond just to retrieve it.
                ItemStack rest = PutInBag(dropped.Itemstack.Clone());
                if (rest != null) throw new TaskFail("my bag is full; the pot remains at " + P(dropped.ServerPos.XYZ));
                dropped.Die(EnumDespawnReason.PickedUp);
                SaveBag();
                sapi.World.PlaySoundAt(CollectSound, bot, null, true, 16, 0.6f);
                if (!clean) throw new TaskFail("the water did not clean the pot in 60 seconds; retrieved it unchanged");
                job.Status = "washed 1 rotten pot in water at " + P(water) + "; recovered " + emptyPot.Code.ToShortString() + "; " + CarriedText();
            }
            finally
            {
                if (dropped.Alive) dropped.AlwaysActive = wasAlwaysActive;
                noCollect.Remove(dropped.EntityId);
                giftTo.Remove(dropped.EntityId);
            }
        }

        /// <summary>A recipe that cooks into things (CooksInto) done: its product lies in the pot's first cooking slot.</summary>
        static bool CookedInto(BlockEntityFirepit be, CookingRecipe recipe)
        {
            ItemStack want = recipe.CooksInto == null ? null : recipe.CooksInto.ResolvedItemstack;
            ItemSlot s = be.Inventory[3];
            return want != null && !s.Empty && s.Itemstack.Collectible.Code.Equals(want.Collectible.Code);
        }

        bool EdibleMealPot(ItemSlot slot)
        {
            if (slot.Empty || !(slot.Itemstack.Collectible is BlockCookedContainerBase)) return false;
            var pot = (BlockCookedContainerBase)slot.Itemstack.Collectible;
            pot.UpdateAndGetTransitionStates(sapi.World, slot);
            if (slot.Empty || pot.GetQuantityServings(sapi.World, slot.Itemstack) <= 0
                || pot.GetRecipeCode(sapi.World, slot.Itemstack) == null) return false;
            ItemStack[] contents = pot.GetContents(sapi.World, slot.Itemstack);
            bool food = false;
            foreach (ItemStack part in contents ?? new ItemStack[0])
            {
                if (part == null) continue;
                if (part.Collectible.Code.Path == "rot") return false;
                food = true;
            }
            return food;
        }
    }
}
