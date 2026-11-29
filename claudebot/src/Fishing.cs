using System;
using System.Collections.Generic;
using System.Reflection;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.MathTools;
using Vintagestory.API.Server;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    public partial class ClaudeBotSystem
    {
        // This reads the game's bite indicator; it never sets a catch, RNG, population or loot.
        static readonly FieldInfo FishingBite = typeof(EntityBobber).GetField("catchAccum", BindingFlags.Instance | BindingFlags.NonPublic);
        static readonly MethodInfo FishingThrow = typeof(ItemFishingPole).GetMethod("throwBobber", BindingFlags.Instance | BindingFlags.NonPublic);
        static readonly FieldInfo FishingBobberState = typeof(EntityBobber).GetField("bobberState", BindingFlags.Instance | BindingFlags.NonPublic);
        static readonly MethodInfo FishingKinds = typeof(EntityBobber).GetMethod("getRandomFishEntityProperties", BindingFlags.Instance | BindingFlags.NonPublic);

        /// <summary>
        /// Whether a fish of this water takes the bait (null: a bare hook), as the game decides it for a bite
        /// (EntityBobber.getRandomFishEntityProperties: the kinds of the place, then those whose baitTags hold the bait's
        /// baitTag). When none does, only junk bites there — the water's abundance is reckoned before the bait (23.10 lab:
        /// Всеволод, a dead worm, two bites, two sticks into his left hand, «landed 0 fish»).
        /// </summary>
        bool FishingTakes(EntityBobber b, ItemStack bait)
        {
            if (FishingKinds == null || b == null) return true;
            ItemStack kept = b.BaitStack;
            try
            {
                b.BaitStack = bait;
                return FishingKinds.Invoke(b, new object[] { bait, 0f, false }) != null;
            }
            catch (Exception) { return true; }
            finally { b.BaitStack = kept; }
        }

        /// <summary>What the fish of this water take, in words: «worms, meat, …», or null when no fish at all.</summary>
        string FishingTakesHere(EntityBobber b)
        {
            var kinds = new[] { new[] { "creature-earthworm", "worms" }, new[] { "redmeat-raw", "raw meat" },
                new[] { "fishingbait-redmeat", "stink bait" }, new[] { "fishingbait-dough", "dough bait" },
                new[] { "fishraw-freshwater-perch-european-adult", "a small fish" }, new[] { "fishraw-freshwater-chub-river-adult", "a tiny fish" } };
            var said = new List<string>();
            if (FishingTakes(b, null)) said.Add("a bare hook");
            foreach (string[] k in kinds)
            {
                Item it = sapi.World.GetItem(new AssetLocation(k[0]));
                if (it != null && FishingTakes(b, new ItemStack(it))) said.Add(k[1]);
            }
            return said.Count == 0 ? null : string.Join(", ", said.ToArray());
        }

        static string FishingTag(ItemStack st) => st == null ? "nobait" : st.Collectible.Attributes?["baitTag"].AsString("nobait") ?? "nobait";
        string fishingNow;          // what the fishing going on is at, for a second fish order (Jobs.cs MergeIntoRunning)
        bool fishingShutdownHook;
        ItemStack fishingHeld;

        long FishingPhysics(EntityBobber bobber)
        {
            bobber.AlwaysActive = true;
            bobber.State = EnumEntityState.Active;
            var physics = bobber.GetBehavior<EntityBehaviorPassivePhysics>();
            float accumulated = 0;
            // Same 30 Hz vanilla physics as Body.BotPhysics; never double-step a tracked entity.
            return sapi.Event.RegisterGameTickListener(dt =>
            {
                if (!bobber.Alive || bobber.IsTracked != 0 || physics == null) { accumulated = 0; return; }
                accumulated = Math.Min(accumulated + dt, .5f);
                const float step = 1f / 30f;
                while (accumulated >= step)
                {
                    physics.OnPhysicsTick(step);
                    physics.AfterPhysicsTick(step);
                    accumulated -= step;
                }
            }, 20);
        }

        /// <summary>Body and head at a point (the water, the bobber) as the bot is seen: Pos.Yaw by the walking rule, no
        /// tilt of the model (a non-player's model takes Pos.Pitch whole).</summary>
        void FaceFishing(Vec3d at)
        {
            FaceTowards(at);
            bot.Pos.Yaw = bot.ServerPos.Yaw;
            bot.Pos.Pitch = 0;
        }

        bool FishingWater(BlockPos p)
        {
            var ba = sapi.World.BlockAccessor;
            if (ba.GetChunkAtBlockPos(p) == null) return false;
            Block water = ba.GetBlock(p, BlockLayersAccess.Fluid);
            return (water.LiquidCode == "water" || water.LiquidCode == "saltwater")
                && ba.GetBlock(p.UpCopy(), BlockLayersAccess.Fluid).Id == 0 && Free(p) && Free(p.UpCopy()) && Free(p.UpCopy(2))
                && !DoorForbidden(p, false);
        }

        /// <summary>
        /// A place to stand and cast from: dry ground, a layer of snow on it, or the ice of a frozen lake, snowed over or bare,
        /// as a player stands on the ice by an open lead. 22.10 19:50–20:04 (e462, e463) Клод and Михаил in 3 m of the open water
        /// east of the base, on the snow over the ice by it: «no safe dry bank» five times — the ice is a block of the fluid
        /// layer (lakeice), taken for water under the feet, and the snow in the feet's cell for a wall.
        /// </summary>
        bool FishingBank(BlockPos p)
        {
            var ba = sapi.World.BlockAccessor;
            if (ba.GetChunkAtBlockPos(p) == null || ba.GetBlock(p, BlockLayersAccess.Fluid).Id != 0 || DoorForbidden(p, false)) return false;
            Block under = ba.GetBlock(p.DownCopy(), BlockLayersAccess.Fluid);
            if (under.Id == 0) return Standable(p);
            if (!FishingIce(under)) return false;
            // On the ice: the feet's cell empty or a layer of snow, the body's room over it.
            return (Free(p) || LowFloorTop(p) >= 0) && Free(p.UpCopy()) && (Free(p) || Free(p.UpCopy(2)));
        }

        static bool FishingIce(Block b) => b != null && b.Id != 0 && b.BlockMaterial == EnumBlockMaterial.Ice;

        /// <summary>
        /// Open water round a cell, where a cast lands for sure: the cell and the eight round it open water, and two more each
        /// way along the cast (the game's throw falls a block or so either side of where it is aimed). 22.10 21:01 Михаил on the
        /// live server, at a lead in the ice of a creek three blocks across: the bobber fell on the snowy bank beside the water
        /// cell aimed at, «bobber did not land in water».
        /// </summary>
        bool FishingOpen(BlockPos w, int dx, int dz)
        {
            for (int a = -1; a <= 1; a++)
            for (int b = -1; b <= 1; b++)
                if (!FishingWater(new BlockPos(w.X + a, w.Y, w.Z + b, 0))) return false;
            for (int k = -2; k <= 2; k += 4)
                if (dx != 0 || dz != 0)
                    if (!FishingWater(new BlockPos(w.X + dx * k, w.Y, w.Z + dz * k, 0))) return false;
            return true;
        }

        /// <summary>Over the line of a cast: nothing in the way but a layer of snow (on the ice, on the bank).</summary>
        bool FishingLineFree(BlockPos p) => (Free(p) || LowFloorTop(p) >= 0) && Free(p.UpCopy()) && Free(p.UpCopy(2));

        /// <summary>
        /// Open water under the sky in sight, beyond the reach of a cast's look (up to 128 m, as a player sees a lake from the
        /// shore): the nearest cell of water big enough for fish, or null. 22.10 19:57 (e461) the player: «нужно чтобы бот нашёл
        /// воду, что находится под открытым небом, они не дошли буквально чуть-чуть» — the open water lay 90 m east of the frozen
        /// lake they gave up at, and nothing told them so.
        /// </summary>
        BlockPos FishingWaterSeen(int from, int to)
        {
            var ba = sapi.World.BlockAccessor;
            BlockPos here = bot.ServerPos.AsBlockPos, best = null;
            double bestD = double.MaxValue;
            for (int dx = -to; dx <= to; dx += 2)
            for (int dz = -to; dz <= to; dz += 2)
            {
                int d2 = dx * dx + dz * dz;
                if (d2 > to * to || d2 <= from * from || d2 >= bestD) continue;
                int x = here.X + dx, z = here.Z + dz;
                if (ba.GetChunkAtBlockPos(new BlockPos(x, here.Y, z, 0)) == null) continue;
                int top = ba.GetRainMapHeightAt(x, z);              // the sky over it: the topmost block of the column
                if (Math.Abs(top - here.Y) > 24) continue;
                for (int y = top + 1; y >= top - 6; y--)
                {
                    var p = new BlockPos(x, y, z, 0);
                    if (FishingWater(p))
                    {
                        if (!FishingOpen(p, 0, 0) || PondSize(p) < PondMin) break;
                        best = p;
                        bestD = d2;
                        break;
                    }
                    if (!Free(p) || ba.GetBlock(p, BlockLayersAccess.Fluid).Id != 0) break;     // land, ice, a crown: no open water there
                }
            }
            return best;
        }

        // A stretch of water fished out, as the game counts it (ModSystemFishDepletion: catches by 8×8×8 cubes; at 12 no fish
        // bite there, back after 14 days): from about 10 a place is changed, as a player moves along the shore when the bites
        // thin (23.10, thinking tree Г2: «рыбалка — постоянный источник»).
        const float FishedOut = 10;

        float FishTaken(BlockPos water)
        {
            var dep = sapi.ModLoader.GetModSystem<ModSystemFishDepletion>();
            return dep == null ? 0 : dep.GetHarvestAmount(water);
        }

        static long FishCube(BlockPos p) => ((long)(p.X >> 3) << 40) ^ ((long)(p.Y >> 3) << 20) ^ (long)(p.Z >> 3);

        /// <summary>
        /// The biggest open water under the sky in sight (from..to m, as a player looks over the land for a lake), not fished
        /// out where it is seen: the cell of it, or null. The water's size as the game counts it (PondSize, up to 1200);
        /// between waters as big, the nearer.
        /// </summary>
        BlockPos FishingWaterBest(int from, int to)
        {
            var ba = sapi.World.BlockAccessor;
            BlockPos here = bot.ServerPos.AsBlockPos, best = null;
            int bestPond = 0;
            double bestD = double.MaxValue;
            for (int dx = -to; dx <= to; dx += 3)
            for (int dz = -to; dz <= to; dz += 3)
            {
                int d2 = dx * dx + dz * dz;
                if (d2 > to * to || d2 <= from * from) continue;
                int x = here.X + dx, z = here.Z + dz;
                if (ba.GetChunkAtBlockPos(new BlockPos(x, here.Y, z, 0)) == null) continue;
                int top = ba.GetRainMapHeightAt(x, z);
                if (Math.Abs(top - here.Y) > 24) continue;
                for (int y = top + 1; y >= top - 6; y--)
                {
                    var p = new BlockPos(x, y, z, 0);
                    if (FishingWater(p))
                    {
                        if (!FishingOpen(p, 0, 0)) break;
                        int pond = Math.Min(PondFull, PondSize(p));
                        if (pond < PondMin || FishTaken(p) >= FishedOut) break;
                        if (pond > bestPond || pond == bestPond && d2 < bestD) { best = p; bestPond = pond; bestD = d2; }
                        break;
                    }
                    if (!Free(p) || ba.GetBlock(p, BlockLayersAccess.Fluid).Id != 0) break;
                }
            }
            return best;
        }

        // The water a bobber sits in, counted as the game counts it (EntityBobber.getPondSize: water joined sideways and
        // downwards, up to 1200): no fish at all under 100, and the fewer the blocks the rarer the bite (abundance ×
        // blocks/1200, a bite after 5/abundance s of floating). What a player sees of a pond; never the fish maps.
        const int PondFull = 1200, PondMin = 100;
        readonly Dictionary<long, int> pondSeen = new Dictionary<long, int>();

        static long PondKey(BlockPos p) => ((long)p.X << 36) ^ ((long)(p.Y & 0x3ff) << 26) ^ (long)p.Z;

        int PondSize(BlockPos start)
        {
            if (pondSeen.TryGetValue(PondKey(start), out int known)) return known;
            var ba = sapi.World.BlockAccessor;
            var visited = new HashSet<long>();
            var queue = new Queue<BlockPos>();
            var cells = new List<long> { PondKey(start) };
            queue.Enqueue(start.Copy());
            int n = 0;
            int[][] ways = { new[] {0, 0, -1}, new[] {1, 0, 0}, new[] {0, 0, 1}, new[] {-1, 0, 0}, new[] {0, -1, 0} };
            while (queue.Count > 0 && n <= PondFull)
            {
                BlockPos at = queue.Dequeue();
                foreach (int[] w in ways)
                {
                    var p = new BlockPos(at.X + w[0], at.Y + w[1], at.Z + w[2], 0);
                    long k = PondKey(p);
                    if (!visited.Add(k)) continue;
                    if (ba.GetChunkAtBlockPos(p) == null || ba.GetBlock(p, BlockLayersAccess.Fluid).Id == 0) continue;
                    queue.Enqueue(p);
                    cells.Add(k);
                    if (++n > PondFull) break;
                }
            }
            if (pondSeen.Count > 20000) pondSeen.Clear();     // water changes; the next look counts again
            foreach (long c in cells) pondSeen[c] = n;
            return n;
        }

        /// <summary>How long a cast waits for a bite in a pond of this size: the game's slowest bite (abundance at its least,
        /// 0.2 × blocks/1200, never under 0.04) and a margin for the bobber to land, at least 90 s, at most 300.</summary>
        static double BiteWait(int pond)
        {
            double abundance = Math.Max(0.04, 0.2 * Math.Min(pond, PondFull) / PondFull);
            return Math.Max(90, Math.Min(300, 5 / abundance + 15));
        }

        // Visible surface only: do not inspect hidden fish population maps to choose a spot.
        List<BlockPos[]> FishingSpots(JObject o)
        {
            return FishingSpots(o, new int[1]);
        }

        /// <summary>The banks by water big enough for fish; biggestSmall[0]: the biggest water passed over as too small.</summary>
        List<BlockPos[]> FishingSpots(JObject o, int[] biggestSmall)
        {
            pondSeen.Clear();               // counted afresh at each look (a pond dug out or filled meanwhile)
            var found = new List<BlockPos[]>();
            var waters = new List<BlockPos>();
            Vec3d origin = bot.ServerPos.XYZ;
            int r = Math.Max(4, Math.Min(24, (int?)o["r"] ?? 16));
            bool explicitWater = o["pos"] != null || o["x"] != null;
            if (explicitWater)
            {
                if (o["pos"] == null && o["y"] == null) throw new TaskFail("fish: give water pos=x,y,z (including surface water y)");
                BlockPos target = TargetOf(o).AsBlockPos;
                if (origin.DistanceTo(target.ToVec3d()) > 32) throw new TaskFail("fish: water is too far away; walk nearer first");
                if (!FishingWater(target)) throw new TaskFail("fish: target is not open surface water");
                waters.Add(target);
            }
            else
            {
                var here = origin.AsBlockPos;
                for (int dx = -r; dx <= r; dx++)
                for (int dz = -r; dz <= r; dz++)
                {
                    if (dx * dx + dz * dz > r * r) continue;
                    for (int dy = -6; dy <= 3; dy++)
                    {
                        var p = new BlockPos(here.X + dx, here.Y + dy, here.Z + dz, 0);
                        if (FishingWater(p)) { waters.Add(p); break; }
                    }
                }
            }
            int[,] directions = { {1,0}, {-1,0}, {0,1}, {0,-1} };
            foreach (BlockPos water in waters)
            {
                // 19.10 Смоляной Бор: Ратибор cast four times into the pond by the plaza — no fish in a pond that small.
                int pond = PondSize(water);
                if (pond < PondMin)
                {
                    biggestSmall[0] = Math.Max(biggestSmall[0], pond);
                    continue;
                }
                for (int d = 0; d < 4; d++)
                {
                    int dx = directions[d,0], dz = directions[d,1];
                    // Measured native cast with pitch -0.25 lands about 8.5 m from this level bank.
                    var bank = new BlockPos(water.X + dx * 8, water.Y + 1, water.Z + dz * 8, 0);
                    if (!FishingBank(bank) || !FishingOpen(water, dx, dz)) continue;
                    // The line must pass over open water, not reeds, a wall or a fence.
                    bool clear = true;
                    for (int i = 1; i <= 7; i++)
                    {
                        var p = new BlockPos(water.X + dx * i, water.Y + 1, water.Z + dz * i, 0);
                        if (!FishingLineFree(p)) { clear = false; break; }
                    }
                    if (clear) found.Add(new[] {bank, water});
                }
            }
            // The water most worth the cast first (a bigger one bites oftener: abundance × blocks/1200), a stretch fished out last,
            // then the nearer bank (23.10, Г2: not the nearest water, the biggest).
            found.Sort((a, b) =>
            {
                int fa = FishTaken(a[1]) >= FishedOut ? 1 : 0, fb = FishTaken(b[1]) >= FishedOut ? 1 : 0;
                if (fa != fb) return fa.CompareTo(fb);
                int pa = Math.Min(PondFull, PondSize(a[1])), pb = Math.Min(PondFull, PondSize(b[1]));
                if (pa != pb) return pb.CompareTo(pa);
                return origin.SquareDistanceTo(a[0].ToVec3d()).CompareTo(origin.SquareDistanceTo(b[0].ToVec3d()));
            });
            return found;
        }

        string FishSpotOrder(JObject o)
        {
            NeedBot();
            int[] small = new int[1];
            var spots = FishingSpots(o, small);
            var list = new JArray();
            for (int i = 0; i < Math.Min(8, spots.Count); i++)
                list.Add(new JObject { ["bank"] = new JArray(spots[i][0].X,spots[i][0].Y,spots[i][0].Z),
                    ["water"] = new JArray(spots[i][1].X,spots[i][1].Y,spots[i][1].Z), ["pond"] = PondSize(spots[i][1]),
                    ["waitSec"] = (int)BiteWait(PondSize(spots[i][1])) });
            if (spots.Count == 0 && small[0] > 0)
                return "fishspot: [] — only small water near me (the biggest about " + small[0] + " blocks): fish live in ponds of "
                    + PondMin + "+ blocks; find a lake or a bigger pond";
            if (spots.Count == 0 && o["pos"] == null && o["x"] == null)
            {
                int r = Math.Max(4, Math.Min(24, (int?)o["r"] ?? 16));
                BlockPos seen = FishingWaterSeen(r - 2, 128);
                return "fishspot: [] — " + (seen == null ? "no open water under the sky within 128 m (frozen over, or none)"
                    : "the nearest open water I see: " + P(seen) + ", " + (int)HorizDist(bot.ServerPos.XYZ, seen.ToVec3d()) + " m to the "
                        + SideOf(bot.ServerPos.XYZ, seen.ToVec3d()) + " (fish walks over to it by itself)");
            }
            ItemStack held = bot.RightHandItemSlot.Itemstack;
            ItemStack attachedBait = held != null && held.Collectible is ItemFishingPole ? held.Attributes.GetItemstack("fishingBait") : null;
            var tackle = new JObject { ["fish"] = CountCarried(FishingCatchItem), ["looseBait"] = CountCarried(FishingBaitItem),
                ["attachedBait"] = attachedBait == null ? null : CodeOf(attachedBait),
                ["bobberId"] = held == null ? 0 : held.Attributes.GetLong("bobberEntityId"),
                ["clothId"] = held == null ? 0 : held.Attributes.GetInt("clothId") };
            return "fishspot: " + list.ToString(Newtonsoft.Json.Formatting.None)
                + "; tackle=" + tackle.ToString(Newtonsoft.Json.Formatting.None)
                + "; visible banks only, catches and path are not guaranteed";
        }

        bool FishingBaitItem(ItemStack stack)
        {
            return stack != null && stack.Collectible.Attributes != null && stack.Collectible.Attributes.IsTrue("isFishBait");
        }

        /// <summary>Puts one bait on the hook; true when it is a fish from the catch.</summary>
        bool FishingLoadBait(ItemSlot pole, string preference, HashSet<string> refused = null)
        {
            if (preference == "none" || pole.Itemstack.Attributes.GetItemstack("fishingBait") != null) return false;
            var named = Matcher(preference == "auto" ? "all" : preference);
            ItemSlot source = null;
            bool fromCatch = false;
            if (preference != "auto")
            {
                for (int i = 0; i < bag.Count && source == null; i++)
                    if (FishingBaitItem(bag[i].Itemstack) && named(bag[i].Itemstack) && !FoodIsReserved(bag[i].Itemstack)) source = bag[i];
                if (source == null && FishingBaitItem(bot.LeftHandItemSlot.Itemstack) && named(bot.LeftHandItemSlot.Itemstack)
                    && !FoodIsReserved(bot.LeftHandItemSlot.Itemstack))
                    source = bot.LeftHandItemSlot;
            }
            else
            {
                // Any bait the game takes (isFishBait) that the bot carries, the one easiest to come by first (23.10:
                // «должны быть доступны все циклы, любой способ наживки подходит, тот что добыть проще — приоритетнее»): a worm
                // (nobody's food; 19.10 Смоляной Бор, hungry, put its raw meat on the hook), a dead one, bait made for it, a small
                // fish from the catch («цикл рыба → мясо рыбы → рыба»: the game's bait fish, the tiniest first, only while
                // another raw fish stays in the bag to eat; Тихомир in the iron lab fished bare-hooked while the village
                // starved), raw meat last — it is food. What is kept back as food (FoodIsReserved) is never taken.
                int fish = CountCarried(FishingCatchItem), best = int.MaxValue;
                var slots = new List<ItemSlot>(bag);
                slots.Add(bot.LeftHandItemSlot);
                foreach (ItemSlot sl in slots)
                {
                    ItemStack st = sl == null ? null : sl.Itemstack;
                    if (!FishingBaitItem(st) || FoodIsReserved(st)) continue;
                    if (refused != null && refused.Contains(FishingTag(st))) continue;     // the fish of this water do not take it
                    string path = st.Collectible.Code.Path;
                    int rank;
                    if (path.StartsWith("creature-earthworm")) rank = path.Contains("dead") ? 1 : 0;
                    else if (path.StartsWith("fishingbait")) rank = 2;
                    else if (FishingCatchItem(st))
                    {
                        if (fish < 2) continue;
                        rank = st.Collectible.Attributes["baitTag"].AsString("") == "bait-fishtiny" ? 3 : 4;
                    }
                    else rank = 5;
                    if (rank < best) { best = rank; source = sl; }
                }
                fromCatch = source != null && FishingCatchItem(source.Itemstack);
            }
            if (source == null)
            {
                if (preference != "auto") throw new TaskFail("fish: no carried bait matching " + preference);
                return false;
            }
            // Same direct merge as dragging one bait onto an unbaited pole in the inventory.
            // Never replace old bait: native replacement may require a real IPlayer to return it.
            var move = new ItemStackMergeOperation(sapi.World, EnumMouseButton.Left, (EnumModifierKey)0, EnumMergePriority.DirectMerge, 1)
                { SourceSlot = source, SinkSlot = pole };
            pole.Itemstack.Collectible.TryMergeStacks(move);
            source.MarkDirty(); pole.MarkDirty(); SaveBag(); SyncGear();
            if (pole.Itemstack.Attributes.GetItemstack("fishingBait") == null) throw new TaskFail("fish: game rejected the bait");
            return fromCatch;
        }

        bool FishingHasRoom()
        {
            for (int i = 0; i < bag.Count; i++) if (bag[i].Empty) return true;
            return false;
        }

        double fishWormsTriedAt = -1e9;     // the last rub for worms a fish order made itself (FishSkill)

        /// <summary>Why the catch has no place, with the bag's own count (16.11 «Проба» e159: Путята, told «leave an empty bag
        /// slot for the catch», said «сумка теперь свободная» with 16 of 16 taken, and fished again ×3).</summary>
        string FishingNoRoom()
        {
            int used = 0;
            var codes = new List<string>();
            for (int i = 0; i < bag.Count; i++)
            {
                if (bag[i].Empty) continue;
                used++;
                codes.Add(CodeOf(bag[i]));
            }
            return "the bag is full: " + used + " of " + bag.Count + " places taken (the pole in my hand is not one of them) — the catch "
                + "needs one free place: put away or drop one thing first (one of: " + string.Join(", ", codes.ToArray()) + ")";
        }

        bool FishingCatchItem(ItemStack st)
        {
            return st != null && st.Collectible.Code.Path.StartsWith("fishraw-");
        }

        const double FishWalkMax = 160;      // the water named walked to by fish itself up to this; further, travel there first

        /// <summary>
        /// Up to the water named (pos=), as a player goes over to the lake he means to fish: legs of 40 m along the ground
        /// (under the crowns), the last to the water itself; nearer than 24 m nothing is walked (25.10 Железный Брод:
        /// Тихомир 50 m off the lake, «water is too far away; walk nearer first», and the outing was dropped).
        /// </summary>
        IEnumerable<object> FishWalkToWater(Vec3d water)
        {
            double d = HorizDist(bot.ServerPos.XYZ, water);
            if (d <= 24) yield break;
            BlockPos wp = water.AsBlockPos;
            if (d > FishWalkMax)
                throw new TaskFail("fish: the water at " + P(wp) + " is " + (int)d + " m away — travel " + wp.X + "," + wp.Z + " there first, then fish");
            IBlockAccessor ba = sapi.World.BlockAccessor;
            if (ba.GetChunkAtBlockPos(wp) != null && !FishingWater(wp))
                throw new TaskFail("fish: " + P(wp) + " is not open surface water (" + (ba.GetBlock(wp, BlockLayersAccess.Fluid).Code?.Path ?? "no water") + ")");
            Progress("fish: the water at " + P(wp) + " is " + (int)d + " m to the " + SideOf(bot.ServerPos.XYZ, water) + ": going over to it");
            string why = null;
            bool direct = false;
            for (int leg = 0; leg < 8 && HorizDist(bot.ServerPos.XYZ, water) > 24; leg++)
            {
                Vec3d me = bot.ServerPos.XYZ, to = water;
                double left = HorizDist(me, water), near = 12;
                if (left > 48 && !direct)
                {
                    int x = (int)Math.Floor(me.X + (water.X - me.X) * 40 / left), z = (int)Math.Floor(me.Z + (water.Z - me.Z) * 40 / left);
                    to = new Vec3d(x + .5, GroundUnderCrowns(x, z) + 1, z + .5);
                    near = 4;
                }
                why = null;
                IEnumerator<object> walk = WalkTo(to, near).GetEnumerator();
                while (true)
                {
                    try { if (!walk.MoveNext()) break; }
                    catch (TaskFail e) { why = e.Message; break; }
                    yield return walk.Current;
                }
                if (why == null) continue;
                if (direct) break;
                direct = true;              // a leg with no way: straight for the water once, the search may find a way round
            }
            double left2 = HorizDist(bot.ServerPos.XYZ, water);
            if (left2 > 32)
                throw new TaskFail("fish: could not get to the water at " + P(wp) + " (" + (int)left2 + " m left): " + (why ?? "the walk brought me no nearer")
                    + "; another bank of it (pos= nearer that side), or travel " + wp.X + "," + wp.Z);
        }

        IEnumerable<object> FishSkill(JObject o)
        {
            NeedBot();
            if (FishingBite == null || FishingThrow == null) throw new TaskFail("fish: this game version has no supported fishing adapter");
            int want = Math.Max(1, Math.Min(8, (int?)o["n"] ?? 1));
            double? asked = (double?)o["sec"];
            string bait = (string)o["bait"] ?? "auto";
            if (!FishingHasRoom()) throw new TaskFail("fish: " + FishingNoRoom());
            // No worm nor made bait carried, and the worm grunter in the bag: worms first, as a player rubs some up before
            // he goes to the water (16.11 «Проба» e159: Путята's `fish bait=auto` ×10 bare-hooked at a water whose fish take
            // no bare hook, the grunter in his bag — «туда-обратно wormgrunter», no bite all evening). Not again for 10 min
            // after a try that brought none (the next fish order goes on without).
            string wormsNote = null;
            if (bait == "auto" && CountCarried(st => st != null && (st.Collectible.Code.Path.StartsWith("creature-earthworm")
                    || st.Collectible.Code.Path.StartsWith("fishingbait"))) == 0
                && CountCarried(st => st != null && st.Collectible is ItemWormGrunter) > 0 && Seconds - fishWormsTriedAt > 600)
            {
                fishWormsTriedAt = Seconds;
                Progress("fish: no worms carried — rubbing some up with my worm grunter first");
                IEnumerator<object> w = WormsSkill(new JObject { ["n"] = 4 }).GetEnumerator();
                while (true)
                {
                    try { if (!w.MoveNext()) break; }
                    catch (TaskFail e) { wormsNote = "no worms for bait (" + e.Message + ")"; break; }
                    yield return w.Current;
                }
                if (wormsNote == null) { wormsNote = job.Status; fishWormsTriedAt = 0; }
                if (!FishingHasRoom()) throw new TaskFail("fish: " + wormsNote + "; " + FishingNoRoom());
            }
            if (!Equip(st => st != null && st.Collectible is ItemFishingPole))
                throw new TaskFail("fish: need a carried fishingpole (craft from 3 sticks and 3 flax twine or rope)");
            ItemSlot hand = bot.RightHandItemSlot;
            ItemStack poleStack = hand.Itemstack;
            var pole = (ItemFishingPole)poleStack.Collectible;
            // Native StopFishing also repairs saved pole IDs whose bobber no longer exists.
            pole.StopFishing(poleStack, bot);
            if (bait == "none" && poleStack.Attributes.GetItemstack("fishingBait") != null)
                throw new TaskFail("fish: this pole already has bait; use auto or an unbaited pole");
            int[] small = new int[1];
            if (o["pos"] != null || o["x"] != null)
            {
                if (o["pos"] == null && o["y"] == null) throw new TaskFail("fish: give water pos=x,y,z (including surface water y)");
                foreach (object s in FishWalkToWater(TargetOf(o))) yield return s;
            }
            var spots = FishingSpots(o, small);
            if (o["pos"] == null && o["x"] == null)
            {
                // The water here small or fished out, and a bigger one in sight within 128 m: over to it first.
                int localBest = 0;
                foreach (BlockPos[] sp in spots) if (FishTaken(sp[1]) < FishedOut) localBest = Math.Max(localBest, Math.Min(PondFull, PondSize(sp[1])));
                if (localBest < PondFull / 2)
                {
                    int r0 = Math.Max(4, Math.Min(24, (int?)o["r"] ?? 16));
                    BlockPos big = FishingWaterBest(r0 - 2, 128);
                    yield return null;
                    int bigPond = big == null ? 0 : Math.Min(PondFull, PondSize(big));
                    if (big != null && bigPond >= Math.Max(PondMin, localBest + Math.Max(200, localBest / 2)))
                    {
                        Progress("fish: a bigger water at " + P(big) + " (about " + bigPond + " blocks" + (localBest > 0 ? ", here " + localBest : "") + "), "
                            + (int)HorizDist(bot.ServerPos.XYZ, big.ToVec3d()) + " m to the " + SideOf(bot.ServerPos.XYZ, big.ToVec3d()) + ": going over to it");
                        foreach (object s in WalkTo(big.ToVec3d().Add(.5, 0, .5), 6)) yield return s;
                        spots = FishingSpots(o, small);
                    }
                }
            }
            if (spots.Count == 0 && small[0] > 0)
                throw new TaskFail("fish: this water is too small for fish: about " + small[0] + " blocks of water (fish live in ponds of "
                    + PondMin + "+ blocks); find a lake or a bigger pond");
            if (spots.Count == 0 && o["pos"] == null && o["x"] == null)
            {
                // No open water by here: the nearest in sight, walked up to as a player goes over to a lead in the ice, then
                // looked over again from there.
                int r = Math.Max(4, Math.Min(24, (int?)o["r"] ?? 16));
                BlockPos seen = FishingWaterBest(r - 2, 128) ?? FishingWaterSeen(r - 2, 128);
                yield return null;
                if (seen == null)
                    throw new TaskFail("fish: no open water under the sky within 128 m of me (frozen over, or none); go and look elsewhere "
                        + "(survey, scout), then fish there");
                Progress("fish: open water at " + P(seen) + ", " + (int)HorizDist(bot.ServerPos.XYZ, seen.ToVec3d()) + " m to the "
                    + SideOf(bot.ServerPos.XYZ, seen.ToVec3d()) + ": going over to it");
                foreach (object s in WalkTo(seen.ToVec3d().Add(.5, 0, .5), 6)) yield return s;
                spots = FishingSpots(o, small);
                if (spots.Count == 0)
                    throw new TaskFail("fish: open water at " + P(seen) + ", but nowhere by it to cast from: a bank or the ice level with the "
                        + "water, 8 blocks off it straight north, south, east or west, the line over it clear");
            }
            if (spots.Count == 0) throw new TaskFail("fish: no bank or ice level with the open water at pos to cast from, 8 blocks off it straight "
                + "north, south, east or west");
            BlockPos[] chosen = null;
            for (int i = 0; i < Math.Min(8, spots.Count); i++)
            {
                Vec3d stand = spots[i][0].ToVec3d().Add(.5,0,.5);
                if (bot.ServerPos.DistanceTo(stand) < .8 || PathExists(bot.ServerPos.XYZ, stand, 1)) { chosen = spots[i]; break; }
                yield return null;
            }
            if (chosen == null) throw new TaskFail("fish: could not reach the nearby banks");
            // A cast waits as long as the game may take to bring a bite in water this big (19.10: 90 s, then one empty cast
            // ended the outing — in a pond of a few hundred blocks the first bite may come after 100 s).
            int pond = PondSize(chosen[1]);
            double wait = asked.HasValue ? Math.Max(5, Math.Min(300, asked.Value)) : BiteWait(pond);
            string lastBait = null;
            bool lastBite = true, baitFromCatch = false;
            Vec3d bankPos = chosen[0].ToVec3d().Add(.5,0,.5);
            foreach (object step in WalkTo(bankPos, .35)) yield return step;
            if (bot.Swimming || !FishingBank(chosen[0])) throw new TaskFail("fish: must stand on a dry bank");
            int catches = 0, casts = 0, slipped = 0;
            var refused = new HashSet<string>();        // bait tags no fish of this water takes (FishingTakes)
            string takesNote = null;
            bool endedRefused = false;
            long physicsListener = 0;
            fishingHeld = poleStack;
            if (!fishingShutdownHook)
            {
                fishingShutdownHook = true;
                sapi.Event.ServerRunPhase(EnumServerRunPhase.Shutdown, () =>
                {
                    if (fishingHeld != null && bot != null)
                        StopAll("fishing stopped for server shutdown");
                });
            }
            try
            {
                int moves = 0;
                string outNote = null;
                while (catches < want && casts < want + 2)
                {
                    if (hand.Itemstack != poleStack) throw new TaskFail("fish: the pole left my hand");
                    if (FishTaken(chosen[1]) >= FishedOut)
                    {
                        // This stretch fished out (the game's 12 a cube): another bank of other water near, as a player moves on.
                        BlockPos[] next = null;
                        if (moves < 2)
                            foreach (BlockPos[] sp in FishingSpots(new JObject(), new int[1]))
                            {
                                if (FishCube(sp[1]) == FishCube(chosen[1]) || FishTaken(sp[1]) >= FishedOut) continue;
                                Vec3d st = sp[0].ToVec3d().Add(.5, 0, .5);
                                if (PathExists(bot.ServerPos.XYZ, st, 1)) { next = sp; break; }
                                yield return null;
                            }
                        if (next == null)
                        {
                            outNote = "this water is fished out here (" + (int)FishTaken(chosen[1]) + " of 12 taken from this stretch; the fish come back in about 14 days) — fish another water";
                            break;
                        }
                        moves++;
                        chosen = next;
                        pond = PondSize(chosen[1]);
                        if (!asked.HasValue) wait = BiteWait(pond);
                        bankPos = chosen[0].ToVec3d().Add(.5, 0, .5);
                        Progress("fish: fished out here — on to the bank at " + P(chosen[0]) + " (water of about " + pond + " blocks)");
                        foreach (object step in WalkTo(bankPos, .35)) yield return step;
                        if (bot.Swimming || !FishingBank(chosen[0])) throw new TaskFail("fish: must stand on a dry bank");
                    }
                    if (!FishingHasRoom()) break;
                    if (FishingLoadBait(hand, bait, refused)) baitFromCatch = true;
                    lastBait = CodeOf(poleStack.Attributes.GetItemstack("fishingBait"));
                    int before = CountCarried(FishingCatchItem);
                    Vec3d water = chosen[1].ToVec3d().Add(.5,.5,.5);
                    // The body faces the water as it is seen: the bot's model turns by Pos.Yaw (EntityShapeRenderer) on the
                    // walking rule (+sin/+cos); the pole's own rule is set only for the throw itself, below (e405).
                    FaceFishing(water);
                    // Native interact-start normally queues a player animation frame callback. Playerbot
                    // has no such reliable callback, so keep only its cast intent and time the wind-up here.
                    // Do not queue a dormant callback that could fire after cancellation or on a later cast.
                    poleStack.Attributes.SetLong("fishingEntityId", bot.EntityId);
                    PlayAnim("fishingpole-throw");
                    casts++;
                    // Invoke the SAME vanilla throw method; physics, bait transfer, rope and catches stay native.
                    yield return 1.35;
                    if (hand.Itemstack != poleStack) throw new TaskFail("fish: the pole left my hand during the cast");
                    if (poleStack.Attributes.GetLong("bobberEntityId") == 0)
                    {
                        // ItemFishingPole throws along Vec3d.AheadCopy (-sin/-cos) of Pos.Yaw, unlike bot walking (+sin/+cos):
                        // the pole's yaw and pitch for the throw only, within this tick, so no one sees the bot turn its back
                        // (20.10 e405: «Ратибор ловит рыбу, повернувшись к ней спиной»).
                        bot.ServerPos.Yaw = bot.Pos.Yaw = (float)Math.Atan2(bankPos.X - water.X, bankPos.Z - water.Z);
                        bot.ServerPos.Pitch = bot.Pos.Pitch = -.25f;
                        try { FishingThrow.Invoke(pole, new object[] { hand, bot }); }
                        finally { FaceFishing(water); }
                    }
                    double thrownBy = Seconds + 6;
                    EntityBobber bobber = null;
                    while (Seconds < thrownBy)
                    {
                        bobber = sapi.World.GetEntityById(poleStack.Attributes.GetLong("bobberEntityId")) as EntityBobber;
                        if (bobber != null) break;
                        yield return .1;
                    }
                    if (bobber == null) throw new TaskFail("fish: cast animation did not produce a bobber");
                    physicsListener = FishingPhysics(bobber);
                    PlayAnim("fishingpole-idle");
                    FaceFishing(bobber.ServerPos.XYZ);
                    Progress("fish: cast " + casts + ", bobber " + bobber.EntityId + ", waiting for a bite");
                    fishingNow = "cast " + casts + " of up to " + (want + 2) + ", " + catches + "/" + want + " fish so far, the bobber in water of about "
                        + pond + " blocks, waiting for a bite (up to " + (int)wait + " s a cast)";
                    double deadline = Seconds + wait, landingBy = Seconds + 8, watch = Seconds + .5;
                    bool wet = false, bite = false, looked = false, swap = false, notTaken = false;
                    while (Seconds < deadline && bobber.Alive)
                    {
                        if (hand.Itemstack != poleStack || bot.Swimming || bot.ServerPos.DistanceTo(bankPos) > 1.2)
                            throw new TaskFail("fish: interrupted or moved away from the bank");
                        wet |= bobber.Swimming;
                        // In the water: does a fish here take this bait at all? Else another carried bait that one does, as a
                        // player who sees no bite changes the bait; none such — said, not waited out for junk.
                        if (wet && !looked)
                        {
                            looked = true;
                            ItemStack on = bobber.BaitStack;
                            if (!FishingTakes(bobber, on))
                            {
                                refused.Add(FishingTag(on));
                                notTaken = true;
                                bool other = false;
                                if (bait == "auto")
                                {
                                    var seen = new HashSet<string>();
                                    var slots2 = new List<ItemSlot>(bag);
                                    slots2.Add(bot.LeftHandItemSlot);
                                    foreach (ItemSlot sl in slots2)
                                    {
                                        ItemStack st = sl == null ? null : sl.Itemstack;
                                        if (!FishingBaitItem(st) || FoodIsReserved(st) || !seen.Add(FishingTag(st)) || refused.Contains(FishingTag(st))) continue;
                                        if (FishingTakes(bobber, st)) other = true;
                                        else refused.Add(FishingTag(st));
                                    }
                                }
                                string here = FishingTakesHere(bobber);
                                takesNote = "the fish of this water do not take " + (on == null ? "a bare hook" : CodeOf(on))
                                    + (here == null ? "; no fish live here at all: the game keeps no kind of fish in this place, whatever the bait — fish another water" : "; they take " + here);
                                Progress("fish: " + takesNote + (other ? " — another bait from my bag instead" : ""));
                                if (other) { swap = true; break; }
                                break;
                            }
                        }
                        if (!wet && Seconds > landingBy)
                            throw new TaskFail("fish: bobber did not land in water at " + P(bobber.Pos.XYZ));
                        if ((float)FishingBite.GetValue(bobber) > 0) { bite = true; break; }
                        // Eyes on the bobber as it flies, lands and drifts, as a player watches for the bite.
                        if (Seconds >= watch)
                        {
                            FaceFishing(bobber.ServerPos.XYZ);
                            watch = Seconds + .5;
                        }
                        yield return .1;
                    }
                    if (notTaken && !bite)
                    {
                        pole.StopFishing(poleStack, bot);              // the bait comes back onto the pole
                        sapi.Event.UnregisterGameTickListener(physicsListener);
                        physicsListener = 0;
                        ItemStack back = poleStack.Attributes.GetItemstack("fishingBait");
                        if (back != null)
                        {
                            back.ResolveBlockOrItem(sapi.World);
                            poleStack.Attributes.RemoveAttribute("fishingBait");
                            ItemStack rest = PutInBag(back);
                            if (rest != null) sapi.World.SpawnItemEntity(rest, bot.ServerPos.XYZ);
                        }
                        hand.MarkDirty(); SyncGear(); SaveBag();
                        yield return .5;
                        if (swap) { casts--; continue; }
                        lastBite = false;
                        endedRefused = true;
                        break;
                    }
                    Progress("fish: reel at " + P(bobber.Pos.XYZ) + ", water=" + wet + ", bite=" + bite);
                    // A bite: a jerk of the rod at the bobber as the line is reeled in — the reel itself is not delayed, the
                    // game lets the fish go after 0.7 s (EntityBobber catchAccum).
                    if (bite)
                    {
                        FaceFishing(bobber.ServerPos.XYZ);
                        bot.AnimManager.StopAnimation("fishingpole-idle");
                        PlayAnim("fishingpole-throw");
                    }
                    // What the bite was, as the game keeps it (EntityBobber.TryCatchFish on the reel): a fish come up to the hook,
                    // the water's own fish, junk (one bite in twenty: mostly a stick), or nothing once the bite's 0.7 s are over.
                    string biteKind = FishingBobberState == null ? null : FishingBobberState.GetValue(bobber)?.ToString();
                    bool liveFish = bobber.caughtFish != null && bobber.caughtFish.Alive;
                    Dictionary<string, int> hadNow = CarriedCounts();
                    var lyingNow = new HashSet<long>();
                    foreach (Entity e in sapi.World.GetEntitiesAround(bot.ServerPos.XYZ, 8, 4, x => x is EntityItem && x.Alive)) lyingNow.Add(e.EntityId);
                    pole.StopFishing(poleStack, bot);
                    if (bite)
                    {
                        yield return .45;
                        StopAnim("fishingpole-throw");
                    }
                    sapi.Event.UnregisterGameTickListener(physicsListener);
                    physicsListener = 0;
                    hand.MarkDirty(); SyncGear(); SaveBag();
                    // A vanilla non-player drops caught items when its own hands cannot receive them: what fell by the bot
                    // now is the catch, picked up (23.10 lab: Всеволод «bite=True … landed 0 fish» — whatever came off the hook
                    // is looked for, not just what lies within a step).
                    yield return 1.0;
                    AutoCollect();
                    if (bite)
                        foreach (Entity e in sapi.World.GetEntitiesAround(bot.ServerPos.XYZ, 8, 4, x => x is EntityItem && x.Alive))
                        {
                            if (lyingNow.Contains(e.EntityId)) continue;
                            IEnumerator<object> take = PickUp((EntityItem)e).GetEnumerator();
                            while (true)
                            {
                                try { if (!take.MoveNext()) break; }
                                catch (TaskFail) { break; }
                                yield return take.Current;
                            }
                        }
                    int caught = Math.Max(0, CountCarried(FishingCatchItem) - before);
                    catches += caught;
                    var gained = new Dictionary<string, int>();
                    foreach (KeyValuePair<string, int> kv in CarriedCounts())
                    {
                        int had;
                        hadNow.TryGetValue(kv.Key, out had);
                        if (kv.Value > had && !kv.Key.StartsWith("fishraw-")) gained[kv.Key] = kv.Value - had;
                    }
                    string landed = caught > 0 ? "landed " + caught + " fish"
                        : !bite ? "no bite, nothing on the hook"
                        : gained.Count > 0 ? "pulled out " + Summary(gained) + " — junk, not a fish (one bite in twenty is junk)"
                        : "it bit, but the fish got away (" + (liveFish ? "a fish at the hook slipped off" : biteKind == "Baiting" ? "the bite was over before the reel"
                            : "the game gave nothing for this bite") + "): cast again";
                    if (bite && caught == 0) slipped++;
                    Progress("fish: " + landed + "; total " + catches + "/" + want);
                    lastBite = bite;
                    if (!bite || !wet) break; // Do not repeatedly drain bait or loop forever in a poor spot.
                }
                // Why nothing bit, in the game's own terms (EntityBobber: the kinds of fish of a place each take some baits;
                // with none on the hook only a few kinds bite; a place fished often gives less for a while).
                bool grunter = CountCarried(st => st != null && st.Collectible is ItemWormGrunter) > 0;
                string wormsHow = grunter ? " (worms: `worms n=4` with the grunter I carry, on soil away from the water's edge)"
                    : " (worms: a worm grunter — craft what=wormgrunter, a stick and a knife — then `worms n=4`)";
                string why = lastBite ? "" : endedRefused ? "; " + takesNote + " — bring that" + (takesNote != null && takesNote.Contains("worms") ? wormsHow : "")
                    + ", or fish another water" : "; no bite in " + (int)wait + " s (water of about " + pond + " blocks): "
                    + (lastBait == null
                        ? "with no bait on the hook only a few kinds of fish bite — put on a worm (worms) or a meat bait"
                        : FishTaken(chosen[1]) >= FishedOut / 2
                            ? "this water is fished out here (" + (int)FishTaken(chosen[1]) + " of 12 taken from this stretch: the game gives fewer bites; the fish come back in about 14 days) — fish another water"
                            : "the fish here may not take " + lastBait + " — try another bait, or another water");
                job.Status = "fish: " + (wormsNote != null ? wormsNote + "; then " : "") + catches + " fish in inventory, " + casts + " cast(s), water of about " + pond + " blocks, bait "
                    + (lastBait ?? "none") + (baitFromCatch ? " (a fish from the catch)" : "")
                    + (slipped > 0 ? "; " + slipped + " bite(s) without a fish (got away or junk: cast again, that is fishing)" : "")
                    + (outNote != null ? "; " + outNote : "")
                    + (catches < want ? "; target not reached" + why : "");
            }
            finally
            {
                // Job disposal runs this on stop, replacement, death/removal and normal completion.
                poleStack.Attributes.RemoveAttribute("fishingEntityId");
                pole.StopFishing(poleStack, bot);
                if (physicsListener != 0) sapi.Event.UnregisterGameTickListener(physicsListener);
                fishingHeld = null;
                fishingNow = null;
                bot.AnimManager.StopAnimation("fishingpole-throw");
                bot.AnimManager.StopAnimation("fishingpole-idle");
                bot.ServerPos.Pitch = bot.Pos.Pitch = 0;
                hand.MarkDirty(); SaveBag(); SyncGear();
            }
        }
    }
}
