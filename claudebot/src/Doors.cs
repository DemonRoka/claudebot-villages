using System;
using System.Collections.Generic;
using System.Reflection;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.MathTools;
using Vintagestory.API.Server;
using Vintagestory.Essentials;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// Doors and gates. The game's pathfinder treats a closed door as a wall, so when there is no path the bot
    /// looks for a closed door or gate with a way to it on its side and a way on from the other side, walks up,
    /// opens it the way a player's click does, steps through and closes it behind itself.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        static readonly MethodInfo DoorOpen = typeof(BlockBaseDoor).GetMethod("Open", BindingFlags.NonPublic | BindingFlags.Instance);
        static readonly MethodInfo DoorOpenConnected = typeof(BlockBaseDoor).GetMethod("TryOpenConnectedDoor", BindingFlags.NonPublic | BindingFlags.Instance);

        BEBehaviorDoor DoorBehavior(BlockPos p)
        {
            BlockEntity be = sapi.World.BlockAccessor.GetBlockEntity(p);
            return be == null ? null : be.GetBehavior<BEBehaviorDoor>();
        }

        /// <summary>A door or gate the bot can use at p (gates, old doors by their lower half, new doors by their main block).</summary>
        bool IsDoor(BlockPos p, out bool opened)
        {
            opened = false;
            Block b = sapi.World.BlockAccessor.GetBlock(p);
            var bd = b as BlockBaseDoor;
            if (bd != null)
            {
                var old = bd as BlockDoor;
                if (old != null && old.IsUpperHalf()) return false;
                opened = bd.IsOpened();
                return true;
            }
            BEBehaviorDoor dh = DoorBehavior(p);
            if (dh == null) return false;
            opened = dh.Opened;
            return true;
        }

        /// <summary>Opens or closes it as a player's right click does (sound, the second wing of a double gate), and a gate
        /// stacked right over or under it as well, as a player clicks both: live 22.10 09:57 the mouflons' north gate is two
        /// high (gates on 115 and 116, a mouflon steps up two blocks) — the upper ones stayed shut over the bot's head and the
        /// gate «would not let me through» (e435).</summary>
        void SetDoor(BlockPos p, bool open)
        {
            SetDoorAt(p, open, true);
            // Shut by the bot's hand: no longer its debt (DoorDebt.cs).
            bool now;
            if (!open && (!IsDoor(p, out now) || !now)) PaidDoor(p);
        }

        void SetDoorAt(BlockPos p, bool open, bool stacked)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Block b = ba.GetBlock(p);
            var bd = b as BlockBaseDoor;
            if (bd != null)
            {
                if (stacked && !(bd is BlockDoor))
                {
                    foreach (BlockPos s in new[] { p.UpCopy(), p.DownCopy() })
                    {
                        var sd = ba.GetBlock(s) as BlockBaseDoor;
                        if (sd != null && !(sd is BlockDoor)) SetDoorAt(s, open, false);
                    }
                }
                if (bd.IsOpened() == open) return;
                DoorOpen.Invoke(bd, new object[] { sapi.World, null, p });
                string snd = b.Attributes == null ? null : b.Attributes["triggerSound"].AsString(null);
                sapi.World.PlaySoundAt(AssetLocation.Create(snd ?? "sounds/block/door", b.Code.Domain), p, 0.0);
                if (b.FirstCodePart() != "roughhewnfencegate" && DoorOpenConnected != null) DoorOpenConnected.Invoke(bd, new object[] { sapi.World, null, p });
                return;
            }
            BEBehaviorDoor dh = DoorBehavior(p);
            if (dh != null && dh.Opened != open) ToggleNoBreak(dh, b, open);
        }

        /// <summary>
        /// The game's ToggleDoorState, with no player: a crude door may break when used (breakOnTriggerChance 0.08), and
        /// the game then reads the player's game mode, which crashes with none. For the call the chance is 0 (the bot's
        /// hands do not break doors); everything else (wings, sounds, the other half of a double door) is the game's own.
        /// </summary>
        static void ToggleNoBreak(BEBehaviorDoor dh, Block b, bool open)
        {
            var attrs = b.Attributes == null ? null : b.Attributes.Token as Newtonsoft.Json.Linq.JObject;
            Newtonsoft.Json.Linq.JToken chance = attrs == null ? null : attrs["breakOnTriggerChance"];
            if (chance != null) attrs["breakOnTriggerChance"] = 0;
            try
            {
                dh.ToggleDoorState(null, open);
            }
            finally
            {
                if (chance != null) attrs["breakOnTriggerChance"] = chance;
            }
        }

        /// <summary>A lock or a claim the player the bot works for may not open, or the gate of a pen with animals (Feeding.cs).</summary>
        bool DoorForbidden(BlockPos p, bool note = true, bool pen = true)
        {
            if (pen && PenGateShut(p, note)) return true;
            ModSystemBlockReinforcement rein = sapi.ModLoader.GetModSystem<ModSystemBlockReinforcement>();
            if (rein != null)
            {
                BlockReinforcement r = rein.GetReinforcment(p);
                if (r != null && r.Locked) return true;
            }
            LandClaim[] claims = sapi.World.Claims.Get(p);
            if (claims == null || claims.Length == 0) return false;
            IPlayer pl = PlayerByName(talkPartner);
            return pl == null || sapi.World.Claims.TestAccess(pl, p, EnumBlockAccessFlags.Use) != EnumWorldAccessResponse.Granted;
        }

        /// <summary>
        /// A door or gate shut (or opened, open=true) by hand, as a player does it: walk up, right click. 17.10 (e188):
        /// a pen gate someone else left open — a walk shuts only the doors the bot opened itself, so Аве went to it three
        /// times and asked the player. pos=[x,y,z] (a cell of the door, or next to it); without pos the nearest door or
        /// gate within r (8) that is not as wanted. Shutting is not held back by the pen rule: that rule keeps gates shut.
        /// </summary>
        IEnumerable<object> DoorSkill(JObject o)
        {
            bool open = (string)o["do"] != "close" && ((bool?)o["open"] ?? false);
            bool was = false;
            BlockPos door = null;
            if (o["pos"] != null || o["x"] != null)
            {
                Vec3d v = TargetOf(o);
                var at = new BlockPos((int)Math.Floor(v.X), (int)Math.Floor(v.Y), (int)Math.Floor(v.Z), 0);
                double best = double.MaxValue;
                for (int dx = -1; dx <= 1; dx++)
                    for (int dy = -1; dy <= 1; dy++)
                        for (int dz = -1; dz <= 1; dz++)
                        {
                            BlockPos c = at.AddCopy(dx, dy, dz);
                            bool opened;
                            double d = Math.Abs(dx) + Math.Abs(dy) + Math.Abs(dz);
                            if (d < best && IsDoor(c, out opened)) { best = d; door = c; was = opened; }
                        }
                if (door == null) throw new TaskFail("no door or gate at " + P(at));
            }
            else
            {
                int r = Math.Max(1, Math.Min(16, (int?)o["r"] ?? 8));
                BlockPos me = bot.ServerPos.AsBlockPos;
                double best = double.MaxValue;
                for (int dx = -r; dx <= r; dx++)
                    for (int dy = -3; dy <= 3; dy++)
                        for (int dz = -r; dz <= r; dz++)
                        {
                            BlockPos c = me.AddCopy(dx, dy, dz);
                            bool opened;
                            double d = dx * dx + dy * dy + dz * dz;
                            if (d < best && IsDoor(c, out opened) && opened != open) { best = d; door = c; was = opened; }
                        }
                if (door == null) throw new TaskFail("no " + (open ? "shut" : "open") + " door or gate within " + r + " m");
            }
            string code = sapi.World.BlockAccessor.GetBlock(door).Code.Path;
            if (was == open)
            {
                job.Status = (open ? "already open: " : "already shut: ") + code + " at " + P(door);
                yield break;
            }
            // A pen's gate opens by hand too (a farmer's own, 21.10, e435) — not with gates=false.
            if (DoorForbidden(door, false, open && PenGatesKeptShut())) throw new TaskFail("I may not use the " + code + " at " + P(door) + " (a lock, a claim, or a pen gate kept shut by gates=false)");
            // Up to the cell before it on the bot's side: the door's own cell is in a fence line, the path search finds no
            // way into it (sandbox 18.10: «no path» to a gate 8 m off)
            BlockPos sa, sb;
            if (EyeAt(bot.ServerPos.XYZ).DistanceTo(new Vec3d(door.X + 0.5, door.Y + 0.5, door.Z + 0.5)) > 3.5 && DoorSides(door, out sa, out sb))
            {
                Vec3d me = bot.ServerPos.XYZ;
                foreach (object step in ReachFor(me.DistanceTo(Center(sa)) <= me.DistanceTo(Center(sb)) ? sa : sb)) yield return step;
            }
            foreach (object step in ReachFor(door)) yield return step;
            if (!open && InColumn(bot.ServerPos.XYZ, door))
            {
                // standing in the doorway: a step out first, or the gate shuts on the bot
                BlockPos a, b;
                if (DoorSides(door, out a, out b))
                {
                    BlockPos side = bot.ServerPos.XYZ.DistanceTo(Center(a)) <= bot.ServerPos.XYZ.DistanceTo(Center(b)) ? a : b;
                    bool[] ok = { false };
                    foreach (object step in StepTo(Center(side), 0.4, 3, ok)) yield return step;
                }
                if (InColumn(bot.ServerPos.XYZ, door)) throw new TaskFail("I stand in the doorway of the " + code + " at " + P(door) + " and cannot step out of it");
            }
            FaceTowards(Center(door));
            PlayAnim("interactstatic");
            yield return 0.4;
            StopAnim("interactstatic");
            SetDoor(door, open);
            bool now;
            IsDoor(door, out now);
            if (now != open) throw new TaskFail("the " + code + " at " + P(door) + " did not " + (open ? "open" : "shut"));
            job.Status = (open ? "opened the " : "shut the ") + sapi.World.BlockAccessor.GetBlock(door).Code.Path + " at " + P(door);
        }

        bool Free(BlockPos p)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Cuboidf[] boxes = ba.GetBlock(p).GetCollisionBoxes(ba, p);
            return boxes == null || boxes.Length == 0;
        }

        /// <summary>
        /// A cell one stands in: empty with firm ground below, or with only something low in it (a layer of snow, a carpet,
        /// a bottom slab: boxes up to half a block), stood on top of; room for the body above in both cases. In winter the
        /// snow lies in the cell over the ground, and the cell counted as taken: no gate, no spot by a tree was any good
        /// (Аве, 10.10: «no path» past the yard's gate with snowlayer-3 behind it).
        /// </summary>
        bool Standable(BlockPos p)
        {
            if (!Free(p.UpCopy())) return false;
            // Over a low floor (a layer of snow) one stands in the snow's own cell, not in the one above it: taken for the
            // side of a gate, that cell sent the bot to a point 0,9 above where it could stand (Аве at the mill's yard
            // gate, 10.10 20:23: «stuck on the way …, 0.88 m left», twice).
            if (Free(p)) return !Free(p.DownCopy()) && LowFloorTop(p.DownCopy()) < 0 && StepOnto(p.DownCopy());
            double top = LowFloorTop(p);
            return top >= 0 && StepOnto(p) && (top + 1.85 <= 2.0 || Free(p.UpCopy(2)));
        }

        /// <summary>
        /// A block one steps up onto and stands on: the game's canStep (a fence, a gate, a trough, a fire are not — the
        /// game's search and the body's physics both refuse them) and no taller than a block. 13.11 «Проба»: on top of the
        /// garden's wattle fence (1.5 high) read as a floor, Марфа's own way on foot went over the fence, «caught on the way»
        /// at the fence fifteen times an order, the beds never reached.
        /// </summary>
        bool StepOnto(BlockPos p)
        {
            Block b = sapi.World.BlockAccessor.GetBlock(p);
            if (b == null || !b.CanStep) return false;
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Cuboidf[] boxes = b.GetCollisionBoxes(ba, p);
            if (boxes != null) foreach (Cuboidf c in boxes) if (c != null && c.Y2 > 1.01f) return false;
            return true;
        }

        /// <summary>The height of what lies in the cell when it is all low (half a block or less), else -1.</summary>
        double LowFloorTop(BlockPos p)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Cuboidf[] boxes = ba.GetBlock(p).GetCollisionBoxes(ba, p);
            if (boxes == null || boxes.Length == 0) return 0;
            double top = 0;
            foreach (Cuboidf c in boxes)
            {
                if (c == null) continue;
                if (c.Y2 > 0.5f) return -1;
                top = Math.Max(top, c.Y2);
            }
            return top;
        }

        /// <summary>The two cells on either side of a door one passes through (north-south or east-west).</summary>
        bool DoorSides(BlockPos door, out BlockPos a, out BlockPos b)
        {
            BlockFacing[][] axes = { new[] { BlockFacing.NORTH, BlockFacing.SOUTH }, new[] { BlockFacing.EAST, BlockFacing.WEST } };
            foreach (BlockFacing[] ax in axes)
            {
                BlockPos x = door.AddCopy(ax[0]), y = door.AddCopy(ax[1]);
                if (!Standable(x) && Standable(x.DownCopy())) x = x.DownCopy();
                if (!Standable(y) && Standable(y.DownCopy())) y = y.DownCopy();
                // A drift on the doorstep is no wall: shovelled off on the way through (ThroughDoor, ClearSnowAt).
                if ((Standable(x) || Drifted(x)) && (Standable(y) || Drifted(y)))
                {
                    a = x;
                    b = y;
                    return true;
                }
            }
            a = b = null;
            return false;
        }

        // The same search depth for checking a way and for walking it, so the two never disagree.
        const int PathDepth = 8000;

        PathfindSystem pathfinder;
        MethodInfo findWaypoints;

        /// <summary>Whether the game's pathfinder finds a way, without walking it (FindPathAsWaypoints returns a List: reflection).</summary>
        /// <summary>
        /// The cell a walker's feet are in, for the path search: standing on a slab or a carved floor, the feet are
        /// inside that block's cell, which the search takes for solid; then the cell above (as a player stands there).
        /// </summary>
        BlockPos FeetCell(Vec3d at)
        {
            var c = new BlockPos((int)Math.Floor(at.X), (int)Math.Floor(at.Y + 0.01), (int)Math.Floor(at.Z), 0);
            // A low floor (snow, snow-covered grass, a carpet, a bottom slab: up to half a block) is where the game's search
            // keeps its node, standing on it; lifted to the cell above, the search started in the air and found nothing
            // (Аве on snow in the hens' yard, 10.10). Only a taller block lifts the feet.
            if (!Free(c) && Free(c.UpCopy()) && LowFloorTop(c) < 0) c.Y++;
            return c;
        }

        // ---- the cost of path searches ----
        // The game's search runs on the server's main thread, and one that finds nothing goes through all its nodes: in a
        // maze of tunnels some 0.8 s for 8000. A walk to a place it cannot reach weighed up to 12 ladders and 8 doors, two
        // or more searches each, all in one tick: on the live server a village bot's goto froze it for 49 s (10.10, 10:41).
        // All bots together get SearchBudgetMs of searching in a second; the trials of ladders and doors stop when it is
        // spent, the main walk always gets its search.
        const double SearchBudgetMs = 500;
        const int TrialDepth = PathDepth;           // as deep as the walk itself: the budget, not the depth, keeps it short
        static readonly System.Diagnostics.Stopwatch searchClock = System.Diagnostics.Stopwatch.StartNew();
        static double searchWindowStart, searchSpentMs;

        static bool SearchBudgetLeft
        {
            get
            {
                double now = searchClock.Elapsed.TotalMilliseconds;
                if (now - searchWindowStart > 1000)
                {
                    searchWindowStart = now;
                    searchSpentMs = 0;
                }
                return searchSpentMs < SearchBudgetMs;
            }
        }

        // Searches that found nothing, a moment ago: a walk asks the same question several times over (is there a way,
        // which door is on it, the way itself), and one that fails goes through all its nodes each time (10.10, 11:00:
        // Аве's goto out of the cellar, 2.4 s in one tick). Key -> when it failed.
        readonly Dictionary<string, double> failedSearches = new Dictionary<string, double>();
        const double FailedSearchMemoryMs = 5000;

        /// <summary>The game's search (FindPathAsWaypoints), timed; a long one is logged with where it went.</summary>
        object Search(BlockPos start, BlockPos end, Cuboidf box, int depth, int tolerance)
        {
            bool left = SearchBudgetLeft;           // opens a new second if due
            TickWatch.Where("the game's search");
            double t0 = searchClock.Elapsed.TotalMilliseconds;
            string key = start.X + "," + start.Y + "," + start.Z + ">" + end.X + "," + end.Y + "," + end.Z + "/" + depth + "/" + tolerance
                + "/" + Math.Round(box.XSize, 2);
            double when;
            if (failedSearches.TryGetValue(key, out when) && t0 - when < FailedSearchMemoryMs) return null;
            object res = null;
            bool hot = HotForSearch(start, end);   // fires and burning kilns: walls to the search (Costs.cs)
            try
            {
                // As a land creature: a step costs by the ground's walking speed (roads cheaper, bushes dearer; Costs.cs).
                // Water on the straight line: a short search on land first, then water free (Swim.cs; 25.10 eng-voda).
                EnumAICreatureType kind = EnumAICreatureType.LandCreature;
                if (LineCrossesWater(start, end))
                {
                    res = findWaypoints.Invoke(pathfinder, new object[] { start, end, -1f, 4, 1.1f, box, Math.Min(depth, LandFirstDepth), tolerance, kind });
                    if (res == null) kind = EnumAICreatureType.SeaCreature;
                }
                if (res == null) res = findWaypoints.Invoke(pathfinder, new object[] { start, end, -1f, 4, 1.1f, box, depth, tolerance, kind });
                // Through a pen's shut gate (its kind was made empty for the others of it, Paths.cs): again with that kind a wall.
                if (res != null && WayThroughShutGate(res, new Vec3d(start.X + 0.5, start.Y, start.Z + 0.5)) && WallMixedGates())
                    res = findWaypoints.Invoke(pathfinder, new object[] { start, end, -1f, 4, 1.1f, box, depth, tolerance, kind });
                // None from here: from the far end (a search of its own allowance: the one from here, over open ground,
                // takes most of the second's; up to twice the budget then).
                if (res == null && depth >= PathDepth && Math.Abs(start.X - end.X) + Math.Abs(start.Z - end.Z) > 24
                    && searchSpentMs + (searchClock.Elapsed.TotalMilliseconds - t0) < 2 * SearchBudgetMs)
                    res = SearchBack(start, end, box, BackDepth, tolerance, kind);
                if (res != null) KindWas(end, kind);
                return res;
            }
            finally
            {
                if (hot) HotPutBack();
                double ms = searchClock.Elapsed.TotalMilliseconds - t0;
                searchSpentMs += ms;
                if (ms > 500) Log("a path search took " + (int)ms + " ms: " + P(start) + " -> " + P(end) + ", depth " + depth);
                if (res == null)
                {
                    if (failedSearches.Count > 200) failedSearches.Clear();
                    failedSearches[key] = searchClock.Elapsed.TotalMilliseconds;
                }
                else failedSearches.Remove(key);
            }
        }

        /// <summary>
        /// The way searched from the far end and turned round for the walk (13.10 Аве from an open meadow to her yard among
        /// fences and pens: the search spread over the meadow and gave up at its 8000 cells, while out of the yard the same
        /// way was found at once: there the search starts narrow). None when it climbs more than a step anywhere (a drop
        /// on the way there is no way back up) or steps into a gate that may not be opened.
        /// </summary>
        const int BackDepth = PathDepth;

        object SearchBack(BlockPos start, BlockPos end, Cuboidf box, int depth, int tolerance, EnumAICreatureType kind = EnumAICreatureType.LandCreature)
        {
            // First with the kinds of gate that a pen shut by animals shares as walls (narrow: the pens stay out of the
            // search), then, when there are such and that found nothing, with them empty but no way through a pen's gate.
            bool mixed = SetMixedGates(true);
            for (int pass = 0; pass < (mixed ? 2 : 1); pass++)
            {
                if (pass == 1) SetMixedGates(false);
                var back = findWaypoints.Invoke(pathfinder, new object[] { end, start, -1f, 4, 1.1f, box, depth, 1, kind }) as System.Collections.IList;
                if (back == null || back.Count == 0) continue;
                var pts = new List<Vec3d>();
                for (int i = back.Count - 1; i >= 0; i--)
                {
                    var w = back[i] as Vec3d;
                    if (w != null) pts.Add(w);
                }
                if (tolerance == 0) pts.Add(new Vec3d(end.X + 0.5, end.Y, end.Z + 0.5));
                bool climbs = false;
                for (int i = 1; i < pts.Count && !climbs; i++) climbs = pts[i].Y - pts[i - 1].Y > 1.2;
                if (climbs || WayThroughShutGate(pts)) continue;
                return pts;
            }
            return null;
        }

        bool PathExists(Vec3d from, Vec3d to, int tolerance) => PathExists(from, to, tolerance, PathDepth);

        bool PathExists(Vec3d from, Vec3d to, int tolerance, int depth)
        {
            if (pathfinder == null) pathfinder = sapi.ModLoader.GetModSystem<PathfindSystem>();
            if (findWaypoints == null)
            {
                findWaypoints = typeof(PathfindSystem).GetMethod("FindPathAsWaypoints", new[] { typeof(BlockPos), typeof(BlockPos), typeof(float),
                    typeof(int), typeof(float), typeof(Cuboidf), typeof(int), typeof(int), typeof(EnumAICreatureType) });
            }
            if (pathfinder == null || findWaypoints == null) return true;      // cannot tell: just try walking
            var end = new BlockPos((int)Math.Floor(to.X), (int)Math.Floor(to.Y + 0.01), (int)Math.Floor(to.Z), 0);
            // Doors are empty doorways to the search, or walls when the bot may not use them (Paths.cs, DoorsForSearch);
            // the feet cell is taken with them so (in a doorway the leaf no longer lifts it).
            List<BEBehaviorDoor> shut = DoorsForSearch(from, to);
            object res;
            try
            {
                res = Search(FeetCell(from), end, bot.CollisionBox, depth, tolerance);
            }
            finally
            {
                PutBackDoors(shut);
            }
            return res != null;
        }

        /// <summary>
        /// A shut door the pathfinder's way goes through: a thin door (the new doors of 1.22) does not stop the
        /// pathfinder even when shut, while it stops the bot. before/after are its sides, the bot's first.
        /// </summary>
        bool DoorOnPath(Vec3d from, Vec3d to, int tolerance, out BlockPos door, out BlockPos before, out BlockPos after)
        {
            door = before = after = null;
            if (findWaypoints == null) PathExists(from, to, tolerance);         // sets up the pathfinder method
            if (pathfinder == null || findWaypoints == null) return false;
            // Standing in the doorway of a shut door (pressed against its leaf): the search would start on top of the
            // leaf (FeetCell lifts the feet out of its box) and its way says nothing. Out to the side the goal is
            // reached from; ThroughDoor opens the door right from the doorway.
            var here = new BlockPos((int)Math.Floor(from.X), (int)Math.Floor(from.Y + 0.01), (int)Math.Floor(from.Z), 0);
            bool hereOpened;
            BlockPos ha, hb;
            if (IsDoor(here, out hereOpened) && !hereOpened && !DoorForbidden(here) && DoorSides(here, out ha, out hb))
            {
                // The pathfinder takes a thin shut door for open, so "a way from there" says little: the right side
                // is the one whose way to the goal does not lead back through this door.
                bool fromA = OnFrom(Center(ha), to, tolerance) && !WayCrosses(Center(ha), to, tolerance, here);
                bool fromB = OnFrom(Center(hb), to, tolerance) && !WayCrosses(Center(hb), to, tolerance, here);
                bool aOut = fromA != fromB ? fromA : Center(ha).DistanceTo(to) < Center(hb).DistanceTo(to);
                door = here;
                before = aOut ? hb : ha;
                after = aOut ? ha : hb;
                return true;
            }
            var end = new BlockPos((int)Math.Floor(to.X), (int)Math.Floor(to.Y + 0.01), (int)Math.Floor(to.Z), 0);
            // A list of Vec3d; the mod compiler cannot take the generic List from the API, so it is read as IList.
            List<BEBehaviorDoor> shut = DoorsForSearch(from, to);
            System.Collections.IList way;
            try
            {
                way = Search(FeetCell(from), end, bot.CollisionBox, PathDepth, tolerance) as System.Collections.IList;
            }
            finally
            {
                PutBackDoors(shut);
            }
            if (way == null) return false;
            var pts = new List<Vec3d> { from };
            foreach (object o in way)
            {
                var w = o as Vec3d;
                if (w != null) pts.Add(w);
            }
            for (int i = 1; i < pts.Count; i++)
            {
                Vec3d prev = pts[i - 1], w = pts[i];
                // The waypoint itself and the cells halfway from the previous one (a door between two waypoints).
                for (int k = 1; k <= 2; k++)
                {
                    double f = k / 2.0;
                    var c = new BlockPos((int)Math.Floor(prev.X + (w.X - prev.X) * f), (int)Math.Floor(prev.Y + (w.Y - prev.Y) * f + 0.01),
                        (int)Math.Floor(prev.Z + (w.Z - prev.Z) * f), 0);
                    bool opened;
                    // Over a ford the way runs on the water's top: a gate standing in the water is the cell under it (Paths.cs
                    // GatesSteppable; 13.11 «Проба», the garden's gate in the pond).
                    if (!IsDoor(c, out opened) && Free(c) && SwimWater(c.DownCopy()) && IsDoor(c.DownCopy(), out opened)) c = c.DownCopy();
                    // An open door set turned a quarter stands across the doorway with its leaf: a door ahead too, shut to pass
                    // (ThroughDoor, PassShut).
                    if (!IsDoor(c, out opened) || (opened && !PassShut(c)) || DoorForbidden(c)) continue;
                    BlockPos a, b;
                    if (!DoorSides(c, out a, out b)) continue;
                    // The near side is the one the way comes from (the way may lead away from the goal to get round
                    // a house). In the doorway itself the bot may be past the middle of the cell and still on the
                    // near side of the leaf: then the far side is the one the way goes on to.
                    bool aAfter;
                    if (!InColumn(prev, c)) aAfter = Center(a).DistanceTo(prev) > Center(b).DistanceTo(prev);
                    else
                    {
                        // In the doorway itself: the far side is where the way goes on, and the leaf decides whether
                        // the way crosses it at all (it may lead off on the bot's own side of it).
                        Vec3d on = to;
                        for (int j = i; j < pts.Count; j++)
                        {
                            if (!InColumn(pts[j], c))
                            {
                                on = pts[j];
                                break;
                            }
                        }
                        aAfter = Center(a).DistanceTo(on) < Center(b).DistanceTo(on);
                        int leafSide = SideOfLeaf(c, prev, a, b);
                        if (leafSide != 0 && (leafSide == 1) == aAfter) continue;    // no leaf between the bot and where it goes
                    }
                    door = c;
                    before = aAfter ? b : a;
                    after = aAfter ? a : b;
                    return true;
                }
            }
            return false;
        }

        /// <summary>Whether the pathfinder's way from one point to another goes through the cell of `door`.</summary>
        bool WayCrosses(Vec3d from, Vec3d to, int tolerance, BlockPos door)
        {
            if (from.DistanceTo(to) < 1.6) return false;
            var end = new BlockPos((int)Math.Floor(to.X), (int)Math.Floor(to.Y + 0.01), (int)Math.Floor(to.Z), 0);
            List<BEBehaviorDoor> shut = DoorsForSearch(from, to);
            System.Collections.IList way;
            try
            {
                way = Search(FeetCell(from), end, bot.CollisionBox, PathDepth, Math.Max(1, tolerance)) as System.Collections.IList;
            }
            finally
            {
                PutBackDoors(shut);
            }
            if (way == null) return false;
            Vec3d prev = from;
            foreach (object o in way)
            {
                var w = o as Vec3d;
                if (w == null) continue;
                for (int k = 1; k <= 2; k++)
                {
                    double f = k / 2.0;
                    if ((int)Math.Floor(prev.X + (w.X - prev.X) * f) == door.X && (int)Math.Floor(prev.Z + (w.Z - prev.Z) * f) == door.Z
                        && Math.Abs(Math.Floor(prev.Y + (w.Y - prev.Y) * f + 0.01) - door.Y) <= 1) return true;
                }
                prev = w;
            }
            return false;
        }

        static Vec3d Center(BlockPos p) => new Vec3d(p.X + 0.5, p.Y, p.Z + 0.5);

        /// <summary>A point on a ford's floor (water over the feet, firm ground under) lifted to the water's top: the game's
        /// search walks water as a floor and never ends a way down in it (game-facts «Плавание и поиск пути»).</summary>
        Vec3d FordTop(Vec3d v)
        {
            var c = new BlockPos((int)Math.Floor(v.X), (int)Math.Floor(v.Y + 0.01), (int)Math.Floor(v.Z), 0);
            if (!SwimWater(c) || Free(c.DownCopy())) return v;
            int top = WaterTop(c.X, c.Y, c.Z);
            return top == NoFeet || top < c.Y ? v : new Vec3d(v.X, top + 1, v.Z);
        }

        static readonly AssetLocation SnowSound = new AssetLocation("game:sounds/block/snow");

        /// <summary>
        /// Snow (only that: a layer of snow or a drift — snow blocks — not snow-covered grass, a carpet or a slab, which are
        /// someone's or something's) in the cell at p and, a drift, the one over it, shovelled off from the top as a player
        /// clears a doorstep or a passage, where the bot may work. What lay loose on it comes down (Loose.cs). False when
        /// there is none or it may not (23.10: drifts at doors — before, only the layers).
        /// </summary>
        bool ClearSnowAt(BlockPos p)
        {
            if (p == null) return false;
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var cells = new List<BlockPos>();
            for (int y = 1; y >= 0; y--)
            {
                BlockPos q = p.UpCopy(y);
                Block b = ba.GetBlock(q, BlockLayersAccess.Solid);
                if (b == null || b.Code == null || b.BlockMaterial != EnumBlockMaterial.Snow || !Loose(b)) continue;
                if (y == 1 && !b.Code.Path.StartsWith("snowblock", StringComparison.Ordinal)) continue;       // a drift up to the head
                if (WorkBlocked(q, talkPartner) != null) return false;
                cells.Add(q);
            }
            if (cells.Count == 0 || cells[cells.Count - 1].Y != p.Y) return false;
            bool drift = false;
            foreach (BlockPos q in cells) if (ba.GetBlock(q, BlockLayersAccess.Solid).Code.Path.StartsWith("snowblock", StringComparison.Ordinal)) drift = true;
            FaceTowards(new Vec3d(p.X + 0.5, p.Y + 0.2, p.Z + 0.5));
            PlayAnim("breakhand");
            sapi.Event.RegisterCallback(dt => StopAnim("breakhand"), 500);
            foreach (BlockPos q in cells)
            {
                ba.SetBlock(0, q);
                ba.MarkBlockDirty(q);
                WakeLoose(q);
            }
            sapi.World.PlaySoundAt(SnowSound, p, 0, null);
            SettleSoon(p);
            Progress("cleared the " + (drift ? "drift" : "snow") + " at " + P(p) + " to get through");
            return true;
        }

        /// <summary>
        /// Debug (debugcoll x y z): where in a cell the bot's body touches something, at the spots the game's search tries
        /// it (0.3 to 0.7 of the cell each way, Paths.cs), with the doors as the search sees them.
        /// </summary>
        string DebugColl(JObject o)
        {
            NeedBot();
            var c = new BlockPos((int)Math.Floor((double)o["x"]), (int)Math.Floor((double)o["y"]), (int)Math.Floor((double)o["z"]), 0);
            var center = new Vec3d(c.X + 0.5, c.Y, c.Z + 0.5);
            List<BEBehaviorDoor> shut = DoorsForSearch(center, center);
            var sb = new System.Text.StringBuilder();
            int hits = 0;
            try
            {
                IBlockAccessor ba = sapi.World.BlockAccessor;
                Cuboidf box = bot.CollisionBox;
                for (int i = 0; i < 5; i++)
                {
                    for (int k = 0; k < 5; k++)
                    {
                        double ox = 0.3 + 0.1 * i, oz = 0.3 + 0.1 * k;
                        double x1 = c.X + ox + box.X1, x2 = c.X + ox + box.X2, y1 = c.Y + box.Y1, y2 = c.Y + box.Y2, z1 = c.Z + oz + box.Z1, z2 = c.Z + oz + box.Z2;
                        for (int bx = (int)Math.Floor(x1) - 1; bx <= (int)Math.Floor(x2) + 1; bx++)
                        {
                            for (int by = (int)Math.Floor(y1) - 1; by <= (int)Math.Floor(y2) + 1; by++)
                            {
                                for (int bz = (int)Math.Floor(z1) - 1; bz <= (int)Math.Floor(z2) + 1; bz++)
                                {
                                    var bp = new BlockPos(bx, by, bz, 0);
                                    Block b = ba.GetBlock(bp);
                                    Cuboidf[] bb = b.GetCollisionBoxes(ba, bp);
                                    if (bb == null) continue;
                                    foreach (Cuboidf q in bb)
                                    {
                                        if (q == null || !(bx + q.X2 > x1 && bx + q.X1 < x2 && by + q.Y2 > y1 && by + q.Y1 < y2 && bz + q.Z2 > z1 && bz + q.Z1 < z2)) continue;
                                        if (++hits <= 12)
                                        {
                                            sb.Append("\n  at ").Append(N(ox)).Append(',').Append(N(oz)).Append(": ").Append(b.Code.ToShortString()).Append(" at ").Append(P(bp))
                                              .Append(" box x ").Append(N(q.X1)).Append('-').Append(N(q.X2)).Append(" y ").Append(N(q.Y1)).Append('-').Append(N(q.Y2))
                                              .Append(" z ").Append(N(q.Z1)).Append('-').Append(N(q.Z2));
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }
            finally
            {
                PutBackDoors(shut);
            }
            return "cell " + P(c) + " (" + shut.Count + " doors changed for the search, fields " + (doorBoxesClosedField != null) + "): "
                + (hits == 0 ? "free at every spot" : hits + " touches" + sb);
        }

        /// <summary>
        /// Standing in a doorway: on which side of the shut leaf is one? 1 = a's side, 2 = b's side, 0 = cannot tell.
        /// The leaf is the thin box of the door block; whoever is in the cell is on one side of it, wherever the way goes.
        /// </summary>
        int SideOfLeaf(BlockPos door, Vec3d pos, BlockPos a, BlockPos b)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Cuboidf[] boxes = ba.GetBlock(door).GetCollisionBoxes(ba, door);
            if (boxes == null || boxes.Length == 0) return 0;
            Cuboidf leaf = boxes[0];
            bool alongZ = a.X == b.X;                                   // a and b north and south of the door
            double mid = alongZ ? door.Z + (leaf.Z1 + leaf.Z2) / 2 : door.X + (leaf.X1 + leaf.X2) / 2;
            double me = alongZ ? pos.Z : pos.X;
            double aCoord = alongZ ? a.Z : a.X;
            bool aBelow = aCoord < (alongZ ? door.Z : door.X);
            if (Math.Abs(me - mid) < 0.05) return 0;
            return (me < mid) == aBelow ? 1 : 2;
        }

        static bool InColumn(Vec3d v, BlockPos c) => (int)Math.Floor(v.X) == c.X && (int)Math.Floor(v.Z) == c.Z;

        // Standing next to the spot already counts: the pathfinder answers "no path" when start and goal coincide.
        bool Reachable(Vec3d from, Vec3d to) => from.DistanceTo(to) < 1.6 || PathExists(from, to, 0);

        /// <summary>Reachable, as a trial of a ladder or a door: a shallower search.</summary>
        bool ReachableTrial(Vec3d from, Vec3d to) => from.DistanceTo(to) < 1.6 || PathExists(from, to, 0, TrialDepth);

        /// <summary>Whether `side` is the bot's side of a door: a way there, or standing right at it (closer than the other side).</summary>
        bool NearSide(Vec3d start, Vec3d side, Vec3d other)
        {
            double ds = start.DistanceTo(side);
            if (ds < 1.6 && ds <= start.DistanceTo(other)) return true;
            return ds >= 1.6 && PathExists(start, FordTop(side), 0, TrialDepth);      // a doorstep in a ford: its water's top
        }

        /// <summary>A way on from the far side of a door to the goal (the goal right behind the door counts).</summary>
        bool OnFrom(Vec3d side, Vec3d target, int tolerance) => side.DistanceTo(target) < 1.6 || PathExists(side, target, Math.Max(1, tolerance), TrialDepth);

        /// <summary>The goal stands in a pen (closed ground with animals, Feeding.cs) the start is not in: its nearest shut gate
        /// with a way to its outer doorstep from the start; from — that doorstep, to — the one inside.</summary>
        bool PenGateTo(Vec3d start, Vec3d target, out BlockPos door, out BlockPos from, out BlockPos to)
        {
            door = from = to = null;
            Ground pen = GroundFrom(FeetCell(target), PenMaxCells);
            if (pen == null || pen.Cells.Count > PenSmallCells || pen.Has(FeetCell(start)) || pen.Has(FeetCell(start).DownCopy())) return false;
            AnimalsOn(pen);
            if (pen.Animals.Count == 0) return false;
            var gates = GatesOf(pen);
            gates.Sort((a, b) => Center(a).DistanceTo(start).CompareTo(Center(b).DistanceTo(start)));
            int tried = 0;
            foreach (BlockPos g in gates)
            {
                bool opened;
                BlockPos inside, outside;
                if (!IsDoor(g, out opened) || opened || DoorFailedLately(g) || DoorForbidden(g, false, false)) continue;
                if (!GateSides(g, pen, out inside, out outside)) continue;
                if (++tried > 4) break;
                if (!NearSide(start, Center(outside), Center(inside))) continue;
                door = g;
                from = outside;
                to = inside;
                return true;
            }
            return false;
        }

        /// <summary>A closed door between start and target with a way to it from start and a way on to target.</summary>
        bool FindDoorWay(Vec3d start, Vec3d target, int tolerance, out BlockPos door, out BlockPos from, out BlockPos to)
        {
            door = from = to = null;
            // The goal in a pen (the work is in it): through one of that pen's own gates, tried first — the searches for the
            // other doors (each a way into the pen that is not there) spent the budget before the pen's gate came up: live
            // 22.10 09:41 Аве's walk into the mouflons' pen behind the yard's gate found no door, and her own way on foot
            // pressed into the pen's fence (e435). A gate on the way to it (the yard's) is opened by ThroughDoor itself.
            if (!PenGatesKeptShut() && PenGateTo(start, target, out door, out from, out to)) return true;
            double dist = start.DistanceTo(target);
            var mid = new Vec3d((start.X + target.X) / 2, (start.Y + target.Y) / 2, (start.Z + target.Z) / 2);
            int r = (int)Math.Min(32, Math.Max(12, dist / 2 + 10));
            var doors = new List<BlockPos>();
            var penGates = new List<BlockPos>();
            foreach (BlockPos p in FindBlocks(mid, r, 6, b => b is BlockBaseDoor || b.HasBehavior<BlockBehaviorDoor>(), 60))
            {
                bool opened;
                if (!IsDoor(p, out opened) || opened || DoorFailedLately(p)) continue;
                if (PenGateShut(p, false)) penGates.Add(p);
                else if (!DoorForbidden(p)) doors.Add(p);
            }
            doors.Sort((a, b) => (Center(a).DistanceTo(start) + Center(a).DistanceTo(target)).CompareTo(Center(b).DistanceTo(start) + Center(b).DistanceTo(target)));
            int tried = 0;
            foreach (BlockPos p in doors)
            {
                if (++tried > 8 || !SearchBudgetLeft) break;
                BlockPos a, b;
                if (!DoorSides(p, out a, out b)) continue;
                // Both legs must stay on their respective sides of this door.
                // Otherwise an unrelated house looks like a route: enter it,
                // then immediately come back out through the same closed leaf.
                // And not into a room or a fold whose one door is this one, neither the start nor the goal in it (WayOnPast).
                if (NearSide(start, Center(a), Center(b)) && OnFrom(Center(b), target, tolerance)
                    && !WayCrosses(start, Center(a), 0, p) && !WayCrosses(Center(b), target, tolerance, p) && WayOnPast(b, start, target))
                {
                    door = p; from = a; to = b;
                    return true;
                }
                if (NearSide(start, Center(b), Center(a)) && OnFrom(Center(a), target, tolerance)
                    && !WayCrosses(start, Center(b), 0, p) && !WayCrosses(Center(a), target, tolerance, p) && WayOnPast(a, start, target))
                {
                    door = p; from = b; to = a;
                    return true;
                }
            }
            // No other door will do: the way is through a pen's gate (the work is in the pen). Through it as a farmer goes in —
            // opened, through, shut at once behind, any animal that slips out back on the rope (ThroughDoor, Rope.cs). 21.10
            // 23:00 Аве: «I did not open the woodenfencegate … shuts in sheep-mouflon-adult-female (pen gates stay shut)» on
            // her way to the pigs' trough, and asked the player whether she might; he: «аве должна самостоятельно уметь
            // открывать и закрывать калитку» (e435). With gates=false the failed walk says which one stayed shut (Feeding.cs).
            bool keepShut = PenGatesKeptShut();
            penGates.Sort((a, b) => (Center(a).DistanceTo(start) + Center(a).DistanceTo(target)).CompareTo(Center(b).DistanceTo(start) + Center(b).DistanceTo(target)));
            tried = 0;
            foreach (BlockPos p in penGates)
            {
                if (++tried > 6 || !SearchBudgetLeft) break;
                BlockPos a, b;
                if (!DoorSides(p, out a, out b)) continue;
                bool ab = NearSide(start, Center(a), Center(b)) && OnFrom(Center(b), target, tolerance);
                bool ba = !ab && NearSide(start, Center(b), Center(a)) && OnFrom(Center(a), target, tolerance);
                if (!ab && !ba) continue;
                if (!WayOnPast(ab ? b : a, start, target)) continue;
                if (keepShut)
                {
                    PenGateShut(p);
                    break;
                }
                if (ab && (WayCrosses(start, Center(a), 0, p) || WayCrosses(Center(b), target, tolerance, p))) continue;
                if (ba && (WayCrosses(start, Center(b), 0, p) || WayCrosses(Center(a), target, tolerance, p))) continue;
                door = p;
                from = ab ? a : b;
                to = ab ? b : a;
                return true;
            }
            return false;
        }

        /// <summary>
        /// A door or a gate (of a house, a room, a pen) is a way on to the goal into the room the goal is in, out of the one
        /// the walker is in, or across a room with another door to leave it by: the closed ground behind it (its far side
        /// `beyond`, Feeding.cs GroundFrom) holds the start or the goal, or has a second door (a double gate's two wings are
        /// one). A room or a fold with this one door is no way to anywhere else — whoever goes in comes back out the same
        /// door. 17.11 «Проба», Медная Гавань (e187): the pathfinder saw a way from inside the chicken pen (one gate, taken
        /// as an ordinary gate there: pathcheck gave it no «pen gate») and from inside the house next door to the top of a
        /// house wall it could not get onto either; Любомир's walk home went into the house, then through the pen's gate,
        /// failed there, and left him in the pen («я в загоне»). Ground that goes on past PenMaxCells is no room: on as before.
        /// </summary>
        bool WayOnPast(BlockPos beyond, Vec3d start, Vec3d target)
        {
            Ground fold = GroundFrom(beyond, PenMaxCells);
            if (fold == null) return true;
            // In it: in one of its columns, at any height from its floor up to its roof (a shelf, a loft up a ladder in
            // the room — not only the flooded floor). x and z only: a goal not snapped to a place to stand counts as well.
            var columns = new Dictionary<long, int[]>();
            foreach (BlockPos c in fold.List)
            {
                long k = ((long)c.X << 32) ^ (uint)c.Z;
                int[] span;
                if (columns.TryGetValue(k, out span)) { span[0] = Math.Min(span[0], c.Y); span[1] = Math.Max(span[1], c.Y); }
                else columns[k] = new[] { c.Y, c.Y };
            }
            IBlockAccessor ba = sapi.World.BlockAccessor;
            foreach (Vec3d v in new[] { start, target })
            {
                int x = (int)Math.Floor(v.X), y = (int)Math.Floor(v.Y + 0.01), z = (int)Math.Floor(v.Z);
                int[] span;
                if (!columns.TryGetValue(((long)x << 32) ^ (uint)z, out span) || y < span[0] - 1) continue;
                // up to the column's top (its roof; under the open sky the floor itself), a loft's floor in between too
                int roof = Math.Max(span[1], ba.GetRainMapHeightAt(x, z)) + 1;
                if (y <= roof) return true;
            }
            var openings = new List<BlockPos>();
            foreach (BlockPos g in GatesOf(fold))
            {
                bool wing = false;
                foreach (BlockPos o in openings) if (Math.Abs(o.X - g.X) + Math.Abs(o.Z - g.Z) <= 1 && Math.Abs(o.Y - g.Y) <= 1) wing = true;
                if (!wing) openings.Add(g);
            }
            return openings.Count >= 2;
        }

        /// <summary>A local diagnostic, not a verdict on a distant journey. Resolve ground only after loading.</summary>
        string PathCheckOrder(JObject o)
        {
            NeedBot();
            // Preserve explicit heights and entity targets. For x,z alone, obtain horizontal coordinates without
            // asking Classify about an unloaded column (which used to turn an unknown height into Y=1).
            bool ground = o["player"] == null && !(o["pos"] is JArray) && o["y"] == null;
            JObject horizontal = (JObject)o.DeepClone();
            if (ground) horizontal["y"] = bot.ServerPos.Y;
            Vec3d target = TargetOf(horizontal), start = bot.ServerPos.XYZ;
            double distance = HorizDist(start, target);
            if (distance > 64)
                return "path unknown: target x=" + target.X + " z=" + target.Z + "; distance=" + (int)distance
                    + "m exceeds this local diagnostic's 64m range. The distant route was NOT searched; this is NOT evidence of an obstruction."
                    + " Travel/scout in short stages (about 30m), or continue the assigned road's next section; read its saved progress."
                    + " Distant work orders remain allowed.";
            int x1 = (int)Math.Floor(Math.Min(start.X, target.X)) - 2, z1 = (int)Math.Floor(Math.Min(start.Z, target.Z)) - 2;
            int x2 = (int)Math.Floor(Math.Max(start.X, target.X)) + 2, z2 = (int)Math.Floor(Math.Max(start.Z, target.Z)) + 2;
            if (LoadArea(x1, z1, x2, z2) > 0)
                throw new TaskFail("path unknown: local area is not loaded; loading it now, ask again in a few seconds. No obstruction established.");
            if (ground)
            {
                int x = (int)Math.Floor(target.X), z = (int)Math.Floor(target.Z);
                int top = sapi.World.BlockAccessor.GetRainMapHeightAt(x, z);
                int cs = Vintagestory.API.Config.GlobalConstants.ChunkSize;
                if (top <= 0 || sapi.World.BlockAccessor.GetChunk((int)Math.Floor((double)x / cs), top / cs, (int)Math.Floor((double)z / cs)) == null)
                {
                    Keep((int)Math.Floor((double)x / cs), (int)Math.Floor((double)z / cs));
                    throw new TaskFail("path unknown: target ground is not loaded; loading it now, ask again in a few seconds. Height has not been determined.");
                }
                target = TargetOf(o);
                if (target.Y <= 1) return "path unknown: target ground height could not be determined. Inspect the local terrain; no obstruction established.";
            }
            if (!SearchBudgetLeft) return "path unknown: shared search budget is busy; retry later. No obstruction established.";
            return PathCheck(target);
        }

        /// <summary>For Claude: a bounded search result from loaded local terrain, plus nearby doors.</summary>
        string PathCheck(Vec3d target)
        {
            NeedBot();
            var sb = new System.Text.StringBuilder();
            Vec3d start = bot.ServerPos.XYZ;
            bool found = PathExists(start, target, 0);
            if (pathfinder == null || findWaypoints == null) return "path unknown: native pathfinder unavailable. No obstruction established.";
            sb.Append("from ").Append(P(start)).Append(" to ").Append(P(target)).Append(": path ").Append(found ? "yes" : "not_found");
            sb.Append(found ? "; local search found a route, walking has not been tested." : "; bounded local search found no route. This does NOT prove there is no passage; inspect the next section, doors and terrain.");
            double dist = start.DistanceTo(target);
            var mid = new Vec3d((start.X + target.X) / 2, (start.Y + target.Y) / 2, (start.Z + target.Z) / 2);
            int r = (int)Math.Min(32, Math.Max(12, dist / 2 + 10));
            foreach (BlockPos p in FindBlocks(mid, r, 6, b => b is BlockBaseDoor || b.HasBehavior<BlockBehaviorDoor>(), 60))
            {
                if (!SearchBudgetLeft) { sb.Append("\ndoor diagnostics incomplete: shared search budget spent"); break; }
                bool opened;
                bool isDoor = IsDoor(p, out opened);
                sb.Append("\ndoor ").Append(P(p)).Append(' ').Append(sapi.World.BlockAccessor.GetBlock(p).Code.ToShortString())
                  .Append(isDoor ? (opened ? " open" : " closed") : " (not a door part)");
                if (!isDoor) continue;
                string pen = PenGate(p);
                sb.Append(pen != null ? ", pen gate: " + pen : DoorForbidden(p) ? ", forbidden" : "");
                BlockPos a, b2;
                if (!DoorSides(p, out a, out b2)) { sb.Append(", no sides"); continue; }
                sb.Append(", sides ").Append(P(a)).Append(" / ").Append(P(b2));
                sb.Append(WayOnPast(a, start, target) && WayOnPast(b2, start, target)
                    ? "; a way on past it: yes" : "; a way on past it: no (a room or a fold with this one door, neither I nor the goal in it)");
                sb.Append("; reach a ").Append(Reachable(start, Center(a))).Append(", reach b ").Append(Reachable(start, Center(b2)));
                sb.Append("; a->target ").Append(PathExists(Center(a), target, 0)).Append(", b->target ").Append(PathExists(Center(b2), target, 0));
            }
            return sb.ToString();
        }

        // Doors the bot could not get through lately (position key -> until): not tried again for a while.
        readonly Dictionary<long, double> badDoors = new Dictionary<long, double>();

        bool DoorFailedLately(BlockPos p)
        {
            double until;
            return badDoors.TryGetValue(Key(p), out until) && Seconds < until;
        }

        static double HorizDist(Vec3d a, Vec3d b) => Math.Sqrt(Sq(a.X - b.X) + Sq(a.Z - b.Z));

        /// <summary>A few careful straight steps to a point; ok[0] says whether the bot got there.</summary>
        IEnumerable<object> StepTo(Vec3d to, double within, double maxSec, bool[] ok)
        {
            bool done = false, stuck = false;
            bot.wppathTraverser.WalkTowards(to, WalkSpeed * 0.7f, (float)within, () => done = true, () => stuck = true);
            double t0 = Seconds;
            try
            {
                while (!done && !stuck && HorizDist(bot.ServerPos.XYZ, to) > within && Seconds - t0 < maxSec) yield return null;
            }
            finally
            {
                if (bot != null) bot.wppathTraverser.Stop();
            }
            ok[0] = HorizDist(bot.ServerPos.XYZ, to) <= within + 0.15;
        }

        /// <summary>
        /// Where across the way through an open door (0..1 of its cell, from fc towards tc) the body passes clear of the
        /// open leaf: the middle when nothing stands there, else the nearest clear line. 17.10: a beehive kiln's door has a
        /// leaf a quarter block thick set off its edge (0.06–0.31 open); walking the cell's middle the shoulder met it
        /// («caught by the open door»), «could not get through the doorkiln-fire». A wooden door's thin leaf by the edge
        /// leaves the middle clear, as before.
        /// </summary>
        double DoorLane(BlockPos door, Vec3d fc, Vec3d tc, out bool alongX)
        {
            alongX = Math.Abs(tc.X - fc.X) >= Math.Abs(tc.Z - fc.Z);
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var cuts = new List<double[]>();
            foreach (BlockPos c in new[] { door, door.UpCopy() })
            {
                Cuboidf[] boxes = ba.GetBlock(c).GetCollisionBoxes(ba, c);
                if (boxes == null) continue;
                foreach (Cuboidf b in boxes) if (b != null) cuts.Add(alongX ? new double[] { b.Z1, b.Z2 } : new double[] { b.X1, b.X2 });
            }
            bool clear;
            return LaneAmong(cuts, out clear);
        }

        /// <summary>The line across a doorway (0..1 of its cell) the body passes clear of these cuts, the middle first; none: 0.5.</summary>
        double LaneAmong(List<double[]> cuts, out bool clear)
        {
            double half = Math.Max(0.3, (bot.CollisionBox == null ? 0.6 : bot.CollisionBox.XSize) / 2) + 0.02;
            for (double d = 0; d <= 0.5 - half + 1e-6; d += 0.02)
            {
                foreach (double m in new[] { 0.5 - d, 0.5 + d })
                {
                    clear = true;
                    foreach (double[] k in cuts)
                        if (k[0] < m + half && k[1] > m - half) { clear = false; break; }
                    if (clear) return m;
                }
            }
            clear = false;
            return 0.5;
        }

        /// <summary>
        /// A door set turned a quarter, its leaf along the way and not across it: set by one standing beside the wall line
        /// (the game turns a door to its setter, BEBehaviorDoor.getRotateYRad), its shut leaf lies by a jamb and the
        /// doorway is free, while open the leaf swings right across it. As a player does, through it shut (an open one shut
        /// first). 15.11 «Проба», Зарево's storehouse: door-crude 47819 111 61003 set by the elder in the west wall with
        /// rotateYRad 0 (the shut leaf by the south jamb, z 0.875–1; open, x 0–0.125 over the whole doorway). Путята and
        /// Забава opened it and pressed into the open leaf — «could not get through the door-crude» 9 times in 20 minutes,
        /// the baskets inside never reached (e143). A door with a clear lane open (every door set right) is opened as ever.
        /// </summary>
        bool PassShut(BlockPos door, Vec3d fc, Vec3d tc)
        {
            BEBehaviorDoor dh = DoorBehavior(door);
            if (dh == null) return false;
            if (doorBoxesClosedField == null)
            {
                doorBoxesClosedField = typeof(BEBehaviorDoor).GetField("boxesClosed", BindingFlags.NonPublic | BindingFlags.Instance);
                doorBoxesOpenedField = typeof(BEBehaviorDoor).GetField("boxesOpened", BindingFlags.NonPublic | BindingFlags.Instance);
            }
            if (doorBoxesClosedField == null || doorBoxesOpenedField == null) return false;
            Cuboidf[][] kept;
            // In a search the boxes are emptied for a while (DoorsForSearch): the door's own are kept aside then.
            Cuboidf[] shutBoxes = doorBoxesKept.TryGetValue(dh, out kept) ? kept[0] : (Cuboidf[])doorBoxesClosedField.GetValue(dh);
            Cuboidf[] openBoxes = kept != null ? kept[1] : (Cuboidf[])doorBoxesOpenedField.GetValue(dh);
            if (shutBoxes == null || openBoxes == null || shutBoxes.Length == 0) return false;
            bool alongX = Math.Abs(tc.X - fc.X) >= Math.Abs(tc.Z - fc.Z);
            bool clearShut, clearOpen;
            LaneAmong(DoorCuts(shutBoxes, alongX), out clearShut);
            LaneAmong(DoorCuts(openBoxes, alongX), out clearOpen);
            return clearShut && !clearOpen;
        }

        /// <summary>The same, the way through it from one of its sides to the other.</summary>
        bool PassShut(BlockPos door)
        {
            BlockPos a, b;
            return DoorBehavior(door) != null && DoorSides(door, out a, out b) && PassShut(door, Center(a), Center(b));
        }

        static List<double[]> DoorCuts(Cuboidf[] boxes, bool alongX)
        {
            var cuts = new List<double[]>();
            foreach (Cuboidf b in boxes) if (b != null) cuts.Add(alongX ? new double[] { b.Z1, b.Z2 } : new double[] { b.X1, b.X2 });
            return cuts;
        }

        /// <summary>
        /// Whether the body (its width, feet and head) goes straight from a to b, level, touching nothing: the corners of its
        /// box looked at every 0.1 of the way against the collision boxes of the cells they are in.
        /// </summary>
        bool BodyPassesStraight(Vec3d a, Vec3d b)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            double half = Math.Max(0.3, (bot.CollisionBox == null ? 0.6 : bot.CollisionBox.XSize) / 2);
            double len = HorizDist(a, b);
            int n = Math.Max(1, (int)Math.Ceiling(len / 0.1));
            double feet = Math.Floor(a.Y + 0.01) + 0.05;
            for (int i = 0; i <= n; i++)
            {
                double x = a.X + (b.X - a.X) * i / n, z = a.Z + (b.Z - a.Z) * i / n;
                foreach (double cx in new[] { x - half, x + half })
                {
                    foreach (double cz in new[] { z - half, z + half })
                    {
                        foreach (double y in new[] { feet + 0.5, feet + 1.4 })
                        {
                            var c = new BlockPos((int)Math.Floor(cx), (int)Math.Floor(y), (int)Math.Floor(cz), 0);
                            Cuboidf[] boxes = ba.GetBlock(c).GetCollisionBoxes(ba, c);
                            if (boxes == null) continue;
                            double lx = cx - c.X, ly = y - c.Y, lz = cz - c.Z;
                            foreach (Cuboidf k in boxes)
                                if (k != null && lx > k.X1 && lx < k.X2 && lz > k.Z1 && lz < k.Z2 && ly > k.Y1 && ly < k.Y2) return false;
                        }
                    }
                }
            }
            return true;
        }

        static Vec3d InLane(Vec3d v, BlockPos door, double lane, bool alongX)
        {
            var w = v.Clone();
            if (alongX) w.Z = door.Z + lane;
            else w.X = door.X + lane;
            return w;
        }

        /// <summary>
        /// One step of a doorway: straight, or with a jump when the point is a block higher, as a player steps up. 17.10: the
        /// beehive kiln's floor not yet laid, its inside stood a block below the door's sill; Аве stepped down into the kiln,
        /// and back out the straight step met the sill («could not get through the doorkiln-fire»), locked in till the
        /// overseer moved her out. The bots go into a kiln to stack its wood and wares .
        /// </summary>
        IEnumerable<object> StepAcross(Vec3d to, double within, bool[] ok)
        {
            if (to.Y - bot.ServerPos.Y > 0.55)
            {
                foreach (object s in StepUpTo(to, ok)) yield return s;
                if (ok[0]) ok[0] = HorizDist(bot.ServerPos.XYZ, to) <= Math.Max(within, 0.45) + 0.15;
                if (ok[0] || bot.ServerPos.Y < to.Y - 0.5) yield break;
            }
            foreach (object s in StepTo(to, within, 3, ok)) yield return s;
        }

        /// <summary>
        /// Up to the door, exactly in front of the middle of the doorway (doorposts and a chest beside a door
        /// catch a sloppy approach), open it, through the middle, close it behind. A door it cannot pass is
        /// left alone for two minutes.
        /// </summary>
        IEnumerable<object> ThroughDoor(BlockPos door, BlockPos from, BlockPos to, int depth = 0)
            => HoldingDoors(DoorNest(ThroughDoorSteps(door, from, to, depth)));     // the door it opens is debt if the passage breaks off (DoorDebt.cs)

        int doorNest;

        /// <summary>
        /// Doors inside doors, at most four deep: a passage walks up to its door (WalkPlain), a walk takes a shut door ahead
        /// (ThroughDoor) — two doors that each lead to the other's walk, or one taken anew, nested with no tick between till
        /// the stack ran out (15.11 15:44 «Проба», Ульяна, StackOverflowException). Past four: a fail, as a stuck door.
        /// </summary>
        IEnumerable<object> DoorNest(IEnumerable<object> steps)
        {
            if (doorNest >= 4) throw new TaskFail("doors within doors (" + doorNest + " deep): the way round the door ahead is not found, a route of points or another way in");
            doorNest++;
            try
            {
                foreach (object s in steps) yield return s;
            }
            finally
            {
                doorNest--;
            }
        }

        IEnumerable<object> ThroughDoorSteps(BlockPos door, BlockPos from, BlockPos to, int depth)
        {
            // A beast on a doorstep of it: through the other wing of a double gate when its doorsteps are clear (Rope.cs).
            BlockPos w2, wf, wt;
            if (AnimalsAt(Center(to), 0.9).Length + AnimalsAt(Center(from), 0.9).Length > 0 && !InColumn(bot.ServerPos.XYZ, door)
                && OtherWing(door, from, to, out w2, out wf, out wt) && AnimalsAt(Center(wt), 0.9).Length + AnimalsAt(Center(wf), 0.9).Length == 0)
            {
                door = w2;
                from = wf;
                to = wt;
            }
            Block db = sapi.World.BlockAccessor.GetBlock(door);
            // Not in through the gate of a pen a beast not to go near is in (angry, or it struck a resident lately: Beasts.cs) — on
            // the way across it, or to work in it (e186).
            if (!BeastsMeant)
            {
                Ground beyond = PenAt(to);
                if (beyond != null && !beyond.Has(FeetCell(bot.ServerPos.XYZ)))
                {
                    Entity beast = FierceOn(beyond);
                    if (beast != null)
                    {
                        NoteDanger(beast, "in the pen");
                        throw new TaskFail("I did not go in through the " + db.Code.ToShortString() + " at " + P(door) + ": in the pen "
                            + BeastWords(beast) + " — I keep out of it: feed over the fence from outside, wait, or do other work", "hazard");
                    }
                }
            }
            Progress("going through the " + db.Code.ToShortString() + " at " + P(door));
            var dc = new Vec3d(door.X + 0.5, door.Y + 0.5, door.Z + 0.5);
            Vec3d fc = Center(from), tc = Center(to), mid = new Vec3d(door.X + 0.5, door.Y, door.Z + 0.5);
            // A thin shut door on the way to this one (out of a shed to the gate across the yard): through that one first.
            // Already in the doorway (pressed against the shut leaf): open it from here and step out to the far side.
            bool inside = InColumn(bot.ServerPos.XYZ, door);
            var ok = new bool[1];
            if (!inside)
            {
                // Only on a real walk to it, and not the other wing of this same double door.
                BlockPos d2, f2, t2;
                if (depth == 0 && HorizDist(bot.ServerPos.XYZ, fc) > 1.6 && DoorOnPath(bot.ServerPos.XYZ, fc, 0, out d2, out f2, out t2)
                    && !d2.Equals(door) && Math.Abs(d2.X - door.X) + Math.Abs(d2.Z - door.Z) > 1)
                {
                    foreach (object s in ThroughDoor(d2, f2, t2, 1)) yield return s;
                }
                // Lined up in front of the doorway first, when the straight way to its side brushes something, as a player
                // steps square to a door: 20.10 13:11 Твердислав in the storehouse of Смоляной Бор went for the door's side
                // aslant past a trunk by the doorway — «caught on the way» twice, «cannot get closer … 1.5 m left», four
                // orders in two minutes, the door never reached.
                BlockPos ax = from.AddCopy(from.X - door.X, 0, from.Z - door.Z);
                if (HorizDist(bot.ServerPos.XYZ, fc) > 0.6 && !BodyPassesStraight(bot.ServerPos.XYZ, fc) && Standable(ax) && BodyPassesStraight(Center(ax), fc))
                {
                    Progress("lining up with the doorway of the " + db.Code.ToShortString() + " at " + P(door) + " from " + P(ax));
                    Vec3d axWalk = FordTop(Center(ax));
                    IEnumerator<object> line = WalkPlain(axWalk, axWalk.Y > ax.Y ? 1.3 : 0.3, 0, door).GetEnumerator();
                    while (true)
                    {
                        try
                        {
                            if (!line.MoveNext()) break;
                        }
                        catch (TaskFail)
                        {
                            break;
                        }
                        yield return line.Current;
                    }
                    foreach (object s in StepTo(Center(ax), 0.15, 2, ok)) yield return s;
                }
                // A doorstep in a ford (the gate in a pond a block deep): walked to on the water's top, where the search
                // walks, then the straight step to it (13.11 «Проба»: «no path to» the doorstep on the pond's floor).
                Vec3d fcWalk = FordTop(fc);
                foreach (object s in WalkPlain(fcWalk, fcWalk.Y > fc.Y ? 1.3 : 0.6, 0, door)) yield return s;
                foreach (object s in StepTo(fc, 0.12, 3, ok)) yield return s;
            }
            foreach (object s in WaitGateClear(door)) yield return s;     // none walking right in the gateway (Feeding.cs)
            GateWatch watch = WatchGate(door);      // who is on either side's ground before it opens (Rope.cs)
            // One standing still in the gateway (no player near): let move while the bot steps through, so that it is pushed
            // aside as by a player — frozen on a doorstep, it held the bot off the step (Rope.cs WakeFor).
            foreach (Entity a in AnimalsAt(new Vec3d(door.X + 0.5, door.Y, door.Z + 0.5), 1.8)) if (!Moves(a)) WakeFor(a, 6);
            FaceTowards(dc);
            bool openBefore;
            IsDoor(door, out openBefore);
            // A door set turned a quarter: through it shut, as a player walks past its leaf by the jamb (an open one is shut
            // first: open, its leaf stands across the doorway).
            bool passShut = PassShut(door, fc, tc);
            if (passShut)
            {
                Progress("the leaf of the " + db.Code.ToShortString() + " at " + P(door) + " stands along the way (set turned): through it shut");
                if (openBefore)
                {
                    PlayAnim("interactstatic");
                    yield return 0.35;
                    StopAnim("interactstatic");
                    SetDoor(door, false);
                    yield return 0.35;
                }
            }
            else
            {
                PlayAnim("interactstatic");
                yield return 0.35;
                StopAnim("interactstatic");
                SetDoor(door, true);
                if (!openBefore) OweDoor(door);     // shut below; if this breaks off, later (DoorDebt.cs). One open already is not ours.
                yield return 0.35;
            }
            // Through the free lane of the open doorway, not its middle: a thick leaf stands into the body there.
            bool alongX;
            double lane = DoorLane(door, fc, tc, out alongX);
            if (Math.Abs(lane - 0.5) > 0.01)
            {
                fc = InLane(fc, door, lane, alongX);
                mid = InLane(mid, door, lane, alongX);
                tc = InLane(tc, door, lane, alongX);
                if (!inside) foreach (object s in StepTo(fc, 0.1, 2, ok)) yield return s;
            }
            bool through = true;
            if (!inside)
            {
                foreach (object s in StepAcross(mid, 0.15, ok)) yield return s;
                through = ok[0];
                // Standing on snow before a doorway two blocks high: under the lintel the head does not fit (1.85 tall on
                // 0.375 of snow). A player clears the snow by the door; so does the bot, the snow it stands on.
                if (!through && ClearSnowAt(from))
                {
                    foreach (object s in StepTo(mid, 0.15, 3, ok)) yield return s;
                    through = ok[0];
                }
            }
            // The door opens onto ground (a step someone left in the doorstep, soil slid in): dug out from the doorway, as a
            // player digs it (e152, Steps.cs ChokedDoorstep).
            if (through && !Standable(to) && ChokedDoorstep(to))
            {
                var open = new bool[1];
                foreach (object s in DigDoorstep(to, door, open)) yield return s;
                through = open[0];
            }
            if (through)
            {
                foreach (object s in StepAcross(tc, 0.2, ok)) yield return s;
                through = ok[0];
                // Snow just past the doorway: stepping up onto it would put the head into the lintel while the body is still
                // under it (the main door of the house, 10.10). Cleared, as a player shovels it, and on.
                if (!through && ClearSnowAt(to))
                {
                    foreach (object s in StepTo(tc, 0.2, 3, ok)) yield return s;
                    through = ok[0];
                }
            }
            // Beasts crowding the gateway: a few more tries to get through them, each with them let move (pushed aside as by a
            // player), as one squeezes through a flock — live 22.10 09:48: four mouflons standing still by the pen's north gate,
            // Аве «could not get through» in 3 s and the walk failed (e435).
            for (int squeeze = 0; !through && squeeze < 3 && AnimalsAt(new Vec3d(door.X + 0.5, door.Y, door.Z + 0.5), 2.2).Length > 0; squeeze++)
            {
                foreach (Entity a in AnimalsAt(new Vec3d(door.X + 0.5, door.Y, door.Z + 0.5), 2.2)) if (!Moves(a)) WakeFor(a, 4);
                yield return 0.5;
                Vec3d next = InColumn(bot.ServerPos.XYZ, door) || HorizDist(bot.ServerPos.XYZ, mid) < 0.4 ? tc : mid;
                foreach (object s in StepAcross(next, next == tc ? 0.2 : 0.15, ok)) yield return s;
                if (ok[0] && next == mid) foreach (object s in StepAcross(tc, 0.2, ok)) yield return s;
                through = ok[0] && HorizDist(bot.ServerPos.XYZ, tc) < 0.6;
            }
            if (!through)
            {
                foreach (object s in StepTo(fc, 0.2, 3, ok)) yield return s;    // back off, out of the doorway
            }
            FaceTowards(dc);
            yield return 0.25;
            bool opened;
            if (IsDoor(door, out opened) && opened)
            {
                PlayAnim("interactstatic");
                yield return 0.3;
                StopAnim("interactstatic");
                SetDoor(door, false);           // as a player does: the animals stay where they are
            }
            yield return 0.2;
            // One that slipped through while it stood open: back on the rope, the gate shut after it (Rope.cs).
            int ledBefore = straysLed;
            foreach (object s in BringBackStrays(watch)) yield return s;
            // Leading it back in took the bot out to this side again: through once more, where the walk goes (sandbox 22.10
            // 00:23: the walk went on as if past the gate, and its own way on foot ran into the shut wing, 30 s).
            if (through && straysLed > ledBefore && depth < 2 && bot.ServerPos.XYZ.DistanceTo(Center(from)) < bot.ServerPos.XYZ.DistanceTo(Center(to)))
                foreach (object s in ThroughDoor(door, from, to, depth + 1)) yield return s;
            if (!through)
            {
                badDoors[Key(door)] = Seconds + 120;
                // A pen's gate that would not let the bot through (a flock standing in it): round to another gate of the pen
                // that leads to the same side, as a farmer does.
                BlockPos g2, f2, t2;
                if (depth < 2 && OtherPenGate(door, from, to, out g2, out f2, out t2))
                {
                    Progress("the " + db.Code.ToShortString() + " at " + P(door) + " would not let me through: round to the gate at " + P(g2));
                    foreach (object s in ThroughDoor(g2, f2, t2, depth + 1)) yield return s;
                    yield break;
                }
                throw new TaskFail("could not get through the " + db.Code.ToShortString() + " at " + P(door));
            }
        }

        /// <summary>
        /// Another shut gate of the pen on one side of this door (not this one, nor its other wing, nor one failed lately)
        /// that leads to the same side: into the pen, one with a way to its outer doorstep from here; out of it, one whose
        /// outer doorstep has a way to `to`. The nearest; from and to of it in the order of the walk.
        /// </summary>
        bool OtherPenGate(BlockPos door, BlockPos from, BlockPos to, out BlockPos gate, out BlockPos gfrom, out BlockPos gto)
        {
            gate = gfrom = gto = null;
            Ground into = GroundFrom(to, PenMaxCells), outOf = GroundFrom(from, PenMaxCells);
            bool entering = into != null && into.Cells.Count <= PenSmallCells;
            Ground pen = entering ? into : outOf;
            if (pen == null || pen.Cells.Count > PenSmallCells) return false;
            BlockPos w, wf, wt;
            BlockPos wing = OtherWing(door, from, to, out w, out wf, out wt) ? w : null;
            double best = double.MaxValue;
            int tried = 0;
            foreach (BlockPos g in GatesOf(pen))
            {
                bool opened;
                BlockPos inside, outside;
                if (g.Equals(door) || g.Equals(wing) || !IsDoor(g, out opened) || DoorFailedLately(g) || DoorForbidden(g, false, false)) continue;
                if (!GateSides(g, pen, out inside, out outside) || ++tried > 4 || !SearchBudgetLeft) continue;
                bool fits = entering ? NearSide(bot.ServerPos.XYZ, Center(outside), Center(inside))
                    : Center(outside).DistanceTo(Center(to)) < 1.6 || PathExists(Center(outside), Center(to), 1, TrialDepth);
                double d = Center(g).DistanceTo(bot.ServerPos.XYZ);
                if (!fits || d >= best) continue;
                best = d;
                gate = g;
                gfrom = entering ? outside : inside;
                gto = entering ? inside : outside;
            }
            return gate != null;
        }
    }
}
