using System;
using System.Collections.Generic;
using System.Reflection;
using Vintagestory.API.Common;
using Vintagestory.API.Config;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// Walking with room to spare. The game's pathfinder finds the shortest way, hugging walls, and its traverser turns
    /// for the next waypoint as soon as it is within the final distance of the current one (a metre or two), so a bot
    /// cut corners and caught its body on wall edges, door jambs and carved blocks. Here the search is made with the body
    /// taken wider (a way a block clear of walls where there is one), then a little wider than it is (past the bits of
    /// carved blocks), and such a way is taken when it is about as short as the ordinary one and crosses no shut door;
    /// waypoints count as reached only close up; and a bot that stops moving takes a step back and looks for a way again
    /// from there before it gives up.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        // Extra room each side of the body (0.6 wide) for the search, widest first; with the search depth each gets.
        static readonly float[] RoomMargins = { 0.3f, 0.12f, 0f };
        static readonly int[] RoomDepths = { 3000, 4000, PathDepth };

        // How close a waypoint has to be to count as reached (the game uses the final distance for every one).
        const float WaypointReach = 0.4f;

        /// <summary>
        /// Starts walking a path to the target, with as much room as the place allows. tolerance: how many blocks off
        /// the target the search may end (the caller checks how close the walk got). A roomy way is taken only when it is
        /// not much longer than the way the body as it is would take (a narrow corridor is better than a long way round
        /// for room) and goes through no shut door (the pathfinder takes thin doors for open; this walk opens none).
        /// False when no path is found at all (the traverser is stopped then).
        /// </summary>
        bool NavigateRoomy(Vec3d target, float speed, Action done, Action stuck, int tolerance)
        {
            Cuboidf body = bot.CollisionBox;
            Vec3d from = bot.ServerPos.XYZ;
            List<Vec3d> plain = WayWith(from, target, body, PathDepth, tolerance);
            if (plain != null && StepUnderCeiling(plain, from)) plain = null;
            double plainLen = plain == null ? double.MaxValue : LengthOf(plain);
            int pick = RoomMargins.Length - 1;              // the body as it is, unless a roomy way does
            List<Vec3d> roomy = null;
            int walledPick = -1;
            for (int i = 0; i < RoomMargins.Length - 1 && SearchBudgetLeft; i++)
            {
                List<Vec3d> w = WayWith(from, target, Roomier(body, RoomMargins[i]), RoomDepths[i], (tolerance == 0 ? 0 : Math.Max(tolerance, 2)));
                if (w == null || ShutDoorOn(w) || StepUnderCeiling(w, from)) continue;
                if (plain != null && LengthOf(w) > plainLen * 1.25 + 3) continue;
                // Its 2 blocks of tolerance ended the search on the roof over the goal (or the land over a cellar): the body as
                // it is first, with the caller's own tolerance; this way only when there is no other (GoalUnderWayEnd).
                if (GoalUnderWayEnd(w))
                {
                    if (walledPick < 0) walledPick = i;
                    continue;
                }
                pick = i;
                roomy = w;
                break;
            }
            if (pick == RoomMargins.Length - 1 && plain == null)
            {
                if (walledPick < 0)
                {
                    bot.wppathTraverser.Stop();
                    return false;
                }
                pick = walledPick;
            }
            // Through where the body lately got caught or trod on the spot: round it, when there is a way round (Linger.cs).
            if (LingerWalk(roomy ?? plain, from, target, body, tolerance, speed, done, stuck)) return true;
            double keepY = bot.Pos.Y;
            BlockPos feet = bot.Pos.AsBlockPos;
            // As the search found its way: across water as a sea creature (Swim.cs KindFor).
            EnumAICreatureType kind = KindFor(new BlockPos((int)Math.Floor(target.X), (int)Math.Floor(target.Y + 0.01), (int)Math.Floor(target.Z), 0));
            List<BEBehaviorDoor> shut = DoorsForSearch(from, target);
            // The game starts its search at the feet's cell: on a slab or carved floor that cell is solid and it finds
            // nothing. For the search only, the feet are taken to the cell above, as FeetCell does (with the doors as the
            // search sees them: a leaf in the doorway does not lift them).
            bool lift = !Free(feet) && Free(feet.UpCopy()) && LowFloorTop(feet) < 0;     // as FeetCell: not off a low floor
            try
            {
                if (lift) bot.Pos.Y = feet.Y + 1.0;
                // The traverser searches again with the chosen body: the same way (with the body as it is, if that fails).
                int last = RoomMargins.Length - 1;
                bool walledSkipped = false;
                int[] order = pick < last ? new[] { pick, last, pick } : new[] { last };
                for (int k = 0; k < order.Length; k++)
                {
                    int i = order[k];
                    if (k == 2 && !walledSkipped) break;        // the roomy way again only if it was put off for ending over the goal
                    float m = RoomMargins[i];
                    bool noPath = false;
                    bot.CollisionBox = m > 0 ? Roomier(body, m) : body;
                    int tol = m > 0 ? (tolerance == 0 ? 0 : Math.Max(tolerance, 2)) : tolerance;
                    bool hot = HotForSearch(new BlockPos((int)Math.Floor(from.X), (int)Math.Floor(from.Y), (int)Math.Floor(from.Z), 0),
                        new BlockPos((int)Math.Floor(target.X), (int)Math.Floor(target.Y), (int)Math.Floor(target.Z), 0));
                    try
                    {
                        bot.wppathTraverser.NavigateTo(target, speed, tolerance == 0 ? 0.12f : WaypointReach, done, stuck, () => noPath = true, false, RoomDepths[i], tol,
                            kind);   // steps cost by walking speed, fires are walls: round them (Costs.cs); water free when swum (Swim.cs)
                        // Its way through a pen's shut gate (that kind of gate made empty for the others of it, GatesForSearch):
                        // again with those kinds as walls (13.10 the sandbox bot walked the reversed way to the sheep pen's gate).
                        if (!noPath && WayThroughShutGate(TraverserWay(), from) && WallMixedGates())
                        {
                            bot.wppathTraverser.NavigateTo(target, speed, tolerance == 0 ? 0.12f : WaypointReach, done, stuck, () => noPath = true, false, RoomDepths[i], tol,
                                kind);
                        }
                        if (!noPath && StepUnderCeiling(TraverserWay(), from)) noPath = true;      // its own search, the same flaw
                        double rise;
                        if (!noPath && RiseTooHigh(TraverserWay(), from, out rise) != null) noPath = true;   // a step too high (StoreTops.cs)
                        // Its own search (another spot in each cell) ended over the goal under a roof where the first did not: the
                        // body as it is, with the caller's tolerance, first; none — this way after all, walked to its end
                        // (GoalPastWayEnd), as a goal one cannot get to is walked up to.
                        if (!noPath && m > 0 && k == 0 && i != walledPick && GoalUnderWayEnd(TraverserWay()))
                        {
                            noPath = true;
                            walledSkipped = true;
                        }
                    }
                    finally
                    {
                        if (hot) HotPutBack();
                    }
                    if (!noPath)
                    {
                        CenterThroughDoors();
                        KeepOffFires();             // Costs.cs
                        WaterWaypoints();           // Swim.cs
                        return true;
                    }
                }
                // The traverser's own search found none where the one here did (from the far end, Doors.cs SearchBack —
                // 13.10 Аве from the meadow into her yard; or by the chance of where in a cell it tries the body): that way.
                bot.CollisionBox = body;
                if (plain != null && FollowWay(plain, target, speed, tolerance == 0 ? 0.12f : WaypointReach, done, stuck))
                {
                    CenterThroughDoors();
                    KeepOffFires();
                    WaterWaypoints();
                    return true;
                }
                bot.wppathTraverser.Stop();
                return false;
            }
            finally
            {
                bot.CollisionBox = body;
                if (lift) bot.Pos.Y = keepY;
                PutBackDoors(shut);
            }
        }

        /// <summary>
        /// The traverser's way through a doorway or gate goes through its middle: the game puts every waypoint at the same
        /// random spot of its cell (0.3 to 0.7 of it), and off the middle the body caught on the door frame or the open
        /// leaf. The waypoint in the doorway and the ones right before and after it are moved to the middle of their cells.
        /// So are the ones in tight places, a wall beside them at the feet or the head (a shaft's steps, a gallery): there
        /// the body caught on the walls just the same.
        /// </summary>
        void CenterThroughDoors()
        {
            NextWaypoint();                 // sets up the traverser's fields (reflection)
            var list = traverserWaypoints == null ? null : traverserWaypoints.GetValue(bot.wppathTraverser) as System.Collections.IList;
            if (list == null) return;
            GoalPastWayEnd(list);
            FirstStepBack(list);
            for (int i = 0; i < list.Count; i++)
            {
                var w = list[i] as Vec3d;
                if (w == null) continue;
                var c = new BlockPos((int)Math.Floor(w.X), (int)Math.Floor(w.Y + 0.01), (int)Math.Floor(w.Z), 0);
                // Anything the body runs into, all round (a corner across too), at the feet or the head: not only a full
                // block — a wattle fence, a post, a log wall's corner, a chest. 15.10: Тихон along his yard's wattle fence to
                // the gate (56 catches in 6 h) and round the corner log of Жданa's hut (6 in a minute) — the game puts every
                // waypoint at one random spot of its cell, and the traverser takes 2 s of rubbing a wall for stuck.
                bool tight = false;
                for (int dx = -1; dx <= 1 && !tight; dx++)
                    for (int dz = -1; dz <= 1 && !tight; dz++)
                    {
                        if (dx == 0 && dz == 0) continue;
                        var n = new BlockPos(c.X + dx, c.Y, c.Z + dz, 0);
                        if (BodyWall(n, false) || BodyWall(n.UpCopy(), true)) tight = true;
                    }
                if (tight)
                {
                    w.X = Math.Floor(w.X) + 0.5;
                    w.Z = Math.Floor(w.Z) + 0.5;
                }
                bool opened;
                if (!IsDoor(c, out opened)) continue;
                for (int j = Math.Max(0, i - 1); j <= Math.Min(list.Count - 1, i + 1); j++)
                {
                    var v = list[j] as Vec3d;
                    if (v == null || HorizDist(v, new Vec3d(c.X + 0.5, v.Y, c.Z + 0.5)) > 1.6) continue;
                    v.X = Math.Floor(v.X) + 0.5;
                    v.Z = Math.Floor(v.Z) + 0.5;
                }
            }
            RoundCorners(list);
        }

        /// <summary>
        /// Round a corner, not across it: where the way goes diagonally from one cell to the next and one of the two cells
        /// beside that step is taken (a hut's corner log, a fence post), a waypoint in the middle of the free one between —
        /// the body (0.6 wide) cut across the corner and stuck on it. Both taken: as it is (the search's own squeeze).
        /// </summary>
        void RoundCorners(System.Collections.IList list)
        {
            if (list == null) return;
            Vec3d prev = bot.ServerPos.XYZ;
            for (int i = 0; i < list.Count; i++)
            {
                var w = list[i] as Vec3d;
                if (w == null) continue;
                int ax = (int)Math.Floor(prev.X), az = (int)Math.Floor(prev.Z), ay = (int)Math.Floor(prev.Y + 0.01);
                int bx = (int)Math.Floor(w.X), bz = (int)Math.Floor(w.Z), by = (int)Math.Floor(w.Y + 0.01);
                Vec3d was = prev;
                prev = w;
                if (Math.Abs(bx - ax) != 1 || Math.Abs(bz - az) != 1 || ay != by) continue;
                var o1 = new BlockPos(bx, ay, az, 0);           // along x first
                var o2 = new BlockPos(ax, ay, bz, 0);           // along z first
                bool t1 = BodyWall(o1, false) || BodyWall(o1.UpCopy(), true), t2 = BodyWall(o2, false) || BodyWall(o2.UpCopy(), true);
                if (t1 == t2) continue;
                BlockPos via = t1 ? o2 : o1;
                if (!Standable(via)) continue;
                list.Insert(i, new Vec3d(via.X + 0.5, was.Y, via.Z + 0.5));
                i++;
            }
        }

        /// <summary>
        /// The step the game's way leaves out: its search's start node has a path length of 0, so retracePath's list begins
        /// with the first step, and ToWaypoints skips that list's first entry as if it were the start (AStar 1.22). The body
        /// heads from where it stands straight for the second cell. Mostly a corner cut by a cell; tight, a corner it cannot
        /// cut: 15.11 «Проба» валундрагм, Василиса, Ярополк, Марфа at 48755.7 112 60717.24 — the way east, a step up onto the
        /// cellar's roof (756,113,717), then north-east along it (757,113,716). Headed straight for the second, the body
        /// pressed north-east into the corner of a tool mould's edge (755,112,716) and the step, where a soil overhang over
        /// the moulds (755,114,716) took the head room of the step up: «caught on the way» 4–7 times running, a step back and
        /// into the same corner. The cell between, where the body can stand, nearest it, put back as the first waypoint.
        /// </summary>
        void FirstStepBack(System.Collections.IList list)
        {
            if (list.Count == 0 || bot == null) return;
            var w = list[0] as Vec3d;
            if (w == null) return;
            BlockPos s = FeetCell(bot.ServerPos.XYZ);
            var c = new BlockPos((int)Math.Floor(w.X), (int)Math.Floor(w.Y + 0.01), (int)Math.Floor(w.Z), 0);
            if (Math.Max(Math.Abs(c.X - s.X), Math.Abs(c.Z - s.Z)) != 2) return;
            BlockPos best = null;
            double bestD = double.MaxValue;
            for (int mx = s.X - 1; mx <= s.X + 1; mx++)
                for (int mz = s.Z - 1; mz <= s.Z + 1; mz++)
                {
                    if (mx == s.X && mz == s.Z || Math.Abs(mx - c.X) > 1 || Math.Abs(mz - c.Z) > 1) continue;
                    for (int my = Math.Min(s.Y, c.Y); my <= Math.Max(s.Y, c.Y); my++)
                    {
                        if (my - s.Y > 1 || c.Y - my > 1) continue;            // a step up is a block at most
                        var m = new BlockPos(mx, my, mz, 0);
                        if (!Standable(m)) continue;
                        if (my > s.Y && !Free(s.UpCopy(2))) continue;         // up from under a ceiling (StepUnderCeiling)
                        double d = HorizDist(bot.ServerPos.XYZ, new Vec3d(mx + 0.5, my, mz + 0.5)) + 0.1 * Math.Abs(my - s.Y);
                        if (d >= bestD) continue;
                        best = m;
                        bestD = d;
                    }
                }
            if (best != null) list.Insert(0, new Vec3d(best.X + 0.5, best.Y, best.Z + 0.5));
        }

        /// <summary>
        /// The goal the traverser walks on to after its way (AfterFoundPath adds it last) lying 2 or more under the way's end
        /// with a block between in its column: the search, allowed 2 blocks off the goal every way (AStar's tolerance counts
        /// the height too), stopped on the roof over a cellar or the land beside it, and the body walked on into the ground
        /// towards the goal — «not 0.25 m on in 1.5 s», a step back, the same (15.11 «Проба», the vessels of валундрагм's
        /// cellar). The walk ends at the way's end; the one who walked sees from there how far the goal is (GotoSkill: «in the
        /// ground 2 below me»).
        /// </summary>
        void GoalPastWayEnd(System.Collections.IList list)
        {
            // (a way of the goal alone: the search ended where the body stands, the walk is over at once)
            if (list.Count < 1 || !GoalUnderWayEnd(list)) return;
            Log("the way ends at " + P(list.Count >= 2 ? list[list.Count - 2] as Vec3d : bot.ServerPos.XYZ) + " over the goal " + P(list[list.Count - 1] as Vec3d)
                + " (a roof or a floor between): to the end of the way, not on into the ground");
            // Never an empty list: the traverser takes waypoints[Count - 1] before it looks whether any are left.
            if (list.Count >= 2) list.RemoveAt(list.Count - 1);
            else list[0] = bot.ServerPos.XYZ.Clone();
        }

        /// <summary>Whether the way's last point (the goal, as WayWith and the traverser put it) lies 2 or more under the point
        /// before it (or the body, for a way of the goal alone), with a block over it in its column up to that point's
        /// height: under a roof or a floor, not at the foot of an open drop.</summary>
        bool GoalUnderWayEnd(System.Collections.IList way)
        {
            if (way == null || way.Count == 0 || bot == null) return false;
            var goal = way[way.Count - 1] as Vec3d;
            Vec3d end = way.Count >= 2 ? way[way.Count - 2] as Vec3d : bot.ServerPos.XYZ;
            if (goal == null || end == null) return false;
            int ey = (int)Math.Floor(end.Y + 0.01), gy = (int)Math.Floor(goal.Y + 0.01);
            if (ey - gy < 2) return false;
            int gx = (int)Math.Floor(goal.X), gz = (int)Math.Floor(goal.Z);
            for (int y = gy + 1; y <= ey; y++)
                if (BodyWall(new BlockPos(gx, y, gz, 0), false)) return true;
            return false;
        }

        /// <summary>Whether something in the cell stops the body: at the feet's level a box over half a block high (a wall,
        /// a log, a fence, a chest — not snow, a carpet or a bottom slab), at the head's any box.</summary>
        bool BodyWall(BlockPos p, bool head)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Cuboidf[] boxes = ba.GetBlock(p).GetCollisionBoxes(ba, p);
            if (boxes == null || boxes.Length == 0) return false;
            if (head) return true;
            foreach (Cuboidf b in boxes) if (b != null && b.Y2 > 0.5f) return true;
            return false;
        }

        static Cuboidf Roomier(Cuboidf body, float m) => new Cuboidf(body.X1 - m, body.Y1, body.Z1 - m, body.X2 + m, body.Y2, body.Z2 + m);

        static FieldInfo travNew, travDesired, travSpeed, travDist, travGoal, travStuck, travNoPath;
        static MethodInfo travAfterFound;

        /// <summary>
        /// The traverser walks a way found here (its start and end points left out), set as its own search sets one
        /// (WaypointsTraverser.NavigateTo → AfterFoundPath; the fields are private: reflection). False when that fails.
        /// </summary>
        bool FollowWay(List<Vec3d> way, Vec3d target, float speed, float reach, Action done, Action stuck)
        {
            object t = bot.wppathTraverser;
            Type tt = t.GetType();
            while (tt != null && tt.Name != "WaypointsTraverser") tt = tt.BaseType;
            if (tt == null || way == null || way.Count < 2) return false;
            if (travAfterFound == null)
            {
                BindingFlags f = BindingFlags.NonPublic | BindingFlags.Instance;
                travNew = tt.GetField("newWaypoints", f);
                travDesired = tt.GetField("desiredTarget", f);
                travSpeed = tt.GetField("movingSpeed_New", f);
                travDist = tt.GetField("targetDistance_New", f);
                travGoal = tt.GetField("OnGoalReached_New", f);
                travStuck = tt.GetField("OnStuck_New", f);
                travNoPath = tt.GetField("OnNoPath", f);
                travAfterFound = tt.GetMethod("AfterFoundPath", BindingFlags.Public | BindingFlags.Instance);
            }
            if (travNew == null || travDesired == null || travSpeed == null || travDist == null || travGoal == null || travStuck == null
                || travAfterFound == null) return false;
            var pts = new List<Vec3d>();
            for (int i = 1; i < way.Count - 1; i++) pts.Add(way[i]);
            travNew.SetValue(t, pts);
            travDesired.SetValue(t, target);
            travSpeed.SetValue(t, speed);
            travDist.SetValue(t, reach);
            travGoal.SetValue(t, done);
            travStuck.SetValue(t, stuck);
            if (travNoPath != null) travNoPath.SetValue(t, null);
            object ok = travAfterFound.Invoke(t, null);
            return ok is bool && (bool)ok;
        }

        // ---- doors for the search ----
        // The game's search tries the body at one random spot of each cell (AStar.centerOffsetX/Z, 0.3 to 0.7 of the cell,
        // drawn anew for every search), and the leaf of a thin door (the doors of 1.22), shut or open, lies at an edge of
        // its cell: a doorway was a way or a wall by chance (about one search in three found none, or went round through
        // another door). For a search, every door near the way the bot may use is an empty doorway (it opens shut ones
        // itself on the way, DoorOnPath / ShutDoorAhead) and one it must not use (locked, a pen's) a wall: only the
        // door's box fields change (nothing is sent, played or redrawn), put back right after.

        static FieldInfo doorBoxesClosedField, doorBoxesOpenedField;
        static PropertyInfo chunkEntitiesProp;
        static readonly Cuboidf[] NoDoorBoxes = new Cuboidf[0];
        static readonly Cuboidf[] DoorWallBoxes = { new Cuboidf(0, 0, 0, 1, 1, 1) };
        readonly Dictionary<BEBehaviorDoor, Cuboidf[][]> doorBoxesKept = new Dictionary<BEBehaviorDoor, Cuboidf[][]>();

        List<BEBehaviorDoor> DoorsForSearch(Vec3d a, Vec3d b)
        {
            var shut = new List<BEBehaviorDoor>();
            SnowForSearch(shut);
            if (doorBoxesClosedField == null)
            {
                doorBoxesClosedField = typeof(BEBehaviorDoor).GetField("boxesClosed", BindingFlags.NonPublic | BindingFlags.Instance);
                doorBoxesOpenedField = typeof(BEBehaviorDoor).GetField("boxesOpened", BindingFlags.NonPublic | BindingFlags.Instance);
            }
            if (doorBoxesClosedField == null || doorBoxesOpenedField == null) return shut;
            int x1 = (int)Math.Floor(Math.Min(a.X, b.X)) - 16, x2 = (int)Math.Floor(Math.Max(a.X, b.X)) + 16;
            int z1 = (int)Math.Floor(Math.Min(a.Z, b.Z)) - 16, z2 = (int)Math.Floor(Math.Max(a.Z, b.Z)) + 16;
            int y1 = (int)Math.Floor(Math.Min(a.Y, b.Y)) - 4, y2 = (int)Math.Floor(Math.Max(a.Y, b.Y)) + 4;
            int cs = GlobalConstants.ChunkSize;
            for (int cx = FloorDiv(x1, cs); cx <= FloorDiv(x2, cs); cx++)
            {
                for (int cz = FloorDiv(z1, cs); cz <= FloorDiv(z2, cs); cz++)
                {
                    for (int cy = FloorDiv(y1, cs); cy <= FloorDiv(y2, cs); cy++)
                    {
                        IWorldChunk ch = sapi.World.BlockAccessor.GetChunk(cx, cy, cz);
                        if (ch == null) continue;
                        // The interface's property: the chunk class keeps them in a field and implements the property
                        // explicitly, so the class itself has no "BlockEntities" property (no door was ever found that way).
                        if (chunkEntitiesProp == null) chunkEntitiesProp = typeof(IWorldChunk).GetProperty("BlockEntities");
                        // The mod compiler cannot take the API's Dictionary: read as a plain IDictionary.
                        var all = chunkEntitiesProp == null ? null : chunkEntitiesProp.GetValue(ch) as System.Collections.IDictionary;
                        if (all == null) continue;
                        foreach (object o in all.Values)
                        {
                            var be = o as BlockEntity;
                            if (be == null || be.Pos.X < x1 || be.Pos.X > x2 || be.Pos.Z < z1 || be.Pos.Z > z2 || be.Pos.Y < y1 || be.Pos.Y > y2) continue;
                            BEBehaviorDoor dh = be.GetBehavior<BEBehaviorDoor>();
                            if (dh == null || doorBoxesKept.ContainsKey(dh)) continue;     // already done by a search around this one
                            doorBoxesKept[dh] = new[] { (Cuboidf[])doorBoxesClosedField.GetValue(dh), (Cuboidf[])doorBoxesOpenedField.GetValue(dh) };
                            Cuboidf[] boxes = DoorForbidden(be.Pos, false) ? DoorWallBoxes : NoDoorBoxes;
                            doorBoxesClosedField.SetValue(dh, boxes);
                            doorBoxesOpenedField.SetValue(dh, boxes);
                            shut.Add(dh);
                        }
                    }
                }
            }
            // A way round a farm's fences runs well off the straight line: 13.10 Аве from the meadow (511748 511806) to her
            // yard (511797 511760) — through the gate at 511799 511740, 20 blocks off to the side, past the doors' 16. The
            // gates' box is wider: 24 and half the way's length, up to 48.
            double span = Math.Sqrt((a.X - b.X) * (a.X - b.X) + (a.Z - b.Z) * (a.Z - b.Z));
            int gm = (int)Math.Min(48, 24 + span / 2);
            GatesForSearch(shut, (int)Math.Floor(Math.Min(a.X, b.X)) - gm, (int)Math.Floor(Math.Max(a.X, b.X)) + gm, y1 - 2, y2 + 2,
                (int)Math.Floor(Math.Min(a.Z, b.Z)) - gm, (int)Math.Floor(Math.Max(a.Z, b.Z)) + gm);
            GatesSteppable(shut);
            return shut;
        }

        // ---- a gate in a ford ----
        // The game's search walks water as a floor: over a pond a block deep its node is the cell above the water, and the
        // cell under that node is then the gate standing in the water — canStep:false, so no way ever led through a gate in
        // the shallows, open or shut (13.11 «Проба»: the garden's only gate stands in the pond, water a block deep on both
        // sides; «the game's way failed» to every bed). A player wades in and opens it. For a search every fence gate is
        // canStep (the shut ones are empty already, GatesForSearch; an open one is the floor its leaf stands on); a fence is
        // not, so the fence in the water stays a wall. Put back right after, as the boxes.
        static List<Block> gateStepKinds;
        static int gateStepSearches;
        readonly HashSet<List<BEBehaviorDoor>> gateStepFor = new HashSet<List<BEBehaviorDoor>>();

        void GatesSteppable(List<BEBehaviorDoor> shut)
        {
            if (gateStepKinds == null)
            {
                gateStepKinds = new List<Block>();
                foreach (string kind in GateKinds)
                {
                    Block[] found = sapi.World.SearchBlocks(new AssetLocation(kind));
                    if (found == null) continue;
                    foreach (Block b in found) if (b is BlockBaseDoor && b.EntityClass == null && !b.CanStep) gateStepKinds.Add(b);
                }
            }
            if (!gateStepFor.Add(shut)) return;
            if (gateStepSearches++ == 0) foreach (Block b in gateStepKinds) b.CanStep = true;
        }

        void GatesStepPutBack(List<BEBehaviorDoor> shut)
        {
            if (!gateStepFor.Remove(shut)) return;
            if (--gateStepSearches <= 0)
            {
                gateStepSearches = 0;
                if (gateStepKinds != null) foreach (Block b in gateStepKinds) b.CanStep = false;
            }
        }

        void PutBackDoors(List<BEBehaviorDoor> shut)
        {
            foreach (BEBehaviorDoor dh in shut)
            {
                Cuboidf[][] kept;
                if (!doorBoxesKept.TryGetValue(dh, out kept)) continue;
                doorBoxesClosedField.SetValue(dh, kept[0]);
                doorBoxesOpenedField.SetValue(dh, kept[1]);
                doorBoxesKept.Remove(dh);
            }
            List<Block> gates;
            if (gatesOpenedFor.TryGetValue(shut, out gates))
            {
                foreach (Block b in gates)
                {
                    Cuboidf[] kept;
                    if (!gateBoxesKept.TryGetValue(b, out kept)) continue;
                    b.CollisionBoxes = kept;
                    gateBoxesKept.Remove(b);
                }
                gatesOpenedFor.Remove(shut);
            }
            GatesStepPutBack(shut);
            SnowPutBack(shut);
        }

        // ---- snow for the search ----
        // A layer of snow (snowlayer-2…7: a box 1/8 or 1/4 high) and snow-covered grass lie in the cell over the ground. The
        // game's search stands a walker in that cell when it comes in level, but in the cell above it when it comes down a
        // step (falling, it stops at the first box): a waypoint in the air 0.9 over the snow, never reached (the traverser
        // wants it within 0.4 across and 0.7 up), so the bot stood under it, «caught», a step back and the same again; a
        // target in the snow below such a step had no path at all. 14.10 with the first snow the village bots caught 150–270
        // times an hour (10–60 before). For a search snow has no box, as a player walks through it (the player: «полублок
        // снега … проходимый блок»): the waypoints lie in its cell, the body steps the 1/8–1/4 itself. Off the search the
        // body steps up to 1.35 (bare ground under a tree or a roof up onto a snowy bank: 1.125), the search keeps 1.1.
        static List<Block> snowKinds;
        static readonly Dictionary<Block, Cuboidf[]> snowBoxesKept = new Dictionary<Block, Cuboidf[]>();
        static int snowSearches;                        // searches going on (nested): the boxes come back after the last
        readonly HashSet<List<BEBehaviorDoor>> snowFor = new HashSet<List<BEBehaviorDoor>>();
        const float SearchStepHeight = 1.1f, WalkStepHeight = 1.35f;

        void SnowForSearch(List<BEBehaviorDoor> shut)
        {
            if (snowKinds == null)
            {
                snowKinds = new List<Block>();
                foreach (Block b in sapi.World.Blocks)
                {
                    if (b?.Code == null || b.CollisionBoxes == null || b.CollisionBoxes.Length == 0) continue;
                    string p = b.Code.Path;
                    if (!p.StartsWith("snowlayer-") && !(p.Contains("-snow") && b.BlockMaterial == EnumBlockMaterial.Plant)) continue;
                    bool low = true;
                    foreach (Cuboidf c in b.CollisionBoxes) if (c != null && c.Y2 > 0.3f) low = false;
                    if (low) snowKinds.Add(b);
                }
            }
            snowFor.Add(shut);
            if (snowSearches++ == 0)
            {
                foreach (Block b in snowKinds)
                {
                    snowBoxesKept[b] = b.CollisionBoxes;
                    b.CollisionBoxes = NoDoorBoxes;
                }
            }
            var phys = bot?.GetBehavior<EntityBehaviorControlledPhysics>();
            if (phys != null) phys.StepHeight = SearchStepHeight;
        }

        void SnowPutBack(List<BEBehaviorDoor> shut)
        {
            if (!snowFor.Remove(shut)) return;
            if (--snowSearches <= 0)
            {
                snowSearches = 0;
                foreach (KeyValuePair<Block, Cuboidf[]> kv in snowBoxesKept) kv.Key.CollisionBoxes = kv.Value;
                snowBoxesKept.Clear();
            }
            if (snowFor.Count == 0)
            {
                var phys = bot?.GetBehavior<EntityBehaviorControlledPhysics>();
                if (phys != null) phys.StepHeight = WalkStepHeight;
            }
        }

        // ---- gates for the search ----
        // A fence or wattle gate (a BlockBaseDoor with no block entity: wattlegate, roughhewnfencegate, woodenfencegate,
        // bamboogate) shut is a wall to the search: the box of its block, the same for every gate of that kind. A way
        // through two shut gates was never found (FindDoorWay takes one door at a time): 13.10 Ждана, from the garden
        // (a wattle fence with a gate) to the chest in her house (the yard's wattle fence with its gate, then the door) —
        // «no path», and she told everyone the fence had shut her chest off. For a search each kind of shut gate in the
        // area is empty — its block's box (nothing sent, put back right after); the bot opens the gates on the way itself
        // (DoorOnPath, ThroughDoor) — unless a gate of that kind there may not be opened (a pen with animals): that kind
        // stays a wall, as before (a single gate of it is still got through by FindDoorWay).

        static readonly string[] GateKinds = { "wattlegate-*", "woodenfencegate-*", "roughhewnfencegate-*", "bamboogate-*" };
        static bool[] shutGateId;
        static int[] shutGateIds;
        readonly Dictionary<long, double> gateChunkUntil = new Dictionary<long, double>();
        readonly Dictionary<long, List<BlockPos>> gateChunkCells = new Dictionary<long, List<BlockPos>>();
        readonly Dictionary<Block, Cuboidf[]> gateBoxesKept = new Dictionary<Block, Cuboidf[]>();
        readonly Dictionary<List<BEBehaviorDoor>, List<Block>> gatesOpenedFor = new Dictionary<List<BEBehaviorDoor>, List<Block>>();

        /// <summary>The block ids of the shut gates with no block entity, once.</summary>
        void FindShutGateKinds()
        {
            if (shutGateIds != null) return;
            var ids = new List<int>();
            int max = 0;
            foreach (string kind in GateKinds)
            {
                Block[] found = sapi.World.SearchBlocks(new AssetLocation(kind));
                if (found == null) continue;
                foreach (Block b in found)
                {
                    var bd = b as BlockBaseDoor;
                    if (bd == null || b.EntityClass != null || bd.IsOpened() || b.CollisionBoxes == null || b.CollisionBoxes.Length == 0) continue;
                    ids.Add(b.BlockId);
                    max = Math.Max(max, b.BlockId);
                }
            }
            shutGateId = new bool[max + 1];
            foreach (int id in ids) shutGateId[id] = true;
            shutGateIds = ids.ToArray();
        }

        bool IsShutGate(Block b) => b != null && b.BlockId > 0 && b.BlockId < shutGateId.Length && shutGateId[b.BlockId];

        /// <summary>Where the shut gates of a chunk stand: looked over again once a minute (one gone or opened since is
        /// checked at the search; one put there since waits till the next look — a wall till then, as before).</summary>
        List<BlockPos> GatesIn(int cx, int cy, int cz)
        {
            long key = ((long)cy << 44) | ((long)(cz & 0x3FFFFF) << 22) | (long)(cx & 0x3FFFFF);
            double until;
            List<BlockPos> cells;
            if (gateChunkUntil.TryGetValue(key, out until) && Seconds < until && gateChunkCells.TryGetValue(key, out cells)) return cells;
            cells = new List<BlockPos>();
            IWorldChunk ch = sapi.World.BlockAccessor.GetChunk(cx, cy, cz);
            if (ch != null)
            {
                ch.Unpack_ReadOnly();
                IChunkBlocks data = ch.Data;
                bool any = false;
                foreach (int id in shutGateIds)
                {
                    if (data != null && data.ContainsBlock(id)) { any = true; break; }
                }
                if (any)
                {
                    int cs = GlobalConstants.ChunkSize;
                    int n = data.Length;
                    for (int i = 0; i < n; i++)
                    {
                        int id = data[i];
                        if (id <= 0 || id >= shutGateId.Length || !shutGateId[id]) continue;
                        cells.Add(new BlockPos(cx * cs + i % cs, cy * cs + i / (cs * cs), cz * cs + (i / cs) % cs, 0));
                    }
                }
            }
            gateChunkUntil[key] = Seconds + 60;
            gateChunkCells[key] = cells;
            return cells;
        }

        // The gates in the area of the search going on that may not be opened (a pen with animals), and the kinds made
        // empty although such a gate is one of them (others of the kind are free to open): a way that steps into one of
        // those cells is searched again with those kinds as walls (Search, Doors.cs). Before, one shut pen of a kind kept
        // every gate of that kind a wall: on a farm the yard's gates and the pens' gates are often the same block.
        readonly List<BlockPos> searchShutGates = new List<BlockPos>();
        readonly List<Block> searchMixedGates = new List<Block>();

        void GatesForSearch(List<BEBehaviorDoor> shut, int x1, int x2, int y1, int y2, int z1, int z2)
        {
            FindShutGateKinds();
            searchShutGates.Clear();
            searchMixedGates.Clear();
            if (shutGateIds.Length == 0) return;
            IBlockAccessor ba = sapi.World.BlockAccessor;
            int cs = GlobalConstants.ChunkSize;
            var open = new List<Block>();
            var walls = new HashSet<int>();
            for (int cx = FloorDiv(x1, cs); cx <= FloorDiv(x2, cs); cx++)
            {
                for (int cz = FloorDiv(z1, cs); cz <= FloorDiv(z2, cs); cz++)
                {
                    for (int cy = FloorDiv(y1, cs); cy <= FloorDiv(y2, cs); cy++)
                    {
                        foreach (BlockPos p in GatesIn(cx, cy, cz))
                        {
                            if (p.X < x1 || p.X > x2 || p.Z < z1 || p.Z > z2 || p.Y < y1 || p.Y > y2) continue;
                            Block b = ba.GetBlock(p);
                            if (!IsShutGate(b)) continue;
                            if (DoorForbidden(p, false))
                            {
                                walls.Add(b.BlockId);
                                searchShutGates.Add(p.Copy());
                            }
                            if (!open.Contains(b) && !gateBoxesKept.ContainsKey(b)) open.Add(b);
                        }
                    }
                }
            }
            var mine = new List<Block>();
            foreach (Block b in open)
            {
                gateBoxesKept[b] = b.CollisionBoxes;
                b.CollisionBoxes = NoDoorBoxes;
                mine.Add(b);
                if (walls.Contains(b.BlockId)) searchMixedGates.Add(b);
            }
            if (mine.Count > 0) gatesOpenedFor[shut] = mine;
        }

        /// <summary>Whether a found way (waypoints, and the straight stretches between them) steps into a gate that may not
        /// be opened. Only the waypoints were looked at before: a straight way through a pen's double gate has none in it
        /// (sandbox 22.10 00:17: the bot walked into the shut right wing, «caught on the way» twice, 12 s, e435).</summary>
        bool WayThroughShutGate(object res, Vec3d startAt = null)
        {
            var way = res as System.Collections.IList;
            if (way == null || searchShutGates.Count == 0) return false;
            // From where the walk starts too: right by a gate the first waypoint may already be past it (sandbox 22.10 09:15,
            // the bot back out of the pen at the gate's doorstep walked into its shut wing).
            Vec3d prev = startAt;
            foreach (object o in way)
            {
                var w = o as Vec3d;
                if (w == null) continue;
                int steps = prev == null ? 0 : Math.Max(1, (int)Math.Ceiling(HorizDist(prev, w) / 0.4));
                for (int k = prev == null ? 0 : 1; k <= steps; k++)
                {
                    double f = steps == 0 ? 1 : (double)k / steps;
                    double px = prev == null ? w.X : prev.X + (w.X - prev.X) * f, py = prev == null ? w.Y : prev.Y + (w.Y - prev.Y) * f;
                    double pz = prev == null ? w.Z : prev.Z + (w.Z - prev.Z) * f;
                    int x = (int)Math.Floor(px), y = (int)Math.Floor(py + 0.01), z = (int)Math.Floor(pz);
                    foreach (BlockPos g in searchShutGates)
                    {
                        if (g.X == x && g.Z == z && (g.Y == y || g.Y == y + 1)) return true;
                    }
                }
                prev = w;
            }
            return false;
        }

        /// <summary>The kinds of gate with one that may not be opened among them: walls (true) or empty (false) for the
        /// search now; false when there are none.</summary>
        bool SetMixedGates(bool wall)
        {
            if (searchMixedGates.Count == 0) return false;
            foreach (Block b in searchMixedGates)
            {
                Cuboidf[] kept;
                if (gateBoxesKept.TryGetValue(b, out kept)) b.CollisionBoxes = wall ? kept : NoDoorBoxes;
            }
            return true;
        }

        /// <summary>The kinds of gate with one that may not be opened among them made walls again, for the search's
        /// second try; false when there were none (nothing to try again with).</summary>
        bool WallMixedGates()
        {
            if (searchMixedGates.Count == 0) return false;
            foreach (Block b in searchMixedGates)
            {
                Cuboidf[] kept;
                if (gateBoxesKept.TryGetValue(b, out kept)) b.CollisionBoxes = kept;
            }
            searchMixedGates.Clear();
            searchShutGates.Clear();
            return true;
        }

        static int FloorDiv(int v, int d) => (int)Math.Floor((double)v / d);

        /// <summary>The pathfinder's way with a given body (the start first, the target last), or null.</summary>
        List<Vec3d> WayWith(Vec3d from, Vec3d to, Cuboidf box, int depth, int tolerance)
        {
            if (findWaypoints == null) PathExists(from, to, tolerance);         // sets the pathfinder up (Doors.cs)
            if (pathfinder == null || findWaypoints == null) return null;
            var end = new BlockPos((int)Math.Floor(to.X), (int)Math.Floor(to.Y + 0.01), (int)Math.Floor(to.Z), 0);
            List<BEBehaviorDoor> shut = DoorsForSearch(from, to);
            object res;
            try
            {
                res = Search(FeetCell(from), end, box, depth, tolerance);
            }
            finally
            {
                PutBackDoors(shut);
            }
            var way = res as System.Collections.IList;
            if (way == null) return null;
            var pts = new List<Vec3d> { from };
            foreach (object o in way)
            {
                var w = o as Vec3d;
                if (w != null) pts.Add(w);
            }
            pts.Add(to);                    // the traverser walks on to the target itself
            return pts;
        }

        /// <summary>
        /// A step a block up on the way taken from under a ceiling two blocks high. The game's search looks for room only
        /// over the block stepped onto; the body (1.85 high) rises by the step where it stands, so it needs the cell two
        /// over its feet free there too. 18.10 e289 Клод in a coal seam two blocks high: up onto a block of coal from the
        /// tunnel floor, «caught on the way … a step back and a new way» again and again, the head against the rock.
        /// </summary>
        bool StepUnderCeiling(System.Collections.IList way, Vec3d from)
        {
            if (way == null) return false;
            Vec3d prev = from;
            foreach (object o in way)
            {
                var w = o as Vec3d;
                if (w == null) continue;
                if (prev != null && w.Y - prev.Y >= 0.6 && !Free(TakeOff(prev, w).UpCopy(2))) return true;
                prev = w;
            }
            return false;
        }

        /// <summary>
        /// The cell a step up from a to b is taken from: the one beside b at a's level, nearest to a, that a body stands in
        /// (a itself when it is beside b). The game's way runs a level step and the step up into one leg: 21.10 on the stand,
        /// up a winding stair a dug, the corner before the step lay under the rock, the cell it climbs from had room, and every
        /// walk up the stair was taken for one under a ceiling — «no path found, walking straight», stuck at its foot.
        /// </summary>
        BlockPos TakeOff(Vec3d a, Vec3d b)
        {
            BlockPos ac = FeetCell(a), bc = FeetCell(b);
            if (Math.Abs(ac.X - bc.X) + Math.Abs(ac.Z - bc.Z) <= 1) return ac;
            BlockPos best = null;
            foreach (BlockFacing f in BlockFacing.HORIZONTALS)
            {
                var c = new BlockPos(bc.X + f.Normali.X, ac.Y, bc.Z + f.Normali.Z, 0);
                if (!Standable(c)) continue;
                if (best == null || Math.Abs(c.X - ac.X) + Math.Abs(c.Z - ac.Z) < Math.Abs(best.X - ac.X) + Math.Abs(best.Z - ac.Z)) best = c;
            }
            return best ?? ac;
        }

        static double LengthOf(List<Vec3d> pts)
        {
            double s = 0;
            for (int i = 1; i < pts.Count; i++) s += pts[i - 1].DistanceTo(pts[i]);
            return s;
        }

        /// <summary>A shut door or gate anywhere along a way (checked every half block).</summary>
        bool ShutDoorOn(List<Vec3d> pts)
        {
            for (int i = 1; i < pts.Count; i++)
            {
                Vec3d prev = pts[i - 1], w = pts[i];
                int steps = Math.Max(1, (int)Math.Ceiling(prev.DistanceTo(w) / 0.5));
                for (int k = 1; k <= steps; k++)
                {
                    double f = (double)k / steps;
                    var c = new BlockPos((int)Math.Floor(prev.X + (w.X - prev.X) * f), (int)Math.Floor(prev.Y + (w.Y - prev.Y) * f + 0.01),
                        (int)Math.Floor(prev.Z + (w.Z - prev.Z) * f), 0);
                    bool opened;
                    if (IsDoor(c, out opened) && !opened) return true;
                }
            }
            return false;
        }

        // ---- doors on the way, looked at just before them ----
        // A door open when the way was planned may be shut by the time the bot gets there (a player closed it): what
        // counts is its state right in front of it, as a player looks before walking through.

        static FieldInfo traverserWaypoints, traverserIndex;

        /// <summary>
        /// How much of the A* way is still to walk: to the waypoint the traverser makes for, then waypoint to waypoint to
        /// the end; way — the list itself (a new search gives a new one). -1 when walking with no way (straight).
        /// </summary>
        double PathLeft(out object way)
        {
            way = null;
            if (traverserWaypoints == null) NextWaypoint();          // its first call finds the private fields
            var list = traverserWaypoints == null ? null : traverserWaypoints.GetValue(bot.wppathTraverser) as System.Collections.IList;
            if (list == null || list.Count == 0 || traverserIndex == null) return -1;
            way = list;
            int i = Math.Min(list.Count - 1, Math.Max(0, (int)traverserIndex.GetValue(bot.wppathTraverser)));
            Vec3d prev = bot.ServerPos.XYZ;
            double sum = 0;
            for (int k = i; k < list.Count; k++)
            {
                var w = list[k] as Vec3d;
                if (w == null) continue;
                sum += prev.DistanceTo(w);
                prev = w;
            }
            return sum;
        }

        /// <summary>The traverser's way now (its waypoints), or null.</summary>
        System.Collections.IList TraverserWay()
        {
            if (traverserWaypoints == null) NextWaypoint();          // its first call finds the private fields
            return traverserWaypoints == null ? null : traverserWaypoints.GetValue(bot.wppathTraverser) as System.Collections.IList;
        }

        /// <summary>The waypoint the traverser walks to now, or null (its fields are private: reflection).</summary>
        Vec3d NextWaypoint()
        {
            if (traverserWaypoints == null)
            {
                traverserWaypoints = bot.wppathTraverser.GetType().GetField("waypoints", BindingFlags.NonPublic | BindingFlags.Instance);
                traverserIndex = bot.wppathTraverser.GetType().GetField("waypointToReachIndex", BindingFlags.NonPublic | BindingFlags.Instance);
            }
            var list = traverserWaypoints == null ? null : traverserWaypoints.GetValue(bot.wppathTraverser) as System.Collections.IList;
            if (list == null || list.Count == 0 || traverserIndex == null) return null;
            int i = Math.Min(list.Count - 1, Math.Max(0, (int)traverserIndex.GetValue(bot.wppathTraverser)));
            // A waypoint right at the feet (the start of a new way) says nothing about where the way goes: the one after it.
            Vec3d at = bot.ServerPos.XYZ;
            while (i < list.Count - 1 && list[i] is Vec3d && HorizDist((Vec3d)list[i], at) < 0.8) i++;
            return list[i] as Vec3d;
        }

        // The door the bot last went through and until when it counts as just passed: whatever way a new path starts
        // with right after it, the bot does not turn back through it.
        BlockPos lastDoor;
        double lastDoorUntil;

        /// <summary>Through a door (Doors.cs), remembered as just passed.</summary>
        IEnumerable<object> PassDoor(BlockPos door, BlockPos from, BlockPos to)
        {
            foreach (object s in ThroughDoor(door, from, to)) yield return s;
            lastDoor = door.Copy();
            lastDoorUntil = Seconds + 4;
        }

        /// <summary>
        /// A shut door or gate (not locked, not a pen's) right in front of the bot, on its way toward `toward`: the cells
        /// 0 to 1.2 m ahead, from a block under the feet to the head. from and to: its sides in the order of the way (the
        /// side further along it is the one to get to; standing in the doorway, the nearer side may be the far one).
        /// Not the door just passed, nor one whose doorstep on this side is where the walk goes (ThroughDoor walking up
        /// to it: that door is its business).
        /// </summary>
        bool ShutDoorAhead(Vec3d toward, Vec3d target, out BlockPos door, out BlockPos from, out BlockPos to)
        {
            door = from = to = null;
            Vec3d at = bot.ServerPos.XYZ;
            double dx = toward.X - at.X, dz = toward.Z - at.Z, len = Math.Sqrt(dx * dx + dz * dz);
            if (len < 0.05) return false;
            dx /= len;
            dz /= len;
            foreach (double step in new[] { 0.0, 0.6, 1.2 })
            {
                for (int dy = -1; dy <= 1; dy++)
                {
                    var c = new BlockPos((int)Math.Floor(at.X + dx * step), (int)Math.Floor(at.Y + 0.01) + dy, (int)Math.Floor(at.Z + dz * step), 0);
                    bool opened;
                    if (!IsDoor(c, out opened) || (opened && !PassShut(c))) continue;     // open across the way: shut to pass (Doors.cs)
                    if (lastDoor != null && lastDoor.Equals(c) && Seconds < lastDoorUntil) continue;
                    if (DoorForbidden(c)) continue;
                    BlockPos a, b;
                    if (!DoorSides(c, out a, out b)) continue;
                    Vec3d ca = Center(a), cb = Center(b);
                    bool aFirst = (cb.X - ca.X) * dx + (cb.Z - ca.Z) * dz > 0;
                    BlockPos f = aFirst ? a : b, t = aFirst ? b : a;
                    if (HorizDist(Center(f), target) < 0.35) continue;
                    door = c;
                    from = f;
                    to = t;
                    return true;
                }
            }
            return false;
        }

        /// <summary>Caught on something: a short step back (if there is room behind), so a new path starts clear of it.</summary>
        IEnumerable<object> StepBack()
        {
            LingerCaught(CaughtSeconds);        // the next way knows it (Linger.cs)
            bot.wppathTraverser.Stop();
            double yaw = bot.ServerPos.Yaw;
            Vec3d back = bot.ServerPos.XYZ.Add(-Math.Sin(yaw) * 0.8, 0, -Math.Cos(yaw) * 0.8);
            var cell = new BlockPos((int)Math.Floor(back.X), (int)Math.Floor(bot.ServerPos.Y + 0.01), (int)Math.Floor(back.Z), 0);
            if (!Free(cell) || !Free(cell.UpCopy()) || Free(cell.DownCopy())) yield break;     // a wall or a drop behind: stay
            // Nor into a fire (07.11 «Брод» №38: caught by a mould with the village's fire behind, each step back burnt Лада).
            IBlockAccessor fba = sapi.World.BlockAccessor;
            for (int dx = -1; dx <= 1; dx++)
                for (int dz = -1; dz <= 1; dz++)
                {
                    if (!FireAt(fba, cell.X + dx, cell.Y, cell.Z + dz) && !FireAt(fba, cell.X + dx, cell.Y - 1, cell.Z + dz)) continue;
                    double ex = Math.Max(0, Math.Max(cell.X + dx - back.X, back.X - (cell.X + dx + 1)));
                    double ez = Math.Max(0, Math.Max(cell.Z + dz - back.Z, back.Z - (cell.Z + dz + 1)));
                    if (ex * ex + ez * ez < 0.36) yield break;
                }
            bool reached = false, blocked = false;
            bot.wppathTraverser.WalkTowards(back, WalkSpeed * 0.6f, 0.2f, () => reached = true, () => blocked = true);
            double until = Seconds + 1.2;
            while (!reached && !blocked && Seconds < until) yield return null;
            bot.wppathTraverser.Stop();
        }
    }
}
