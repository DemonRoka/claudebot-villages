using System;
using System.Collections.Generic;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// Using a block the way a player does: only the block under the crosshair opens, so it has to be within reach and
    /// the first thing the eye's line meets. A crate behind a wall, or behind the closed door of the shed it stands in,
    /// is not opened from outside: the bot goes in (or round to a gap it is seen through).
    /// </summary>
    public partial class ClaudeBotSystem
    {
        class UseSpot
        {
            public BlockPos Cell;
            public Vec3d Feet;
            public double Score;
        }

        /// <summary>Points of a block a player aims at: the middle, the top, the middle of each side, by its selection boxes.</summary>
        List<Vec3d> AimPointsOf(BlockPos pos)
        {
            var pts = new List<Vec3d>();
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Cuboidf[] boxes = ba.GetBlock(pos).GetSelectionBoxes(ba, pos);
            if (boxes == null || boxes.Length == 0) boxes = new[] { new Cuboidf(0, 0, 0, 1, 1, 1) };
            foreach (Cuboidf b in boxes)
            {
                if (b == null) continue;
                double mx = pos.X + (b.X1 + b.X2) / 2, my = pos.Y + (b.Y1 + b.Y2) / 2, mz = pos.Z + (b.Z1 + b.Z2) / 2;
                double ex = Math.Max(0, (b.X2 - b.X1) / 2 - 0.05), ey = Math.Max(0, (b.Y2 - b.Y1) / 2 - 0.05), ez = Math.Max(0, (b.Z2 - b.Z1) / 2 - 0.05);
                pts.Add(new Vec3d(mx, my, mz));
                pts.Add(new Vec3d(mx, my + ey, mz));
                pts.Add(new Vec3d(mx - ex, my, mz));
                pts.Add(new Vec3d(mx + ex, my, mz));
                pts.Add(new Vec3d(mx, my, mz - ez));
                pts.Add(new Vec3d(mx, my, mz + ez));
                for (int i = -1; i <= 1; i += 2)
                {
                    for (int j = -1; j <= 1; j += 2) pts.Add(new Vec3d(mx + i * ex * 0.8, my + ey, mz + j * ez * 0.8));
                }
            }
            return pts;
        }

        /// <summary>What the line from the eye meets first (blocks one bumps into, and the target itself); null: nothing.</summary>
        BlockSelection LineMeets(Vec3d eye, Vec3d to, BlockPos target)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            BlockFilter solid = (p, block) =>
            {
                if (p.Equals(target)) return true;
                Cuboidf[] boxes = block.GetCollisionBoxes(ba, p);
                return boxes != null && boxes.Length > 0;
            };
            EntityFilter none = e => false;
            BlockSelection bs = null;
            EntitySelection es = null;
            sapi.World.RayTraceForSelection(eye, to, ref bs, ref es, solid, none);
            return bs;
        }

        /// <summary>
        /// The point of the block at pos that the eye at `eye` aims at: within reach, and the first thing the line meets
        /// by the selection boxes the game aims with (a carved block with a hole, a fence, a closed door, a wall).
        /// Plants and what one walks through are looked past. Null: from there the block cannot be used.
        /// </summary>
        Vec3d SeenPoint(Vec3d eye, BlockPos pos, List<Vec3d> aims)
        {
            Vec3d best = null;
            double bestD = double.MaxValue;
            foreach (Vec3d a in aims)
            {
                double d = eye.DistanceTo(a);
                if (d > Reach - 0.3 || d >= bestD) continue;
                double len = d;
                if (len < 0.01) continue;
                var to = new Vec3d(a.X + (a.X - eye.X) / len * 0.2, a.Y + (a.Y - eye.Y) / len * 0.2, a.Z + (a.Z - eye.Z) / len * 0.2);
                BlockSelection bs = LineMeets(eye, to, pos);
                if (bs == null || !bs.Position.Equals(pos)) continue;
                best = a;
                bestD = d;
            }
            return best;
        }

        /// <summary>What stands between the eye and the block's middle (for the report when the bot cannot see it).</summary>
        string WhatHides(Vec3d eye, BlockPos pos)
        {
            BlockSelection bs = LineMeets(eye, MidOf(pos), pos);
            if (bs == null || bs.Position.Equals(pos)) return eye.DistanceTo(MidOf(pos)) > Reach ? "it is too far" : "nothing";
            return sapi.World.BlockAccessor.GetBlock(bs.Position).Code.ToShortString() + " at " + P(bs.Position);
        }

        /// <summary>Cells near the block from which the bot, standing in their middle, sees it within reach; best first.</summary>
        List<UseSpot> UseSpots(BlockPos pos, List<Vec3d> aims)
        {
            var spots = new List<UseSpot>();
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Vec3d me = bot.ServerPos.XYZ;
            for (int x = pos.X - 4; x <= pos.X + 4; x++)
            {
                for (int z = pos.Z - 4; z <= pos.Z + 4; z++)
                {
                    for (int y = pos.Y - 3; y <= pos.Y + 2; y++)
                    {
                        if (x == pos.X && z == pos.Z) continue;                 // not up on the block itself
                        var c = new BlockPos(x, y, z, 0);
                        double feet;
                        if (!StandIn(c, out feet) || !Free(c.UpCopy())) continue;
                        if (ba.GetBlock(c, BlockLayersAccess.Fluid).Id != 0) continue;
                        if (ba.GetBlockEntity(c.DownCopy()) is BlockEntityContainer) continue;     // nor on a chest or a crate
                        var at = new Vec3d(x + 0.5, feet, z + 0.5);
                        if (SeenPoint(EyeAt(at), pos, aims) == null) continue;
                        // Close to the block and level with it first; the bot's straight line there may cross a wall, so it counts little.
                        double near = Math.Sqrt(Sq(x + 0.5 - (pos.X + 0.5)) + Sq(z + 0.5 - (pos.Z + 0.5)));
                        spots.Add(new UseSpot { Cell = c, Feet = at, Score = near + Math.Abs(feet - pos.Y) * 2 + me.DistanceTo(at) * 0.3 });
                    }
                }
            }
            spots.Sort((a, b) => a.Score.CompareTo(b.Score));
            return spots;
        }

        /// <summary>
        /// Gets to where a player would use the block at pos from: within reach and in sight (SeenPoint). Already so:
        /// nothing to do. Otherwise to the nearest place that sees it, through doors if it stands inside; the next place
        /// if the way there fails. Fails with what hides the block, rather than reaching through a wall.
        /// </summary>
        IEnumerable<object> ReachToUse(BlockPos pos)
        {
            List<Vec3d> aims = AimPointsOf(pos);
            if (SeenPoint(EyeAt(bot.ServerPos.XYZ), pos, aims) != null) yield break;
            string what = sapi.World.BlockAccessor.GetBlock(pos).Code.ToShortString();
            List<UseSpot> spots = UseSpots(pos, aims);
            if (spots.Count == 0)
            {
                throw new TaskFail("no place to stand where I see the " + what + " at " + P(pos) + " within reach (from here: "
                    + WhatHides(EyeAt(bot.ServerPos.XYZ), pos) + ")");
            }
            // Those reached without a way round first (a few are enough), then the rest in order.
            Vec3d me = bot.ServerPos.XYZ;
            var direct = new List<UseSpot>();
            var rest = new List<UseSpot>();
            for (int i = 0; i < spots.Count; i++)
            {
                if (i < 12 && direct.Count < 3 && (me.DistanceTo(spots[i].Feet) < 1.6 || PathExists(me, spots[i].Feet, 0))) direct.Add(spots[i]);
                else rest.Add(spots[i]);
            }
            direct.AddRange(rest);
            string why = null;
            int tries = 0;
            foreach (UseSpot s in direct)
            {
                if (++tries > 4) break;
                IEnumerator<object> walk = WalkTo(s.Feet, 0.45).GetEnumerator();
                bool walked = true;
                while (true)
                {
                    try
                    {
                        if (!walk.MoveNext()) break;
                    }
                    catch (TaskFail f)
                    {
                        why = f.Message;
                        walked = false;
                        break;
                    }
                    yield return walk.Current;
                }
                if (!walked) continue;
                var ok = new bool[1];
                foreach (object st in StepTo(s.Feet, 0.12, 3, ok)) yield return st;
                if (SeenPoint(EyeAt(bot.ServerPos.XYZ), pos, aims) != null) yield break;
                why = "from " + P(bot.ServerPos.XYZ) + " my eye's line meets " + WhatHides(EyeAt(bot.ServerPos.XYZ), pos);
            }
            // No walk to a place by it a few blocks off: it stands behind a wall, and the way in goes round — to the door
            // on the far side of the building, as a player walks (25.10 e486 Горазд outside the storehouse's north wall, the
            // rack 2 m off inside, its doors 25 blocks round; the walk looks round only for a target past 24 m). The way over
            // the land passes doors and gates.
            if (routeDepth == 0 && why != null && (why.Contains("no path") || why.Contains("no way")))
            {
                UseSpot best = spots[0];
                var walked = new bool[1];
                string roundFail = null;
                IEnumerator<object> round = WalkLandRoute(best.Feet, 0.45, 0, walked).GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!round.MoveNext()) break;
                    }
                    catch (TaskFail f)
                    {
                        if (f is WalkTimedOut) throw;
                        roundFail = f.Message;
                        break;
                    }
                    yield return round.Current;
                }
                if (walked[0])
                {
                    var ok = new bool[1];
                    foreach (object st in StepTo(best.Feet, 0.12, 3, ok)) yield return st;
                    if (SeenPoint(EyeAt(bot.ServerPos.XYZ), pos, aims) != null) yield break;
                    why = "from " + P(bot.ServerPos.XYZ) + " my eye's line meets " + WhatHides(EyeAt(bot.ServerPos.XYZ), pos);
                }
                else if (roundFail != null) why = roundFail;
            }
            // Not got to it is no «none there» (25.10 e486 Горазд: a take at the rack behind the storehouse's wall failed so,
            // and he told the smith «на складах базы нет» — a new shovel was forged for the one on the rack).
            throw new TaskFail("could not get to see the " + what + " at " + P(pos) + (why != null ? " (" + why + ")" : "")
                + " — not reached, so not looked into: what it holds is still there for all I know");
        }
    }
}
