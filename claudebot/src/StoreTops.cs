using System;
using System.Collections.Generic;
using Vintagestory.API.Common;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// Store tops and the real height of a step (16.11 «Проба», Зарево). Путята stood on a reed basket by the stores and
    /// walked into a soil block. The baskets (stationarybasket: a box 0.5 high) stand tight by the store yard, beside soil
    /// blocks two high that a player set (top 113 over ground at 111).
    ///  - The game's A* keeps a node by cells: on a block lower than a whole one (a basket, a slab) it stands in that cell,
    ///    but come down onto it from above it stands in the cell over it — a level up, while the feet are half a block
    ///    lower. From there a step onto the soil two high is one level to it (its test: the body fits 1.1 over the cell),
    ///    1.5 for the body, which climbs 1.35: it walks into the block. So is a start in the air (a body caught on an
    ///    edge). A way's steps are judged here by the real tops of the boxes under the feet (FloorAt), and in the search of
    ///    our own (Linger.cs LingerSearch) such a step is no way.
    ///  - A store's cell with a low box counts as floor (Doors.cs Standable), so a goto to a basket went for its top, and
    ///    the way to it went over the other baskets. A player walks round stores and stands beside one to open it: a store
    ///    is never the place to stand by it (StandNear), and a step onto one costs StoreTopCost more (a way round that
    ///    much longer is taken; none round — over them, as a player would climb when he must: never a wall).
    /// </summary>
    public partial class ClaudeBotSystem
    {
        const double StoreTopCost = 6;
        // The body steps up 1.35 (Paths.cs WalkStepHeight; a snowy bank from bare ground is 1.25), the search keeps 1.1.
        const double RealStepMax = 1.3;

        /// <summary>
        /// A store in the cell: any container's block — a basket, a vessel, a chest, a crate, a barrel, and also a firepit and
        /// a quern (BlockEntityFirepit, BlockEntityQuern are containers too). Meant so: one stands beside these, not on them,
        /// and a step over one costs StoreTopCost. Work at a fire is not hurt: Items.cs ReachFor walks to the fire's cell
        /// itself with near 2 (the way's end has no cost), and a goto to it stands beside it (StandNear). Not a pile on the
        /// ground (ground storage, a pit kiln: those the walker has its own words for).
        /// </summary>
        bool StoreAt(BlockPos p)
        {
            BlockEntity be = sapi.World.BlockAccessor.GetBlockEntity(p);
            return be is BlockEntityContainer && !(be is BlockEntityGroundStorage);
        }

        /// <summary>A body standing in cell p stands on a store: a low one in the cell itself, or the cell empty over one.</summary>
        bool StoreUnder(BlockPos p)
        {
            if (StoreAt(p)) return true;
            return Free(p) && StoreAt(p.DownCopy());
        }

        /// <summary>The body stands on a store: one under its box (0.6 across, any corner) whose top is at its feet.</summary>
        bool BodyOnStore()
        {
            if (bot == null) return false;
            Vec3d at = bot.ServerPos.XYZ;
            int y = (int)Math.Floor(at.Y - 0.05);
            foreach (double ox in new[] { -0.29, 0.29 })
                foreach (double oz in new[] { -0.29, 0.29 })
                {
                    var c = new BlockPos((int)Math.Floor(at.X + ox), y, (int)Math.Floor(at.Z + oz), 0);
                    if (!StoreAt(c)) continue;
                    double top = FloorAt(c);
                    if (!double.IsNaN(top) && Math.Abs(top - at.Y) < 0.1) return true;
                }
            return false;
        }

        /// <summary>
        /// The height the feet are at, standing in cell p as the search keeps a node: the top of the boxes in the cell (a
        /// low one), else of the first thing under it, three cells down at most (a start in the air); NaN on water (a
        /// swimmer's step is not a step) or nothing found.
        /// </summary>
        double FloorAt(BlockPos p) => FloorAt(p, null);

        /// <summary>
        /// The same at the side of the cell towards `side` (a cell beside it): the top of the boxes within `reach` of that
        /// side. Stepping on from there the body's leading edge meets what lies within FaceReach (half the body); stepping off
        /// towards there it still stands on all within BodyReach of that side (the whole body, its trailing edge). A stair is
        /// two boxes, its step (0.5, the whole cell) and its back (to 1.0, half the cell): from the front the body steps onto
        /// 0.5, from the back onto 1.0, and leaves it by the back side at 1.0 — the top of all of it read a slab → stair a
        /// level up as a rise of 1.5 (1.0 to its step); a lane of stairs set back to front, «off the stair at 0.5, onto the
        /// next at 1.0», as 1.5 where the body walked up 1.0 (sandbox stairs.py). No box near that side (a thing in the
        /// middle of its cell): the top of all. side null: the top of all.
        /// </summary>
        double FloorAt(BlockPos p, BlockPos side, double reach = FaceReach)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            for (int k = 0; k <= 3; k++)
            {
                var c = new BlockPos(p.X, p.Y - k, p.Z, p.dimension);
                if (ba.GetBlock(c, BlockLayersAccess.Fluid).IsLiquid()) return double.NaN;
                Cuboidf[] boxes = ba.GetBlock(c).GetCollisionBoxes(ba, c);
                if (boxes == null || boxes.Length == 0) continue;
                double top = 0, near = -1;
                int dx = side == null ? 0 : Math.Sign(side.X - p.X), dz = side == null ? 0 : Math.Sign(side.Z - p.Z);
                foreach (Cuboidf b in boxes)
                {
                    if (b == null) continue;
                    top = Math.Max(top, b.Y2);
                    if (dx == 0 && dz == 0) continue;
                    bool byX = dx == 0 || (dx < 0 ? b.X1 <= reach : b.X2 >= 1 - reach);
                    bool byZ = dz == 0 || (dz < 0 ? b.Z1 <= reach : b.Z2 >= 1 - reach);
                    if (byX && byZ) near = Math.Max(near, b.Y2);
                }
                return c.Y + (near >= 0 ? near : top);
            }
            return double.NaN;
        }

        const double FaceReach = 0.3;           // half the body: what lies this near a side is under its leading edge
        const double BodyReach = 0.6;           // the whole body: what it still stands on as its leading edge leaves

        static BlockPos CellAt(Vec3d w) => new BlockPos((int)Math.Floor(w.X), (int)Math.Floor(w.Y + 0.01), (int)Math.Floor(w.Z), 0);

        /// <summary>Where the body starts a search from: the floor under its feet' cell, or its own height when lower (it
        /// hangs on an edge or presses into a wall: what it stands on is lower than it is).</summary>
        double StartFloor(Vec3d from)
        {
            double f = FloorAt(FeetCell(from));
            return double.IsNaN(f) ? from.Y : Math.Min(f, from.Y);
        }

        /// <summary>The first step up a way that rises more than the body climbs by the real tops under the feet, with how
        /// much (null: none). way[0] is taken for the body's own place when it is `from`. The last point is the goal itself,
        /// added after the search's nodes (by the traverser, by WayWith): not a step the search judged, left out — a goal
        /// ended short of within the tolerance stays as it was.</summary>
        BlockPos RiseTooHigh(System.Collections.IList way, Vec3d from, out double rise)
        {
            rise = 0;
            if (way == null) return null;
            double prev = from != null ? StartFloor(from) : double.NaN;
            BlockPos prevCell = from != null ? FeetCell(from) : null;
            bool atStart = true;
            for (int i = 0; i < way.Count - 1; i++)
            {
                var w = way[i] as Vec3d;
                if (w == null) continue;
                BlockPos c = CellAt(w);
                if (prevCell != null && c.Equals(prevCell)) continue;
                // Off the last cell by its side towards this one (not for the start: the body is where it is), onto this one
                // by its side towards the last.
                if (prevCell != null && !atStart) prev = FloorAt(prevCell, c, BodyReach);
                atStart = false;
                double f = FloorAt(c, prevCell);
                if (!double.IsNaN(prev) && !double.IsNaN(f) && f - prev > RealStepMax)
                {
                    rise = f - prev;
                    return c;
                }
                prev = f;
                prevCell = c;
            }
            return null;
        }

        /// <summary>
        /// A diagonal step from a to b (cells beside each other corner to corner) the body cannot make through the corner, by
        /// the middle of the cells. The game's search tests a diagonal at a random spot of the cell (0.3–0.7 across, a new one
        /// each search), so a corner the body does not get past can pass it by chance: the after-run here, Путята on the basket
        /// 47828 61007 between a vessel (its box to 0.875 of its cell) and the lit firepit, «not 0.25 m on» six times.
        /// </summary>
        bool CornerSqueeze(BlockPos a, double aFloor, BlockPos b)
        {
            if (Math.Abs(a.X - b.X) != 1 || Math.Abs(a.Z - b.Z) != 1) return false;
            double y = double.IsNaN(aFloor) ? a.Y : aFloor;
            // Nothing in the two corner cells at the body's height: open ground, no sweep (the search asks this of every
            // diagonal; the sweep reads some 120 blocks).
            int fy = (int)Math.Floor(y + 0.01);
            bool any = false;
            for (int dy = 0; dy <= 1 && !any; dy++)
                any = !Free(new BlockPos(a.X, fy + dy, b.Z, 0)) || !Free(new BlockPos(b.X, fy + dy, a.Z, 0));
            if (!any) return false;
            return !BodyPassesStraight(new Vec3d(a.X + 0.5, y, a.Z + 0.5), new Vec3d(b.X + 0.5, y, b.Z + 0.5));
        }

        /// <summary>The first diagonal step of a way the body cannot make through its corner (null: none); the goal point
        /// after the nodes left out, as in RiseTooHigh.</summary>
        BlockPos SqueezeOn(System.Collections.IList way, Vec3d from)
        {
            if (way == null) return null;
            BlockPos prev = from != null ? FeetCell(from) : null;
            double prevFloor = from != null ? StartFloor(from) : double.NaN;
            for (int i = 0; i < way.Count - 1; i++)
            {
                var w = way[i] as Vec3d;
                if (w == null) continue;
                BlockPos c = CellAt(w);
                if (prev != null && c.Equals(prev)) continue;
                if (prev != null && CornerSqueeze(prev, prevFloor, c)) return c;
                prev = c;
                prevFloor = FloorAt(c);
            }
            return null;
        }

        /// <summary>How many store tops a way steps onto (its start and its end left out: no way avoids those).</summary>
        int StoreTopsOn(System.Collections.IList way)
        {
            if (way == null || way.Count < 3) return 0;
            BlockPos first = (way[0] as Vec3d) != null ? CellAt((Vec3d)way[0]) : null;
            BlockPos last = (way[way.Count - 1] as Vec3d) != null ? CellAt((Vec3d)way[way.Count - 1]) : null;
            var tops = new HashSet<BlockPos>();
            for (int i = 1; i < way.Count - 1; i++)
            {
                var w = way[i] as Vec3d;
                if (w == null) continue;
                BlockPos c = CellAt(w);
                if (!c.Equals(first) && !c.Equals(last) && StoreUnder(c)) tops.Add(c);
            }
            return tops.Count;
        }

        /// <summary>Why a way is worth looking round, in words for the log; empty when it is not.</summary>
        string StoreTopsWords(int tops, BlockPos high, double rise, BlockPos squeeze = null)
        {
            string s = "";
            if (high != null) s += "a step up " + N(rise) + " at " + P(high) + " (the body climbs " + N(RealStepMax) + ")";
            if (squeeze != null) s += (s.Length > 0 ? ", " : "") + "through a corner the body does not get past to " + P(squeeze);
            if (tops > 0) s += (s.Length > 0 ? ", " : "") + "over the tops of " + tops + " store" + (tops > 1 ? "s" : "");
            return s;
        }
    }
}
