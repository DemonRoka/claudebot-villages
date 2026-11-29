using System;
using System.Collections.Generic;
using System.Reflection;
using Vintagestory.API.Common;
using Vintagestory.API.MathTools;
using Vintagestory.Essentials;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// Cells where the body recently lingered or got stuck cost more to walk through.
    /// For each metre-wide cell, every 2 s the body stood there
    /// wanting to walk (a traverser going, the body moving less than 0.3 m in a second) doubles what a step into it costs
    /// the search, more makes it dearer still, at most ×6; caught there (a step back, a walk that failed, an edge it was
    /// held at) counts as 4 s (2 at an edge) at once. What the body felt in its way — the cell it was caught going into —
    /// is known to the next walk: 8 m more for each time (at most 24: a way round that much longer is taken, a longer one
    /// not). On the stand a single caught cell ×6 was still cheaper than a way round 6 m longer, and the body was caught
    /// there six times over. It all counts half as much a minute later, and is forgotten.
    /// Dearer, never barred (no mechanic forbidden: a door, a ladder, a step stays a way): a walk whose way goes through
    /// such places looks for another with these costs (the game's own test of every cell, its costs, the dear cells on top)
    /// and takes it when it goes round them; when there is none, the same way as before — the walk never stands for it.
    /// Each bot remembers its own.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        const double LingerSeconds = 2, LingerMax = 6, LingerHalfLife = 60, LingerSlow = 0.3;
        const double CaughtSeconds = 4, EdgeSeconds = 2, FeltMetres = 8, FeltMax = 24;
        const double LingerNotice = 0.5;           // a way this much dearer over its cells (cost − 1 summed) is looked round

        readonly Dictionary<long, double[]> lingered = new Dictionary<long, double[]>();    // cell → [seconds, when counted]
        Vec3d lingerLast;
        double lingerLastAt, lingerPruneAt, lingerSaidAt = -1e9;

        static long LingerKey(int x, int y, int z) => ((long)(y & 0xFFFF) << 44) | ((long)(z & 0x3FFFFF) << 22) | (long)(x & 0x3FFFFF);

        static BlockPos CellOf(Vec3d p) => new BlockPos((int)Math.Floor(p.X), (int)Math.Floor(p.Y + 0.01), (int)Math.Floor(p.Z), 0);

        /// <summary>Seconds of treading on the spot counted to a cell, and times the body was caught going into it (felt in
        /// its way), the earlier ones faded.</summary>
        void Linger(BlockPos c, double seconds, double felt = 0)
        {
            if (c == null) return;
            double now = Seconds;
            long k = LingerKey(c.X, c.Y, c.Z);
            double[] v;
            if (lingered.TryGetValue(k, out v))
            {
                double fade = Math.Pow(0.5, Math.Max(0, now - v[1]) / LingerHalfLife);
                v[0] = v[0] * fade + seconds;
                v[2] = v[2] * fade + felt;
                v[1] = now;
            }
            else lingered[k] = new[] { seconds, now, felt };
        }

        /// <summary>What a step into the cell costs now, the search's own cost `plain` of it given: times up to ×6 for the
        /// treading there, and FeltMetres more for each time the body was caught going into it (at most FeltMax: a way round
        /// that much longer is still taken, a longer one not — never a wall).</summary>
        double LingerStep(int x, int y, int z, double now, double plain)
        {
            double[] v;
            double beast = DangerCost(x, z);         // near a beast not to go near (Beasts.cs)
            if (lingered.Count == 0 || !lingered.TryGetValue(LingerKey(x, y, z), out v)) return plain + beast;
            double fade = Math.Pow(0.5, Math.Max(0, now - v[1]) / LingerHalfLife);
            return plain * Math.Min(LingerMax, 1 + v[0] * fade / LingerSeconds) + Math.Min(FeltMax, v[2] * fade * FeltMetres) + beast;
        }

        /// <summary>How much more than a plain metre a step into the cell costs now (0: nothing remembered there).</summary>
        double LingerCost(int x, int y, int z, double now) => LingerStep(x, y, z, now, 1) - 1;

        /// <summary>Once a second (StuckTick): wanting to walk and hardly moving — counted where the feet are; the faded forgotten.</summary>
        void LingerTick()
        {
            double now = Seconds;
            if (bot == null || !bot.Alive)
            {
                lingerLast = null;
                return;
            }
            Vec3d at = bot.ServerPos.XYZ;
            bool walking = bot.wppathTraverser.Active || bot.linepathTraverser.Active;
            if (walking && lingerLast != null && at.DistanceTo(lingerLast) < LingerSlow * Math.Max(1, now - lingerLastAt))
                Linger(FeetCell(at), Math.Min(2, now - lingerLastAt));
            lingerLast = at.Clone();
            lingerLastAt = now;
            if (now < lingerPruneAt) return;
            lingerPruneAt = now + 30;
            var gone = new List<long>();
            foreach (KeyValuePair<long, double[]> kv in lingered)
            {
                if ((kv.Value[0] + kv.Value[2] * 10) * Math.Pow(0.5, Math.Max(0, now - kv.Value[1]) / LingerHalfLife) < 0.2) gone.Add(kv.Key);
            }
            foreach (long k in gone) lingered.Remove(k);
        }

        /// <summary>Caught on the way (a step back, a walk that failed here): this cell and the one it was going into, at once.</summary>
        void LingerCaught(double seconds)
        {
            if (bot == null) return;
            BlockPos here = FeetCell(bot.ServerPos.XYZ);
            Linger(here, seconds);
            // Ahead: where the body faces (the walk turns it towards its waypoint; the traverser that found itself stuck has
            // already stopped, its way is gone by now — the stand 01.11: only the cell it stood in was counted).
            double yaw = bot.ServerPos.Yaw;
            int ax = (int)Math.Floor(bot.ServerPos.X + Math.Sin(yaw) * 0.8), az = (int)Math.Floor(bot.ServerPos.Z + Math.Cos(yaw) * 0.8);
            if (ax == here.X && az == here.Z) return;
            // The column ahead, a block down to two up: the search's way into it may be a step up or down (over a thin thing
            // two high it takes for a stepping stone, its node is two up: a mannequin, the stand 01.11).
            for (int dy = -1; dy <= 2; dy++) Linger(new BlockPos(ax, here.Y + dy, az, 0), seconds, 1);
        }

        /// <summary>How much dearer a way is for what is remembered on it: (cost − 1) of each cell it goes through, summed;
        /// the cell it starts in and the one it ends in left out (no way avoids those).</summary>
        double LingerOn(List<Vec3d> way)
        {
            if (way == null || way.Count < 2 || lingered.Count == 0 && dangerCircles.Count == 0) return 0;
            double now = Seconds, sum = 0;
            BlockPos first = CellOf(way[0]), last = CellOf(way[way.Count - 1]);
            long prev = long.MinValue;
            for (int i = 1; i < way.Count; i++)
            {
                Vec3d a = way[i - 1], b = way[i];
                int steps = Math.Max(1, (int)Math.Ceiling(a.DistanceTo(b) / 0.5));
                for (int s = 1; s <= steps; s++)
                {
                    double f = (double)s / steps;
                    int x = (int)Math.Floor(a.X + (b.X - a.X) * f), y = (int)Math.Floor(a.Y + (b.Y - a.Y) * f + 0.01), z = (int)Math.Floor(a.Z + (b.Z - a.Z) * f);
                    long k = LingerKey(x, y, z);
                    if (k == prev) continue;
                    prev = k;
                    if (x == first.X && y == first.Y && z == first.Z || x == last.X && y == last.Y && z == last.Z) continue;
                    sum += LingerCost(x, y, z, now);
                }
            }
            return sum;
        }

        /// <summary>A way's cells for the log (the first 24), each with its remembered cost when it has one.</summary>
        string WayWords(List<Vec3d> way)
        {
            var sb = new System.Text.StringBuilder();
            double now = Seconds;
            for (int i = 0; i < way.Count; i++)
            {
                if (i == 24)
                {
                    sb.Append("… (" + way.Count + ")");
                    break;
                }
                Vec3d w = way[i];
                BlockPos c = CellOf(w);
                double v = LingerCost(c.X, c.Y, c.Z, now);
                sb.Append(c.X % 1000).Append(',').Append(c.Y).Append(',').Append(c.Z % 1000).Append(v > 0 ? "(+" + N(v) + ")" : "").Append(' ');
            }
            return sb.ToString().TrimEnd();
        }

        /// <summary>The dearest remembered cell on a way, for the words.</summary>
        BlockPos LingerWorst(List<Vec3d> way)
        {
            double now = Seconds, worst = 0;
            BlockPos at = null;
            foreach (Vec3d w in way)
            {
                BlockPos c = CellOf(w);
                double v = LingerCost(c.X, c.Y, c.Z, now);
                if (v > worst)
                {
                    worst = v;
                    at = c;
                }
            }
            return at;
        }

        /// <summary>
        /// The walk's way (chosen by NavigateRoomy) goes through places remembered dear, over store tops, or up a step
        /// higher than the body climbs (StoreTops.cs): the way of our own search, with those costs and the real heights,
        /// walked when it goes round them (true); false — none round them, the walk goes on as it would have.
        /// </summary>
        bool LingerWalk(List<Vec3d> way, Vec3d from, Vec3d target, Cuboidf body, int tolerance, float speed, Action done, Action stuck)
        {
            if (way == null) return false;
            DangerCirclesNow();
            double lingerWas = LingerOn(way);
            int tops = StoreTopsOn(way);
            double rise;
            BlockPos high = RiseTooHigh(way, from, out rise);
            BlockPos squeeze = SqueezeOn(way, from);
            if (lingerWas < LingerNotice && tops == 0 && high == null && squeeze == null) return false;
            // A step the body cannot make (too high, through a corner) is worse than any way round; a store top as dear as
            // StoreTopCost metres.
            double was = lingerWas + tops * StoreTopCost + (high != null || squeeze != null ? 1e6 : 0);
            EnumAICreatureType kind = KindFor(CellOf(target));
            List<Vec3d> dear = null;
            try
            {
                foreach (float m in new[] { RoomMargins[1], 0f })
                {
                    // The walk's own search (the budget spent by its roomy tries, they fail through every node at a doorway a
                    // block wide): the body as it is always gets it.
                    if (m > 0 && !SearchBudgetLeft) continue;
                    dear = LingerWayWith(from, target, m > 0 ? Roomier(body, m) : body, m > 0 ? RoomDepths[1] : PathDepth,
                        m > 0 && tolerance > 0 ? Math.Max(tolerance, 2) : tolerance, kind);
                    // (a roomy one ending over the goal under a roof: the body as it is, with the walk's own tolerance — Paths.cs)
                    if (dear != null && !StepUnderCeiling(dear, from) && !(m > 0 && GoalUnderWayEnd(dear))) break;
                    dear = null;
                }
            }
            catch (Exception e)
            {
                // The game's search changed under us (another version): the walk as it would have gone.
                Log("path costs: the search with the dear places failed (" + e.GetType().Name + ": " + e.Message + ")");
                return false;
            }
            BlockPos worst = LingerWorst(way);
            string where = worst != null ? " (" + P(worst) + ")" : "";
            double dearRise;
            int dearTops = dear == null ? 0 : StoreTopsOn(dear);
            BlockPos dearHigh = dear == null ? null : RiseTooHigh(dear, from, out dearRise);
            BlockPos dearSqueeze = dear == null ? null : SqueezeOn(dear, from);
            double round = dear == null ? -1 : LingerOn(dear) + dearTops * StoreTopCost + (dearHigh != null || dearSqueeze != null ? 1e6 : 0);
            // In words: what was wrong with the way (the places trodden lately, the store tops, the step too high).
            string why = StoreTopsWords(tops, high, rise, squeeze);
            string wrong = (lingerWas >= LingerNotice ? "where I trod on the spot or got caught lately" + where + " (dearer by " + N(lingerWas) + ")" : "")
                + (why.Length > 0 && lingerWas >= LingerNotice ? "; " : "") + why;
            if (dear == null || round >= was - 0.01)
            {
                if (Seconds - lingerSaidAt > 30)
                {
                    lingerSaidAt = Seconds;
                    Log("the way goes " + wrong + ": no way round it ("
                        + (dear == null ? "no way found" : "the dear way the same, " + N(round)) + "), the same way: " + WayWords(way)
                        + (dear != null ? " | dear: " + WayWords(dear) : ""));
                }
                return false;
            }
            if (!FollowWay(dear, target, speed, tolerance == 0 ? 0.12f : WaypointReach, done, stuck)) return false;
            CenterThroughDoors();
            KeepOffFires();             // Costs.cs
            WaterWaypoints();           // Swim.cs
            if (lingerWas >= LingerNotice && WayInDanger(way)) Progress("round a beast that is angry or struck one of us lately" + where);
            else if (lingerWas >= LingerNotice) Progress("round the place where I got caught or trod on the spot lately" + where);
            else Progress("round, not " + why);
            if (lingerWas >= LingerNotice)
                Log("round the place where I got caught or trod on the spot lately (dearer by " + N(lingerWas) + ", round it " + N(round)
                    + (why.Length > 0 ? "; the way also went " + why : "") + "): " + WayWords(dear));
            else Log("round, not " + why + " (round it " + N(round) + "): " + WayWords(dear) + " | was: " + WayWords(way));
            return true;
        }

        // ---- the search with the dear cells ----
        // The game's A* (AStar.FindPathOrEscapePath) cannot be given a cost of its own, and a subclass cannot override it
        // here (the mod compiler does not see the List in its signature, CS0012). So the same search, its loop here: the
        // game's own test of a cell (AStar.traversable, protected: a delegate to it) with its costs, a remembered cell's
        // cost times its step.

        delegate bool TraversableFn(PathNode node, float stepHeight, int maxFallHeight, Cuboidf box, Cardinal fromDir, ref float extraCost);
        static TraversableFn traversableFn;
        static AStar traversableOf;
        static FieldInfo astarBlockAccess;

        /// <summary>The way from `from` to `to` with the remembered cells dearer (the start first, the target last), or null.</summary>
        List<Vec3d> LingerWayWith(Vec3d from, Vec3d to, Cuboidf box, int depth, int tolerance, EnumAICreatureType kind)
        {
            if (pathfinder == null) pathfinder = sapi.ModLoader.GetModSystem<PathfindSystem>();
            AStar astar = pathfinder?.astar;
            if (astar == null) return null;
            if (traversableOf != astar)
            {
                traversableOf = astar;
                MethodInfo mi = typeof(AStar).GetMethod("traversable", BindingFlags.NonPublic | BindingFlags.Instance);
                astarBlockAccess = typeof(AStar).GetField("blockAccess", BindingFlags.NonPublic | BindingFlags.Instance);
                traversableFn = mi == null ? null : Delegate.CreateDelegate(typeof(TraversableFn), astar, mi, false) as TraversableFn;
                if (traversableFn == null) Log("path costs: the game's test of a cell not found, no dear places for the search");
            }
            if (traversableFn == null) return null;
            BlockPos start = FeetCell(from), end = CellOf(to);
            List<BEBehaviorDoor> shut = DoorsForSearch(from, to);
            bool hot = HotForSearch(start, end);
            double t0 = searchClock.Elapsed.TotalMilliseconds;
            PathNode[] nodes;
            try
            {
                (astarBlockAccess?.GetValue(astar) as ICachingBlockAccessor)?.Begin();
                astar.creatureType = kind;
                astar.centerOffsetX = 0.5;
                astar.centerOffsetZ = 0.5;
                nodes = LingerSearch(start, end, box, depth, tolerance, StartFloor(from));
            }
            finally
            {
                if (hot) HotPutBack();
                PutBackDoors(shut);
                searchSpentMs += searchClock.Elapsed.TotalMilliseconds - t0;
            }
            if (nodes == null) return null;
            // Every step at the middle of its cell, the first too: nodes[0] is the first step, not the start (the start's path
            // length is 0); the game's ToWaypoints leaves it out, and the body cut the corner (Paths.cs FirstStepBack).
            var pts = new List<Vec3d> { from };
            for (int i = 0; i < nodes.Length; i++) pts.Add(nodes[i].ToWaypoint().Add(0.5, 0, 0.5));
            pts.Add(to);
            return pts;
        }

        /// <summary>
        /// The game's A* loop (FindPathOrEscapePath), a step's cost times the cell's remembered cost; a store top dearer by
        /// StoreTopCost, and no step up more than the body climbs by the real tops under the feet (StoreTops.cs: the game's
        /// test of a cell knows only the cell stepped into, not the height the feet come from). startFloor: the feet's height
        /// at the start.
        /// </summary>
        PathNode[] LingerSearch(BlockPos start, BlockPos end, Cuboidf box, int depth, int tolerance, double startFloor)
        {
            double now = Seconds;
            var open = new PathNodeSet();
            var closed = new HashSet<PathNode>();
            var startNode = new PathNode(start);
            var endNode = new PathNode(end);
            open.Add(startNode);
            int looked = 0;
            TickWatch.Where("dear cells");
            while (open.Count > 0)
            {
                TickWatch.Count++;
                if (looked++ > depth) return null;
                PathNode cur = open.RemoveNearest();
                closed.Add(cur);
                if (cur == endNode || tolerance > 0 && Math.Abs(cur.X - end.X) <= tolerance && Math.Abs(cur.Z - end.Z) <= tolerance
                    && Math.Abs(cur.Y - end.Y) <= tolerance)
                {
                    var path = new PathNode[cur.pathLength];
                    PathNode n = cur;
                    for (int i = cur.pathLength - 1; i >= 0; i--)
                    {
                        path[i] = n;
                        n = n.Parent;
                    }
                    return path;
                }
                double curFloor = (object)cur == (object)startNode ? startFloor : FloorAt(cur);
                foreach (Cardinal card in Cardinal.ALL)
                {
                    var next = new PathNode(cur, card);
                    float extra = 0;
                    PathNode known = open.TryFindValue(next);
                    if ((object)known != null)          // its == compares fields: null throws (as the game, by reference)
                    {
                        float g = cur.gCost + cur.distanceTo(next);
                        if (known.gCost > g + 0.0001f && traversableFn(next, 1.1f, 4, box, card, ref extra) && !TooHighFrom(cur, (object)cur == (object)startNode ? startFloor : double.NaN, next)
                            && !CornerSqueeze(cur, curFloor, next))
                        {
                            float step = (float)LingerStep(next.X, next.Y, next.Z, now, cur.distanceTo(next) + extra) + TopCost(next, endNode);
                            if (known.gCost > cur.gCost + step + 0.0001f)
                            {
                                known.gCost = cur.gCost + step;
                                known.Parent = cur;
                                known.pathLength = cur.pathLength + 1;
                            }
                        }
                    }
                    else if (!closed.Contains(next) && traversableFn(next, 1.1f, 4, box, card, ref extra) && !TooHighFrom(cur, (object)cur == (object)startNode ? startFloor : double.NaN, next)
                        && !CornerSqueeze(cur, curFloor, next))
                    {
                        next.gCost = cur.gCost + (float)LingerStep(next.X, next.Y, next.Z, now, cur.distanceTo(next) + extra) + TopCost(next, endNode);
                        next.Parent = cur;
                        next.pathLength = cur.pathLength + 1;
                        next.hCost = next.distanceTo(endNode);
                        open.Add(next);
                    }
                }
            }
            return null;
        }

        /// <summary>A step from cell a up into node n higher than the body climbs (StoreTops.cs): off a by its side towards
        /// n (startFloor instead at the start: the body is where it is), onto n by its side towards a.</summary>
        bool TooHighFrom(BlockPos a, double startFloor, BlockPos n)
        {
            double from = double.IsNaN(startFloor) ? FloorAt(a, n, BodyReach) : startFloor;
            if (double.IsNaN(from)) return false;
            double f = FloorAt(n, a);
            return !double.IsNaN(f) && f - from > RealStepMax;
        }

        /// <summary>What standing on a store at n adds to a step (not at the way's end: no way avoids that).</summary>
        float TopCost(BlockPos n, BlockPos end) => !n.Equals(end) && StoreUnder(n) ? (float)StoreTopCost : 0f;
    }
}
