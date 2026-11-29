using System;
using System.Collections.Generic;
using System.Diagnostics;
using Vintagestory.API.Common;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// A way over the land for a far walk the pathfinder does not find (18.10 e268 Смоляной Бор: 150 m from the reeds by
    /// the water to the village's fire, round the gravel ridge and along the bank — «no path» for roast, goto and home, while
    /// Чеслава walked it in 22 short hops). As a player who knows the land goes round the hill: the ground of every column
    /// over the box between here and there (under the leaves, not in water, no trunk in the way), a search over it — a
    /// block up or three down a step, no corner cut — and the walk along it hop by hop, each hop a walk the pathfinder
    /// does find.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        const int RouteMargin = 24;         // blocks round the box of the two ends the way may take
        const int RouteSide = 360;          // a box wider than this is no walk for one order (travel)
        const int RouteNodes = 90000;       // columns looked over at most
        const double RouteBudgetMs = 8;     // of a tick
        const int RouteHop = 9;             // blocks between the points walked to
        const int NoFeet = int.MinValue;
        int routeDepth;                     // a hop's own walk finds its way by the pathfinder only

        /// <summary>
        /// The feet cell's y of the column at x z nearest a walker whose feet are at refY — the same level, a block up, up
        /// to three down — where one stands; else NoFeet (water, a crown, a wall, not loaded). Not the column's top: under a
        /// roof that is the roof (19.10 e302/e292: the way to the store inside its house and out of a hut's doorway, whose
        /// thatch reaches over the cells by the door, «1 columns looked over»). A door or gate is walked through, as the walk
        /// opens it.
        /// </summary>
        int ColumnFeet(int x, int z, int refY)
        {
            var p = new BlockPos(x, refY, z, 0);
            foreach (int dy in new[] { 0, 1, -1, -2, -3 })
            {
                p.Y = refY + dy;
                if (RouteStand(p) || RouteWater(p)) return p.Y;
            }
            return NoFeet;
        }

        /// <summary>
        /// Water a walker crosses with the head out: a ford (the feet in it, firm ground under) or its top where one swims
        /// (19.10 e319: Богумила «no way over the land» from the stream to the village's fire, while Твердислав went the same
        /// way across the pond 504744 514918 → 504774 514924). Dearer than land (RouteCost), never under a roof of water.
        /// </summary>
        bool RouteWater(BlockPos p)
        {
            if (p.Y < 2 || !RouteWet(p) || RouteWet(p.UpCopy()) || !RoutePass(p.UpCopy()) || !RoutePass(p.UpCopy(2))) return false;
            Block fl = sapi.World.BlockAccessor.GetBlock(p, BlockLayersAccess.Fluid);
            if (fl.LiquidCode == "lava") return false;
            BlockPos under = p.DownCopy();
            return RoutePass(p) && (RouteWet(under) || !Free(under) && LowFloorTop(under) < 0 && StepOnto(under));
        }

        /// <summary>What a step onto this cell costs over plain land: a ford, more for swimming (the walk swims there).</summary>
        double RouteCost(BlockPos p)
        {
            if (!RouteWet(p)) return 0;
            return RouteWet(p.DownCopy()) ? 6 : 1.5;
        }

        /// <summary>The feet cell's y on the column's top ground from the sky down (under leaves, not in water), else
        /// NoFeet: the rim round a shaft (Pits.cs ShaftRim).</summary>
        int ColumnFeet(int x, int z)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            int top = ba.GetRainMapHeightAt(x, z);
            if (top <= 0) return NoFeet;
            var p = new BlockPos(x, top + 1, z, 0);
            for (int i = 0; i < 48 && p.Y > 1; i++, p.Y--)
            {
                if (RouteWet(p)) return NoFeet;                                          // water (or lava) over the ground
                Block b = ba.GetBlock(p, BlockLayersAccess.Solid);
                if (b == null || b.Id == 0 || b.Replaceable >= 6000) continue;          // air, grass, a layer of snow
                string path = b.Code?.Path ?? "";
                if (b is BlockLeaves || path.StartsWith("leaves") || path.StartsWith("log-grown") || path.StartsWith("log-resin"))
                    continue;                                                           // a crown: the ground is under it
                p.Y++;
                return Standable(p) ? p.Y : NoFeet;
            }
            return NoFeet;
        }

        /// <summary>Feet at x y z deep under the land: more than CaveBelow under the column's top, with rock, soil, gravel or
        /// sand over the head (a cave, a working) — not a valley or a pit open to the sky, not a hut under sod.</summary>
        bool DeepUnder(int x, int y, int z)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            int top = ba.GetRainMapHeightAt(x, z);
            if (top - y <= CaveBelow) return false;
            var p = new BlockPos(x, y, z, 0);
            for (int yy = y + 2; yy <= top; yy++)
            {
                p.Y = yy;
                Block b = ba.GetBlock(p, BlockLayersAccess.Solid);
                if (b == null || b.Id == 0) continue;
                EnumBlockMaterial m = b.BlockMaterial;
                if (m == EnumBlockMaterial.Stone || m == EnumBlockMaterial.Soil || m == EnumBlockMaterial.Gravel || m == EnumBlockMaterial.Sand
                    || m == EnumBlockMaterial.Ore) return true;
            }
            return false;
        }

        bool RouteWet(BlockPos p)
        {
            Block fl = sapi.World.BlockAccessor.GetBlock(p, BlockLayersAccess.Fluid);
            return fl != null && fl.Id != 0 && fl.IsLiquid();
        }

        /// <summary>A cell the walk passes: empty, or a door or gate (opened on the way) — its upper half too, which is a
        /// part block pointing at the door below (19.10 W1: «multiblock-monolithic-0-p1-0» over the store's door read as a
        /// wall, the way stopped 3 m short of the chests).</summary>
        bool RoutePass(BlockPos p)
        {
            if (Free(p)) return true;
            // A door as Doors.cs knows one: the old kinds and today's doors, blocks with a door's behaviour (door-crude,
            // door-solid: no BlockBaseDoor) — 19.10 W1/W2, both read as walls.
            bool opened;
            Block b = sapi.World.BlockAccessor.GetBlock(p);
            if (b is BlockBaseDoor || IsDoor(p, out opened)) return true;
            return b is BlockMultiblock mb && IsDoor(p.AddCopy(mb.OffsetInv), out opened);
        }

        /// <summary>A cell to stand in for the way over the land (Standable, with doors and gates passed through): not in
        /// water, not on a crown or a trunk (19.10 e314: Богумила stood on a pine at 129 over the village at 117).</summary>
        bool RouteStand(BlockPos p)
        {
            if (p.Y < 2 || RouteWet(p) || RouteWet(p.UpCopy()) || !RoutePass(p.UpCopy())) return false;
            BlockPos under = p.DownCopy();
            Block below = sapi.World.BlockAccessor.GetBlock(under);
            string path = below.Code?.Path ?? "";
            bool shut;
            if (below is BlockLeaves || below is BlockBaseDoor || below is BlockMultiblock || IsDoor(under, out shut)
                || path.StartsWith("leaves") || path.StartsWith("log-grown") || path.StartsWith("log-resin")
                || path.StartsWith("fruittree-"))           // the crown of an orchard's tree (27.10 Брод: a goal at 121 on it)
                return false;
            if (RoutePass(p)) return !Free(under) && LowFloorTop(under) < 0 && StepOnto(under);     // not on a fence (Doors.cs)
            double top = LowFloorTop(p);
            return top >= 0 && StepOnto(p) && (top + 1.85 <= 2.0 || RoutePass(p.UpCopy(2)));
        }

        /// <summary>
        /// The points of a way over the land from the bot to the target, the target's own column last; null when the land
        /// gives none (or it is too far for one walk). Looked for a few milliseconds a tick.
        /// </summary>
        IEnumerable<object> LandRoute(Vec3d target, List<Vec3d> route)
        {
            // The same look from about here to the same place a minute ago gave none: not again (19.10 e302: Чеслава's
            // take by the village's fire asked it 8 times in 22 s, each a second's look over 27000 columns).
            string key = (int)Math.Floor(target.X) + "," + (int)Math.Floor(target.Y) + "," + (int)Math.Floor(target.Z) + "@"
                + (int)Math.Floor(bot.ServerPos.X / 4) + "," + (int)Math.Floor(bot.ServerPos.Z / 4);
            double failedAt;
            if (landFails.TryGetValue(key, out failedAt) && Seconds - failedAt < 60)
            {
                Progress("no way over the land to " + P(target) + " (looked over a moment ago from here)");
                yield break;
            }
            // Close round the line first, then wider (18.10 e218: from the low ground north-east of the plaza the way goes
            // round the ridge 48 m west of where the bot stood).
            var why = new string[1];
            foreach (int margin in new[] { RouteMargin, RouteMargin * 8 / 3 })
            {
                foreach (object s in LandRouteIn(target, route, margin, why)) yield return s;
                if (route.Count > 0) yield break;
            }
            if (landFails.Count > 200) landFails.Clear();
            landFails[key] = Seconds;
            Progress("no way over the land to " + P(target) + ": " + (why[0] ?? "none"));
        }

        readonly Dictionary<string, double> landFails = new Dictionary<string, double>();

        // The last look over the land that gave no way: to what, the place it got nearest to, when (Skills.cs WayHint).
        Vec3d landMissFor, landMissNear;
        double landMissAt = -1e9;

        IEnumerable<object> LandRouteIn(Vec3d target, List<Vec3d> route, int margin, string[] why)
        {
            int ax = (int)Math.Floor(bot.ServerPos.X), az = (int)Math.Floor(bot.ServerPos.Z);
            int bx = (int)Math.Floor(target.X), bz = (int)Math.Floor(target.Z);
            int x1 = Math.Min(ax, bx) - margin, x2 = Math.Max(ax, bx) + margin;
            int z1 = Math.Min(az, bz) - margin, z2 = Math.Max(az, bz) + margin;
            if (x2 - x1 > RouteSide || z2 - z1 > RouteSide)
            {
                why[0] = why[0] ?? "too far for one walk (travel in hops)";
                yield break;
            }
            for (int i = 0; i < 60 && LoadArea(x1, z1, x2, z2) > 0; i++) yield return 0.25;
            int d = z2 - z1 + 1;
            var watch = Stopwatch.StartNew();
            // A place is a column and the level of the feet in it: under a roof the floor and the roof are two places, the
            // way to each its own (19.10 W1: the store's door looked at first from its roof was no place, and stayed none
            // for the walk up to it from the ground). The feet a step from a level, looked at once.
            var near = new Dictionary<long, int>();
            System.Func<int, int, int, int> F = (x, z, refY) =>
            {
                long key = ((long)((x - x1) * d + (z - z1)) << 9) | (long)(refY & 511);
                int y;
                if (!near.TryGetValue(key, out y)) near[key] = y = ColumnFeet(x, z, refY);
                return y;
            };
            System.Func<int, int, int, long> Node = (x, z, y) => ((long)((x - x1) * d + (z - z1)) << 9) | (long)(y & 511);
            System.Func<long, int> NX = id => (int)(id >> 9) / d + x1;
            System.Func<long, int> NZ = id => (int)(id >> 9) % d + z1;
            System.Func<long, int> NY = id => (int)(id & 511);
            int ty = (int)Math.Floor(target.Y + 0.01);
            int ay = (int)Math.Floor(bot.ServerPos.Y + 0.01);
            // Over the land, not down into a cave whose way back up it would not find (23.10 «Рудный Ключ» Забава: three
            // down a step, a cave mouth under a rocky hill, from 117 to 62 — no step up out of there, no pickaxe): a place
            // deep under the land only when the walk starts or ends under it (a working, a cave walked in).
            bool deepOk = DeepUnder(ax, ay, az) || DeepUnder(bx, ty, bz);
            // The bot's own cell may be no «ground» to the look (a step, a slab, a doorway): its feet count.
            long start = Node(ax, az, ay), goal = -1;
            var cost = new Dictionary<long, double> { [start] = 0 };
            var came = new Dictionary<long, long> { [start] = -1 };
            var heapF = new List<double>();
            var heapI = new List<long>();
            HeapPushL(heapF, heapI, Math.Sqrt(Sq(bx - ax) + Sq(bz - az)), start);
            int n = 0;
            bool found = false;
            int[] dx = { 1, -1, 0, 0, 1, 1, -1, -1 }, dz = { 0, 0, 1, -1, 1, -1, 1, -1 };
            double now = Seconds;
            TickWatch.Where("land route");
            while (heapF.Count > 0)
            {
                double f0;
                long cur = HeapPopL(heapF, heapI, out f0);
                TickWatch.Count++;
                int cx = NX(cur), cz = NZ(cur), cy = NY(cur);
                if (f0 > cost[cur] + Math.Sqrt(Sq(bx - cx) + Sq(bz - cz)) + 1e-6) continue;     // a stale entry
                // There: the target's column or one beside it at about its height (a chest, a fire, a block to work is
                // no cell to stand in; the last hop walks the rest).
                if (Math.Abs(cx - bx) <= 1 && Math.Abs(cz - bz) <= 1 && Math.Abs(cy - ty) <= 2) { goal = cur; found = true; break; }
                if (++n > RouteNodes) break;
                if (watch.Elapsed.TotalMilliseconds > RouteBudgetMs)
                {
                    yield return null;
                    watch.Restart();
                }
                double cc = cost[cur];
                for (int k = 0; k < 8; k++)
                {
                    int nx = cx + dx[k], nz = cz + dz[k];
                    if (nx < x1 || nx > x2 || nz < z1 || nz > z2) continue;
                    int ny = F(nx, nz, cy);
                    if (ny == NoFeet || ny - cy > 1 || cy - ny > 3) continue;
                    if (!deepOk && ny < cy && DeepUnder(nx, ny, nz)) continue;
                    if (k >= 4)
                    {
                        int sa = F(cx + dx[k], cz, cy), sb = F(cx, cz + dz[k], cy);     // no corner cut past a hole or water
                        if (sa == NoFeet || sb == NoFeet || Math.Abs(sa - cy) > 1 || Math.Abs(sb - cy) > 1) continue;
                    }
                    long ni = Node(nx, nz, ny);
                    // A drop of two or three a careful step off, dearer than a slope walked down; where the body fell or got
                    // caught lately dearer still (Linger.cs; Брод №52: down a hillside of drops, fell twice in 6 s).
                    double nc = cc + (k >= 4 ? 1.414 : 1.0) + 0.3 * Math.Abs(ny - cy) + Math.Max(0, cy - ny - 1)
                        + RouteCost(new BlockPos(nx, ny, nz, 0)) + LingerCost(nx, ny, nz, now);
                    double old;
                    if (cost.TryGetValue(ni, out old) && old <= nc) continue;
                    cost[ni] = nc;
                    came[ni] = cur;
                    HeapPushL(heapF, heapI, nc + Math.Sqrt(Sq(bx - nx) + Sq(bz - nz)), ni);
                }
            }
            if (!found)
            {
                // Where the look got nearest: the place a way stops at (a ledge, a wall, water) for whoever reads it.
                long best = start;
                double bestH = double.MaxValue;
                foreach (long c in cost.Keys)
                {
                    double h = Math.Sqrt(Sq(bx - NX(c)) + Sq(bz - NZ(c))) + 0.1 * Math.Abs(NY(c) - ty);
                    if (h < bestH) { bestH = h; best = c; }
                }
                landMissFor = target;
                landMissNear = new Vec3d(NX(best) + 0.5, NY(best), NZ(best) + 0.5);
                landMissAt = Seconds;
                why[0] = (n > RouteNodes ? "too much land to look over" : "the land round about gives none (water, drops, ledges)")
                    + " — " + n + " places looked over in " + (x2 - x1 + 1) + "×" + (z2 - z1 + 1)
                    + "; nearest it gets: " + NX(best) + " " + NY(best) + " " + NZ(best) + ", " + N(Math.Sqrt(Sq(bx - NX(best)) + Sq(bz - NZ(best)))) + " m short";
                yield break;
            }
            var cells = new List<long>();
            for (long c = goal; c != -1; c = came[c]) cells.Add(c);
            cells.Reverse();
            // Points every few blocks, where the way turns and where it changes level by more than a step; the last one the
            // target itself.
            long last = cells[0];
            int lastDir = -99, wet = 0;
            System.Func<long, bool> Wet = id => RouteWet(new BlockPos(NX(id), NY(id), NZ(id), 0));
            for (int i = 1; i < cells.Count; i++)
            {
                long pc = cells[i - 1], c = cells[i];
                int dir = (NX(c) - NX(pc)) * 3 + (NZ(c) - NZ(pc));
                double run = Math.Sqrt(Sq(NX(c) - NX(last)) + Sq(NZ(c) - NZ(last)));
                bool wc = Wet(c);
                if (wc) wet++;
                if (i == cells.Count - 1) break;
                // No point in the water: one on the last dry cell before it and on the first after (the walk between
                // wades or swims, Skills.cs WalkTo → SwimTo).
                bool edge = !wc && (Wet(pc) || i + 1 < cells.Count && Wet(cells[i + 1]));
                if (!wc && (edge || run >= RouteHop || (dir != lastDir && lastDir != -99 && run >= 4)))
                {
                    route.Add(new Vec3d(NX(c) + 0.5, NY(c), NZ(c) + 0.5));
                    last = c;
                }
                lastDir = dir;
            }
            route.Add(target);
            Progress("a way over the land: " + route.Count + " points, " + cells.Count + " cells" + (wet > 0 ? ", " + wet + " through water" : "")
                + " (" + n + " looked over)");
        }

        static void HeapPushL(List<double> f, List<long> v, double key, long val)
        {
            f.Add(key);
            v.Add(val);
            int i = f.Count - 1;
            while (i > 0)
            {
                int p = (i - 1) / 2;
                if (f[p] <= f[i]) break;
                double tf = f[p]; f[p] = f[i]; f[i] = tf;
                long tv = v[p]; v[p] = v[i]; v[i] = tv;
                i = p;
            }
        }

        static long HeapPopL(List<double> f, List<long> v, out double key)
        {
            key = f[0];
            long top = v[0];
            int last = f.Count - 1;
            f[0] = f[last];
            v[0] = v[last];
            f.RemoveAt(last);
            v.RemoveAt(last);
            int i = 0;
            while (true)
            {
                int l = 2 * i + 1, r = l + 1, m = i;
                if (l < f.Count && f[l] < f[m]) m = l;
                if (r < f.Count && f[r] < f[m]) m = r;
                if (m == i) break;
                double tf = f[m]; f[m] = f[i]; f[i] = tf;
                long tv = v[m]; v[m] = v[i]; v[i] = tv;
                i = m;
            }
            return top;
        }

        /// <summary>
        /// The walk along a way over the land; walked[0] true when the bot got within `near` of the target. A hop that is
        /// not walked ends it (the caller goes on with steps from the bag, Steps.cs).
        /// </summary>
        IEnumerable<object> WalkLandRoute(Vec3d target, double near, double timeout, bool[] walked)
        {
            var route = new List<Vec3d>();
            foreach (object s in LandRoute(target, route)) yield return s;
            if (route.Count < 2) yield break;
            routeDepth++;
            try
            {
                for (int i = 0; i < route.Count; i++)
                {
                    bool lastHop = i == route.Count - 1;
                    string fail = null;
                    IEnumerator<object> hop = WalkTo(route[i], lastHop ? near : 1.8, timeout).GetEnumerator();
                    while (true)
                    {
                        try
                        {
                            if (!hop.MoveNext()) break;
                        }
                        catch (TaskFail f)
                        {
                            if (f is WalkTimedOut) throw;
                            fail = f.Message;
                            break;
                        }
                        yield return hop.Current;
                    }
                    if (fail != null)
                    {
                        Progress("the way over the land ends at point " + (i + 1) + " of " + route.Count + ": " + fail);
                        yield break;
                    }
                }
            }
            finally
            {
                routeDepth = Math.Max(0, routeDepth - 1);      // (never below zero: a job's end may have reset it, 15.11 review)
            }
            walked[0] = bot.ServerPos.DistanceTo(target) <= near + 0.25;
        }
    }
}
