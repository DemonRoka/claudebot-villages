using System;
using System.Collections.Generic;
using Vintagestory.API.Common;
using Vintagestory.API.MathTools;

namespace ClaudeBot
{
    /// <summary>
    /// Out of a deep place under the ground — a cave it fell into, a ravine — as a player with no pickaxe gets out of one
    /// (21.10: «научи тело выбираться из глубокой пещеры»). Марфа at 511985 102 511835 in the lab: the ground 33
    /// blocks over her, claystone all round, 20 blocks in her bag; the steps' search builds a pillar only under the open sky
    /// (SkyOver looks some 10 blocks up), cuts no rock without a pick, and saw 87 cells — «no way there even with steps»,
    /// unstuck «walls or a drop all round», a turn of calling for help.
    ///
    /// Among the places it walks to from here (some 10 blocks round), a column it can go straight up to the open sky: every
    /// cell over the head free air or ground it digs with what it carries (CutOk), nothing over it that falls (gravel or sand
    /// would come down the shaft onto its head), no water; at the top, ground to step off onto. The cheapest — fewest blocks,
    /// fewest short, nearest. Blocks: the bag's, what is dug overhead on the way (each soil block dug is one put under the
    /// feet), and the rest dug from the soft ground of the cave first. Then up: the block over the head dug, a hop, a block
    /// under the feet — as a player pillars up a shaft — and a step off at the top.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        const int ShaftMax = 64, ShaftRound = 10, ShaftCells = 400;
        const int ShaftDeep = 6, ShaftLedge = 3;     // the land this much over the feet: deep; the top of the way up this near it
        const int ShaftTakeBack = 2;                // a pillar of so many blocks, or fewer, is taken back once off it

        class ShaftWay
        {
            public BlockPos Foot, Off;              // where it climbs from; where it steps off at the top
            public int Up, Dig, Yield;              // blocks under the feet; cells dug overhead; step blocks they give
            public List<BlockPos> Path;             // the walk to the foot
        }

        readonly Dictionary<string, double> shaftFailed = new Dictionary<string, double>();

        /// <summary>
        /// Out of the deep, toward `toward` (the way on is found from the top). did[0]: it got up and out. Fails with what
        /// it lacks when a way up is there but the blocks are short; says nothing when it is not under the ground.
        /// </summary>
        IEnumerable<object> ShaftOut(Vec3d toward, bool[] did)
        {
            if (stepsBusy || bot == null || !bot.Alive || bot.MountedOn != null || InDeepWater()) yield break;
            BlockPos here = StepStart();
            if (here == null) yield break;
            // Deep: under a roof of ground, or the land round about well over the feet (the bottom of a ravine, open to the
            // sky all the same). On the land itself a way that is not there is no matter for a shaft.
            int land = LandLevel(here);
            if (OpenAbove(here) && here.Y > land - ShaftDeep) yield break;
            string key = here.X + "," + here.Y + "," + here.Z;
            double when;
            if (shaftFailed.TryGetValue(key, out when) && Seconds - when < 60) yield break;
            if (shaftFailed.Count > 64) shaftFailed.Clear();
            ShaftWay way = ShaftFind(here, land);
            if (way == null)
            {
                shaftFailed[key] = Seconds;
                // The reason as it is (21.10 eng-mod: «rock wants a pickaxe» with an iron one in the bag at Ледовая, 79 under
                // the land, where no shaft of 64 reaches).
                string cause = land - here.Y > ShaftMax ? "the land is " + (land - here.Y) + " over me, more than a shaft of " + ShaftMax + " goes"
                    : CarriedTier(EnumTool.Pickaxe) == 0 ? "rock wants a pickaxe"
                    : "each meets what I may not dig: something built, water, falling ground, rock too hard";
                Progress("deep under the ground at " + P(here) + ": no column within " + ShaftRound + " m goes up to the open sky through "
                    + "air or ground I can dig with what I carry (" + cause + ") — another way out is needed");
                yield break;
            }
            int need = Math.Max(0, way.Up - way.Yield);
            Progress("deep under the ground at " + P(here) + ": a way up at " + P(way.Foot) + " — " + way.Up + " block(s) under my feet, "
                + way.Dig + " cell(s) dug overhead; blocks: " + StepBlocksCarried(false) + " in my bag, " + way.Yield + " from the digging");
            stepsBusy = true;
            try
            {
                // Short of blocks: the soft ground of the cave dug first (not the column, nor round its foot).
                if (StepBlocksCarried(false) < need)
                {
                    var guard = new StepPlan();
                    for (int i = 0; i <= way.Up + 2; i++)
                        guard.Moves.Add(new StepMove { Kind = MoveWalk, From = way.Foot.UpCopy(i), To = way.Foot.UpCopy(i) });
                    foreach (BlockPos c in way.Path) guard.Moves.Add(new StepMove { Kind = MoveWalk, From = c, To = c });
                    foreach (object s in DigStepBlocks(need, 0, guard, true)) yield return s;
                }
                int have = StepBlocksCarried(false);
                if (have < need)
                {
                    shaftFailed[key] = Seconds;
                    throw new TaskFail("deep under the ground: a way up at " + P(way.Foot) + " takes " + way.Up + " block(s) to stand on, the digging "
                        + "overhead gives " + way.Yield + ", I have " + have + " and found no more soft ground here to dig", "no_item");
                }
                if (!SameCell(BodyFeet(), way.Foot))
                {
                    foreach (object s in WalkLeg(way.Path)) yield return s;
                    foreach (object s in CenterOn(Center(way.Foot))) yield return s;
                }
                if (!SameCell(BodyFeet(), way.Foot)) throw new TaskFail("could not get to the foot of the way up at " + P(way.Foot) + " (at " + P(bot.ServerPos.XYZ) + ")");
                int put = 0, dug = 0;
                for (int i = 0; i < way.Up; i++)
                {
                    BlockPos feet = FeetCell(bot.ServerPos.XYZ);       // over a lowered block of the pillar (stone path, e427)
                    BlockPos over = feet.UpCopy(2);
                    if (!Free(over))
                    {
                        string name = BlockName(over);
                        var ok = new bool[1];
                        foreach (object s in DigByHand(over, ok)) yield return s;
                        if (!ok[0] || !Free(over)) throw new TaskFail("on the way up at " + P(feet) + ": could not dig the " + name + " over my head");
                        dug++;
                        foreach (object s in PickUpStepBlocks(bot.ServerPos.XYZ, 2)) yield return s;
                    }
                    ItemSlot slot = StepSlot(false);
                    if (slot == null) throw new TaskFail("ran out of blocks to stand on at " + P(feet) + " on the way up, " + (way.Up - i) + " more needed");
                    var up = new bool[1];
                    foreach (object s in PillarUp(feet, slot, up)) yield return s;
                    if (!up[0]) throw new TaskFail("could not put a block under my feet at " + P(feet) + " on the way up: " + BlockName(feet.DownCopy()) + " under it");
                    put++;
                }
                foreach (object s in WalkPlain(Center(way.Off), 0.3)) yield return s;
                if (bot.ServerPos.Y < way.Off.Y - 0.4 || HorizDist(bot.ServerPos.XYZ, Center(way.Off)) > 1.0)
                    throw new TaskFail("up the shaft at " + P(way.Foot) + " but not off it onto " + P(way.Off) + " (at " + P(bot.ServerPos.XYZ) + ")");
                StepCrossed(way.Foot);
                // A pillar of a block or two at the foot of a ledge walked to is taken back from the top, as a player hopping
                // up a step takes his block: left there it stands in a way others walk — «Брод» №28 (01.11): Велимир's way up
                // from y 72 was his own stair, the pillar went onto its 4th step at 512115 112 513906, and the next morning
                // `spiral down` read the stair of 46 steps as one of 3. A shaft out of a cave (more blocks) stays: the way.
                int back = 0;
                if (put > 0 && put <= ShaftTakeBack)
                {
                    for (int i = put - 1; i >= 0; i--)
                    {
                        BlockPos c = way.Foot.UpCopy(i);
                        if (Free(c)) continue;
                        var ok = new bool[1];
                        foreach (object s in DigByHand(c, ok)) yield return s;
                        if (!ok[0] || !Free(c)) break;
                        back++;
                    }
                    if (back > 0) foreach (object s in PickUpStepBlocks(Center(way.Foot), 3)) yield return s;
                }
                string line = "out of the deep at " + P(here) + ": up " + put + " on a pillar at " + P(way.Foot) + (dug > 0 ? ", " + dug + " dug overhead" : "")
                    + (back > 0 ? ", " + back + " taken back" : "") + "; now at " + P(bot.ServerPos.XYZ);
                Progress(line);
                Log(line);
                did[0] = true;
            }
            finally
            {
                stepsBusy = false;
            }
        }

        /// <summary>
        /// Shut in with a door beside (a ruin's room under the ground, a cellar, a hut): out through it to its far side, as a
        /// player opens the door he came in by. did[0]: it went through. 21.10 lab: Будимир in an old ruin at 512509 105
        /// 511630, its ruined door a step west, «заперт в этом помещении, выхода не найду» — the steps, the shaft and
        /// unstuck look at ground and blocks, never at a door.
        /// </summary>
        IEnumerable<object> DoorOut(bool[] did)
        {
            if (bot == null || !bot.Alive) yield break;
            BlockPos feet = BodyFeet();
            Vec3d start = bot.ServerPos.XYZ.Clone();
            foreach (int dy in new[] { 0, -1, 1 })
            {
                foreach (BlockFacing f in BlockFacing.HORIZONTALS)
                {
                    for (int k = 1; k <= 2; k++)
                    {
                        var d = new BlockPos(feet.X + f.Normali.X * k, feet.Y + dy, feet.Z + f.Normali.Z * k, 0);
                        bool opened;
                        if (!IsDoor(d, out opened)) continue;
                        var from = new BlockPos(d.X - f.Normali.X, feet.Y, d.Z - f.Normali.Z, 0);
                        var to = new BlockPos(d.X + f.Normali.X, feet.Y, d.Z + f.Normali.Z, 0);
                        if (!Standable(to) && !Standable(to.DownCopy()) && !Free(to)) continue;
                        string fail = null;
                        IEnumerator<object> go = PassDoor(d, from, to).GetEnumerator();
                        while (true)
                        {
                            try { if (!go.MoveNext()) break; }
                            catch (TaskFail e) { fail = e.Message; break; }
                            yield return go.Current;
                        }
                        if (fail == null && bot.ServerPos.XYZ.DistanceTo(start) >= 1.0)
                        {
                            Progress("out through the door at " + P(d) + "; now at " + P(bot.ServerPos.XYZ));
                            did[0] = true;
                            yield break;
                        }
                        Progress("the door at " + P(d) + " did not let me out" + (fail != null ? ": " + Clip(fail, 100) : ""));
                    }
                }
            }
        }

        /// <summary>The cheapest way up (see the class) from the places walked to from `from`, or null.</summary>
        ShaftWay ShaftFind(BlockPos from, int land)
        {
            var parent = new Dictionary<long, BlockPos>();
            var order = new List<BlockPos> { from };
            var queue = new Queue<BlockPos>();
            parent[Key(from)] = null;
            queue.Enqueue(from);
            while (queue.Count > 0 && order.Count < ShaftCells)
            {
                BlockPos c = queue.Dequeue();
                foreach (BlockFacing f in BlockFacing.HORIZONTALS)
                {
                    BlockPos n = c.AddCopy(f), to = null;
                    if (Standable(n)) to = n;
                    else if (Standable(n.UpCopy()) && Free(c.UpCopy(2))) to = n.UpCopy();
                    else if (Free(n) && Free(n.UpCopy()))
                    {
                        for (int k = 1; k <= 3 && to == null; k++)
                        {
                            BlockPos d = n.DownCopy(k);
                            if (Standable(d)) to = d;
                            else if (!Free(d)) break;
                        }
                    }
                    if (to == null || Math.Abs(to.X - from.X) > ShaftRound || Math.Abs(to.Z - from.Z) > ShaftRound || parent.ContainsKey(Key(to))) continue;
                    parent[Key(to)] = c;
                    order.Add(to);
                    queue.Enqueue(to);
                }
            }
            ShaftWay best = null;
            double bestCost = double.MaxValue;
            int carried = StepBlocksCarried(false);
            foreach (BlockPos c in order)
            {
                ShaftWay w = ShaftColumn(c, land);
                if (w == null) continue;
                double cost = w.Up + 2 * w.Dig + 4 * Math.Max(0, w.Up - w.Yield - carried) + HorizDist(Center(c), Center(from));
                if (cost >= bestCost) continue;
                bestCost = cost;
                var path = new List<BlockPos>();
                for (BlockPos p = c; p != null && !SameCell(p, from); p = parent[Key(p)]) path.Insert(0, p);
                w.Path = path;
                best = w;
            }
            return best;
        }

        /// <summary>Straight up from foot to the open sky (see the class), or null when that column does not go.</summary>
        ShaftWay ShaftColumn(BlockPos foot, int land)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            if (WorkBlocked(foot, null) != null || !NaturalGround(foot.DownCopy())) return null;
            int dig = 0, give = 0;
            // The cells the body passes through: over the head first (foot+2), one more each block put under the feet.
            for (int up = 1; up <= ShaftMax; up++)
            {
                BlockPos head = foot.UpCopy(up + 1);
                if (!ShaftCell(head, ref dig, ref give)) return null;
                BlockPos feet = foot.UpCopy(up);
                if (feet.Y < land - ShaftLedge || !OpenAbove(feet)) continue;     // (a ledge on the wall is no way out)
                // At the top: ground beside to step off onto, out under the sky too.
                foreach (BlockFacing f in BlockFacing.HORIZONTALS)
                {
                    BlockPos n = feet.AddCopy(f);
                    BlockPos off = Standable(n) ? n : Standable(n.UpCopy()) && Free(feet.UpCopy(2)) ? n.UpCopy() : null;
                    if (off == null || !OpenAbove(off) || !NaturalGround(off.DownCopy())) continue;
                    // (the cell over the top's head: a hop off needs it, and nothing in it may fall on the pillar)
                    if (Falls(ba.GetBlock(feet.UpCopy(2), BlockLayersAccess.Solid))) continue;
                    return new ShaftWay { Foot = foot, Off = off, Up = up, Dig = dig, Yield = give };
                }
            }
            return null;
        }

        // ---- out of a cave by its mouth, on foot (12.11 «Проба» e27) ----
        // Василиса's straight walk over a thin crust south of «валундрагм» went down a sinkhole into a cave (48723 104 60567,
        // shale 12 thick over her, a flint shovel in her bag): unstuck looked 12 m round, no stair to dig, no shaft without a
        // pick — «no way out on foot within 12 m», twice; the cave's mouth was 16 m east, and a walk of the agent's found it a
        // minute later. A player walks out of a cave by its mouth: the way on foot to the open sky on the land, further off.

        const int MouthReach = 48, MouthCells = 5000;

        /// <summary>
        /// The way on foot from `from` (under the ground) to the nearest place out under the open sky on the land (a cave's
        /// mouth, not the bottom of the hole it came down: the land round no more than ShaftDeep over it), as the cells to walk
        /// through (the last that place); null when there is none within MouthReach. The steps a walker takes: level, one up
        /// with room for the head, down up to three; not into water.
        /// </summary>
        List<BlockPos> MouthWay(BlockPos from)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var parent = new Dictionary<long, BlockPos>();
            parent[Key(from)] = null;
            var queue = new Queue<BlockPos>();
            queue.Enqueue(from);
            var land = new Dictionary<long, int>();             // LandLevel by 4×4 columns: the rain map read once for each
            while (queue.Count > 0 && parent.Count < MouthCells)
            {
                BlockPos c = queue.Dequeue();
                if (!SameCell(c, from) && OpenAbove(c))
                {
                    long lk = ((long)(c.X >> 2) << 32) ^ (uint)(c.Z >> 2);
                    int lv;
                    if (!land.TryGetValue(lk, out lv)) land[lk] = lv = LandLevel(c);
                    if (c.Y >= lv - ShaftDeep)
                    {
                        var path = new List<BlockPos>();
                        for (BlockPos p = c; p != null && !SameCell(p, from); p = parent[Key(p)]) path.Insert(0, p);
                        return path;
                    }
                }
                foreach (BlockFacing f in BlockFacing.HORIZONTALS)
                {
                    BlockPos n = c.AddCopy(f), to = null;
                    if (ba.GetChunkAtBlockPos(n) == null) continue;
                    if (Standable(n)) to = n;
                    else if (Standable(n.UpCopy()) && Free(c.UpCopy(2))) to = n.UpCopy();
                    else if (Free(n) && Free(n.UpCopy()))
                    {
                        for (int k = 1; k <= 3 && to == null; k++)
                        {
                            BlockPos d = n.DownCopy(k);
                            if (Standable(d)) to = d;
                            else if (!Free(d)) break;
                        }
                    }
                    if (to == null || Math.Abs(to.X - from.X) > MouthReach || Math.Abs(to.Z - from.Z) > MouthReach || parent.ContainsKey(Key(to))) continue;
                    if (ba.GetBlock(to, BlockLayersAccess.Fluid).Id != 0) continue;
                    parent[Key(to)] = c;
                    queue.Enqueue(to);
                }
            }
            return null;
        }

        /// <summary>
        /// Under the ground (no open sky over the feet): out by the cave's mouth on foot (MouthWay), the way walked point by
        /// point (Steps.cs WalkLeg). did[0]: it stands under the open sky now. Says nothing when it is not under the ground;
        /// fails as the walk fails.
        /// </summary>
        IEnumerable<object> MouthOut(bool[] did)
        {
            if (stepsBusy || bot == null || !bot.Alive || bot.MountedOn != null || InDeepWater()) yield break;
            BlockPos here = StepStart() ?? BodyFeet();
            if (OpenAbove(here)) yield break;
            List<BlockPos> way = MouthWay(here);
            yield return null;
            if (way == null || way.Count == 0)
            {
                Progress("under the ground at " + P(here) + ": no way on foot out to the open sky within " + MouthReach + " m");
                yield break;
            }
            BlockPos mouth = way[way.Count - 1];
            Progress("under the ground at " + P(here) + ": out on foot by the mouth at " + P(mouth) + ", " + way.Count + " cells");
            foreach (object s in WalkLeg(way)) yield return s;
            // Onto the mouth's middle: a walk ends 0.6 short of it, still under the roof's edge (the sandbox, 12.11).
            if (HorizDist(bot.ServerPos.XYZ, Center(mouth)) < 1.6) foreach (object s in CenterOn(Center(mouth))) yield return s;
            BlockPos at = StepStart() ?? BodyFeet();
            if (OpenAbove(at)) did[0] = true;
        }

        /// <summary>
        /// The open sky over the feet, all the way up (the game's rain map: the highest block that keeps the rain off), nothing
        /// but air, leaves, plants or a trunk between. SkyOver looks some 10 blocks up: 21.10 lab, at the bottom of a ravine
        /// 33 deep Марфа's way up «got out» onto a ledge one block up — 10 blocks of air over it, the andesite 112, the
        /// ground 135.
        /// </summary>
        bool OpenAbove(BlockPos feet)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            int top = ba.GetRainMapHeightAt(feet.X, feet.Z);
            if (top - feet.Y > 96) return false;
            for (int y = feet.Y + 2; y <= top; y++)
            {
                Block b = ba.GetBlock(new BlockPos(feet.X, y, feet.Z, 0), BlockLayersAccess.Solid);
                if (b == null || b.Id == 0 || b.BlockMaterial == EnumBlockMaterial.Leaves || b.BlockMaterial == EnumBlockMaterial.Plant || IsTreeLog(b)) continue;
                return false;
            }
            return true;
        }

        /// <summary>
        /// The feet's level on the land round about: the median of the ground (the rain map's top block, a step over it) at
        /// 10 and 16 blocks in eight directions. Trees lift a few of them; the median keeps to the ground.
        /// </summary>
        int LandLevel(BlockPos at)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var ys = new List<int>();
            foreach (int r in new[] { 10, 16 })
                for (int i = 0; i < 8; i++)
                {
                    double a = i * Math.PI / 4;
                    int x = at.X + (int)Math.Round(Math.Cos(a) * r), z = at.Z + (int)Math.Round(Math.Sin(a) * r);
                    if (ba.GetChunkAtBlockPos(new BlockPos(x, at.Y, z, 0)) == null) continue;
                    ys.Add(ba.GetRainMapHeightAt(x, z) + 1);
                }
            if (ys.Count == 0) return at.Y;
            ys.Sort();
            return ys[ys.Count / 2];
        }

        /// <summary>A cell the shaft passes: free, or ground dug with what the bot carries that gives nothing falling onto it.</summary>
        bool ShaftCell(BlockPos q, ref int dig, ref int give)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            if (ba.GetBlock(q, BlockLayersAccess.Fluid).Id != 0) return false;
            if (Falls(ba.GetBlock(q.UpCopy(), BlockLayersAccess.Solid))) return false;      // it would come down the shaft
            if (Free(q)) return true;
            Block b = ba.GetBlock(q, BlockLayersAccess.Solid);
            if (Falls(b) || !CutOk(q)) return false;
            dig++;
            if (StepBlockKind(b, false)) give++;
            return true;
        }
    }
}
