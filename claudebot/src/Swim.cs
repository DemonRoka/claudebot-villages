using System;
using System.Collections.Generic;
using Vintagestory.API.Common;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// Water as a player takes it (25.10 eng-voda: «чиним воду, как минимум в плане плавания»): a lake or a
    /// river is swum across when the way round on land is much longer or there is none (the search's cost of a cell of
    /// water, below); a place on the water is reached swimming; short of air under ice the ice over the head is broken,
    /// under a roof of rock the body swims to open water; and how much of a walk was swum is told.
    /// The body swims by itself (the game's traverser steers a swimming body by FlyVector and pushes it up a bank it
    /// bumps into, WaypointsTraverser.OnGameTick); the game's search walks over water as over a floor (AStar.traversable:
    /// the liquid under the feet counts as ground, at its GetTraversalCost).
    /// </summary>
    public partial class ClaudeBotSystem
    {
        /// <summary>Water one swims in (not lava, not the ice of a lake: that is a block of the fluid layer too).</summary>
        bool SwimWater(BlockPos p)
        {
            Block fl = sapi.World.BlockAccessor.GetBlock(p, BlockLayersAccess.Fluid);
            return fl != null && fl.Id != 0 && fl.IsLiquid() && fl.LiquidCode != "lava";
        }

        bool LakeIce(BlockPos p) => sapi.World.BlockAccessor.GetBlock(p, BlockLayersAccess.Fluid) is BlockLakeIce;

        /// <summary>A goal on or in the water: its cell water, or water right under it (the top of a pond, where one swims).</summary>
        bool WetGoal(Vec3d target)
        {
            var c = new BlockPos((int)Math.Floor(target.X), (int)Math.Floor(target.Y + 0.01), (int)Math.Floor(target.Z), 0);
            return sapi.World.BlockAccessor.GetChunkAtBlockPos(c) != null && (SwimWater(c) || SwimWater(c.DownCopy()));
        }

        /// <summary>The top cell of the water at x z, from y up (y itself in it, or a cell over it); NoFeet when no water there.</summary>
        int WaterTop(int x, int y, int z)
        {
            var p = new BlockPos(x, y, z, 0);
            if (!SwimWater(p))
            {
                p.Y--;
                if (!SwimWater(p)) return NoFeet;
            }
            while (p.Y < y + 64 && SwimWater(p.UpCopy())) p.Y++;
            return p.Y;
        }

        // ---- how much was swum ----

        double swum;
        Vec3d swumFrom;

        /// <summary>Every tick (from TreadWater): the way the body swam, for the walk's report.</summary>
        void CountSwim()
        {
            if (bot == null || !bot.Swimming)
            {
                swumFrom = null;
                return;
            }
            Vec3d here = bot.ServerPos.XYZ;
            if (swumFrom != null)
            {
                double d = HorizDist(swumFrom, here);
                if (d < 2) swum += d;                       // not a teleport
            }
            swumFrom = here.Clone();
        }

        /// <summary>«, swam N m of it» for a walk that began with swum at `since`; empty under 3 m.</summary>
        string SwumWords(double since)
        {
            double m = swum - since;
            return m >= 3 ? ", swam " + (int)Math.Round(m) + " m of it" : "";
        }

        /// <summary>A swim that got no nearer, told as it is: the shore too high round there, or no bank that way.</summary>
        string SwimFail(Vec3d target, double left)
        {
            int h = ShoreHeight();
            return "cannot swim closer to " + P(target) + " (" + N(left) + " m left): "
                + (h >= 2 ? "the shore here stands " + h + " blocks over the water and no bank low enough to climb out on is within 32 m"
                    : "no bank I can climb out on that way")
                + "; steps from the bag up the shore (a block put at the water's edge), or a way round on land";
        }

        // ---- air ----

        /// <summary>The head under water, no air in it, and half the breath gone.</summary>
        bool ShortOfAirUnder()
        {
            EntityBehaviorBreathe b = bot.GetBehavior<EntityBehaviorBreathe>();
            if (b == null || b.HasAir || OxygenShare() >= 0.55f) return false;
            double eye = bot.ServerPos.Y + (bot.Swimming ? bot.Properties.SwimmingEyeHeight : bot.Properties.EyeHeight);
            return SwimWater(new BlockPos((int)Math.Floor(bot.ServerPos.X), (int)Math.Floor(eye), (int)Math.Floor(bot.ServerPos.Z), 0));
        }

        /// <summary>Lake ice right over the head in the water, within reach (a swimmer breaks out through it at once: under it
        /// no bank is climbed onto, the ice at the shore is a lid).</summary>
        bool IceOverHead()
        {
            double eye = bot.ServerPos.Y + (bot.Swimming ? bot.Properties.SwimmingEyeHeight : bot.Properties.EyeHeight);
            var p = new BlockPos((int)Math.Floor(bot.ServerPos.X), (int)Math.Floor(eye), (int)Math.Floor(bot.ServerPos.Z), 0);
            if (!SwimWater(p)) return false;
            for (int k = 0; k < 3 && SwimWater(p); k++) p.Y++;
            return LakeIce(p) && p.Y - eye <= 2.5;
        }

        BlockPos iceAt;
        double iceHitSince;

        /// <summary>
        /// Short of air with the head under water: what stands over it. Null when the way up is open (up is enough).
        /// Lake ice within reach over the head is hit as a player punches it (lake ice gives way to a hand in half a
        /// second, BlockLakeIce turns into water when broken) — the point under it is returned while the hits go on; with
        /// no hitting it (another's claim) or a roof of rock, the nearest open water within 16 blocks, else the nearest
        /// bank. `said` is filled with what is done, for the work's progress.
        /// </summary>
        Vec3d CappedAirWay(out string said)
        {
            said = null;
            IBlockAccessor ba = sapi.World.BlockAccessor;
            double eye = bot.ServerPos.Y + (bot.Swimming ? bot.Properties.SwimmingEyeHeight : bot.Properties.EyeHeight);
            var p = new BlockPos((int)Math.Floor(bot.ServerPos.X), (int)Math.Floor(eye), (int)Math.Floor(bot.ServerPos.Z), 0);
            BlockPos cap = null;
            for (int k = 0; k < 6; k++, p.Y++)
            {
                if (SwimWater(p)) continue;
                if (LakeIce(p) || !Free(p)) cap = p.Copy();
                break;
            }
            if (cap == null) return null;
            if (LakeIce(cap) && cap.Y - eye <= 2.5 && WorkBlocked(cap, null) == null)
            {
                if (iceAt == null || !iceAt.Equals(cap))
                {
                    iceAt = cap.Copy();
                    iceHitSince = Seconds;
                }
                if (Seconds - iceHitSince >= 0.5)
                {
                    Block ice = ba.GetBlock(cap, BlockLayersAccess.Fluid);
                    ice.OnBlockBroken(sapi.World, cap, null);
                    ba.MarkBlockDirty(cap);
                    iceAt = null;
                    said = "broke the ice over my head at " + P(cap) + " for air";
                    Log(said);
                }
                return Center(cap);
            }
            BlockPos open = OpenWaterNear(cap.Y, 16);
            if (open != null)
            {
                said = (LakeIce(cap) ? "ice" : "a roof") + " over the water at " + P(cap) + ": to open water at " + P(open);
                return Center(open);
            }
            BlockPos bank = NearestBank(bot.ServerPos.XYZ, new List<BlockPos>());
            if (bank != null) said = (LakeIce(cap) ? "ice" : "a roof") + " over the water at " + P(cap) + ": to the bank at " + P(bank);
            return bank == null ? null : Center(bank);
        }

        /// <summary>The nearest cell of water within r with air over it (no ice, no roof), its top about `level`.</summary>
        BlockPos OpenWaterNear(int level, int r)
        {
            var here = bot.ServerPos.AsBlockPos;
            BlockPos best = null;
            double bestD = double.MaxValue;
            for (int dx = -r; dx <= r; dx++)
                for (int dz = -r; dz <= r; dz++)
                {
                    double d = Math.Sqrt(dx * dx + dz * dz);
                    if (d > r || d >= bestD) continue;
                    for (int y = level - 2; y <= level + 1; y++)
                    {
                        var w = new BlockPos(here.X + dx, y, here.Z + dz, 0);
                        BlockPos up = w.UpCopy();
                        if (!SwimWater(w) || SwimWater(up) || LakeIce(up) || !Free(up) || !Free(up.UpCopy())) continue;
                        best = w;
                        bestD = d;
                        break;
                    }
                }
            return best;
        }

        // ---- a bank to climb out on ----

        /// <summary>
        /// The bank nearest within 12 blocks (Movement.cs NearestBank); none — the shore there too high over the water —
        /// within 32, along the shore, and `along` says so (what to tell). Null when none at all.
        /// </summary>
        BlockPos BankNear(Vec3d target, List<BlockPos> bad, out string along)
        {
            along = null;
            BlockPos b = NearestBank(target, bad, 12);
            if (b != null) return b;
            b = NearestBank(target, bad, 32);
            if (b != null) along = "the shore here is too high to climb out of the water: swimming along it to a low bank at " + P(b)
                + " (" + N(HorizDist(bot.ServerPos.XYZ, Center(b))) + " m)";
            return b;
        }

        /// <summary>How high the shore over the water stands round the bot (the lowest of the nearest dry columns within 3).</summary>
        int ShoreHeight()
        {
            var here = bot.ServerPos.AsBlockPos;
            int top = WaterTop(here.X, here.Y, here.Z);
            if (top == NoFeet) return 0;
            int low = int.MaxValue;
            for (int dx = -3; dx <= 3; dx++)
                for (int dz = -3; dz <= 3; dz++)
                {
                    var p = new BlockPos(here.X + dx, top + 1, here.Z + dz, 0);
                    if (SwimWater(p.DownCopy())) continue;
                    int h = 0;
                    while (h < 8 && !Free(p)) { p.Y++; h++; }
                    if (h > 0) low = Math.Min(low, h);
                }
            return low == int.MaxValue ? 0 : low;
        }

        // ---- nothing to do on the water ----

        const double WetIdleSec = 20;       // idle this long swimming: out to the bank
        double wetIdleSince;
        int ashoreJobs;

        /// <summary>
        /// Called while the bot has no work (Idle.cs LifeTick): swimming with nothing to do a while, it swims to the nearest
        /// bank one climbs out on, as a player does not tread water in a lake with nothing to do (27.10 Железный Брод: Лада's
        /// walk «к пруду» ended on the lake's top, «I am swimming there», and she trod water turning round on the spot for two
        /// minutes till the next order; treading water only holds a body up). A walk to a place on the water still ends
        /// there: the next order comes within seconds. True when the swim ashore was queued.
        /// </summary>
        bool AshoreWhenIdle()
        {
            if (!InWater())
            {
                wetIdleSince = 0;
                return false;
            }
            // Swimming (a body bobbing against a wall of the bank is now and then not, Swimming flickers: not reset by it);
            // standing in a ford or a shallow pond is no swim.
            if (!InDeepWater()) return false;
            if (wetIdleSince <= 0) wetIdleSince = Seconds;
            if (Seconds - wetIdleSince < WetIdleSec) return false;
            wetIdleSince = Seconds;                 // no bank now: looked for again in a while, not every tick
            BlockPos bank = NearestBank(bot.ServerPos.XYZ, new List<BlockPos>(), 32);
            if (bank == null)
            {
                Log("idle in the water at " + P(bot.ServerPos.AsBlockPos) + ": no bank to climb out on within 32 m");
                return false;
            }
            queue.Add(new BotJob { Id = "idle-ashore" + (++ashoreJobs), Verb = "ashore",
                Args = new Newtonsoft.Json.Linq.JObject { ["steps"] = "off" }, Steps = AshoreSkill(bank).GetEnumerator() });
            return true;
        }

        /// <summary>Swims to the bank and climbs out onto it as a player does, jumping up the edge; a bank it does not get
        /// onto (too high, reeds) — the next nearest, three more at most. Out is the feet out of the water (InWater): a
        /// swimmer bobbing at the wall of a bank is now and then not Swimming and on the ground (SwimTo ends there).</summary>
        IEnumerable<object> AshoreSkill(BlockPos bank)
        {
            Vec3d from = bot.ServerPos.XYZ.Clone();
            var bad = new List<BlockPos>();
            for (int k = 0; k < 4 && bank != null && InWater(); k++)
            {
                Vec3d to = Center(bank);
                IEnumerator<object> swim = SwimTo(to, 0.3, 40).GetEnumerator();
                while (true)
                {
                    bool more;
                    try { more = swim.MoveNext(); }
                    catch (TaskFail) { more = false; }
                    if (!more) break;
                    yield return swim.Current;
                }
                for (int j = 0; j < 3 && InWater() && HorizDist(bot.ServerPos.XYZ, to) < 2.5; j++)
                    foreach (object s in JumpOut(to)) yield return s;
                if (!InWater()) break;
                bad.Add(bank);
                bank = NearestBank(bot.ServerPos.XYZ, bad, 32);
            }
            string said = InWater() ? "nothing to do in the water at " + P(from) + ": found no bank to climb out on, still in the water at " + P(bot.ServerPos.XYZ)
                : "nothing to do in the water at " + P(from) + ": swam ashore to " + P(bot.ServerPos.XYZ);
            Log(said);
            job.Status = said;
        }

        /// <summary>
        /// The traverser's waypoints over water down to where the body is there (a swimmer in the water's top cell, a wader on
        /// a ford's floor): the search puts them in the air cell over the water, a block over the swimmer, and with the walk's reach of
        /// 0.4 (Paths.cs WaypointReach) and the game's height allowance none was ever reached — the swimmer turned round
        /// its waypoint until the walk took it for stuck (25.10 stand: «in the water: jumping out», back to its own bank).
        /// </summary>
        void WaterWaypoints()
        {
            var list = traverserWaypoints == null ? null : traverserWaypoints.GetValue(bot.wppathTraverser) as System.Collections.IList;
            if (list == null) return;
            for (int i = 0; i < list.Count; i++)
            {
                var w = list[i] as Vec3d;
                if (w == null) continue;
                var c = new BlockPos((int)Math.Floor(w.X), (int)Math.Floor(w.Y + 0.01), (int)Math.Floor(w.Z), 0);
                if (!SwimWater(c) && SwimWater(c.DownCopy())) w.Y = c.Y - 1.1;      // a swimmer at the top cell, a wader on the ford's floor
            }
        }

        // ---- the search across water ----

        // Still water costs the game's search 5 a cell for every walker on land and nothing for a sea creature
        // (BlockWater.GetTraversalCost): across a river 30 wide that was 150 over the way, the search went through all its
        // 8000 cells (0,7 s on the stand) and found nothing — a river was a wall. So, with water on the straight line, a
        // short search on land first (LandFirstDepth cells: a way round close by is walked, a ford or a pond's corner at
        // that cost of water too), and none — the search as a sea creature, water free (Doors.cs Search). Everything else
        // costs as for the land creature (fires, kilns: Costs.cs). The traverser searches again with the kind that found
        // the way (Paths.cs NavigateRoomy, KindFor).
        const int LandFirstDepth = 2500;
        BlockPos kindEnd;
        double kindAt;
        EnumAICreatureType kindLast = EnumAICreatureType.LandCreature;

        /// <summary>The kind of walker the last search to `end` found its way as (a few seconds back), else the land creature.</summary>
        EnumAICreatureType KindFor(BlockPos end)
            => kindEnd != null && kindEnd.Equals(end) && Seconds - kindAt < 5 ? kindLast : EnumAICreatureType.LandCreature;

        void KindWas(BlockPos end, EnumAICreatureType kind)
        {
            kindEnd = end.Copy();
            kindAt = Seconds;
            kindLast = kind;
        }

        /// <summary>Water on the straight line between two places (columns sampled a block apart, a few blocks round their heights).</summary>
        bool LineCrossesWater(BlockPos a, BlockPos b)
        {
            int n = Math.Max(Math.Abs(a.X - b.X), Math.Abs(a.Z - b.Z));
            if (n > 256) return false;
            int y1 = Math.Min(a.Y, b.Y) - 4, y2 = Math.Max(a.Y, b.Y) + 1;
            var p = new BlockPos(0, 0, 0, 0);
            for (int i = 0; i <= n; i++)
            {
                p.X = a.X + (int)Math.Round((b.X - a.X) * (double)i / Math.Max(1, n));
                p.Z = a.Z + (int)Math.Round((b.Z - a.Z) * (double)i / Math.Max(1, n));
                for (p.Y = y1; p.Y <= y2; p.Y++)
                {
                    if (SwimWater(p)) return true;
                }
            }
            return false;
        }
    }
}
