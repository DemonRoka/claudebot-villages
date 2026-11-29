using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.Datastructures;
using Vintagestory.API.MathTools;

namespace ClaudeBot
{
    /// <summary>
    /// A bot that cannot get anywhere (12.10, the village's layers of life: the mod tells, the overseer and the agents decide):
    ///  - "stuck" in its state file while it has stood within 1.5 m for 3 real minutes and 3 or more of its orders or chain
    ///    steps failed on the way right there in the last 10 (no path, caught or stuck on the way, cannot get closer, keeps
    ///    walking away...): {since: unix seconds it has stood there since, reason: "no_path", where: [x,y,z], fails: n}.
    ///    Gone once it is more than 4 m from there, or a work ends done after taking it 2 m or more (a craft or a wait where
    ///    it stands says nothing about it). Asleep, resting the night by a fire, in a bed, told to wait here: still on purpose,
    ///    not stuck. Nothing is searched for it: the walks' own failures are the news;
    ///  - why an order failed, in a word: every failed task event carries "reason" (FailReason), a chain its failing step's;
    ///  - unstuck [tp=true]: out of there (UnstuckSkill).
    /// </summary>
    public partial class ClaudeBotSystem
    {
        const double StillMetres = 1.5, StillSeconds = 180, GoneMetres = 4, FailWindow = 600, WorkMetres = 2;
        const int StuckFails = 3;

        readonly List<double[]> pathFails = new List<double[]>();     // walks that failed: [Seconds, x, y, z]
        Vec3d stoodAt, stuckWhere, workFrom;
        double stoodSince;
        JObject stuckNow;           // the state file's "stuck" while it lasts
        string workId;

        /// <summary>A copy of the state file's "stuck" while the bot is stuck, else null.</summary>
        JObject StuckJson() => stuckNow == null ? null : (JObject)stuckNow.DeepClone();

        /// <summary>A task event goes out (Emit): a failed walk is counted, a work done afoot ends being stuck.</summary>
        void StuckNews(JObject e)
        {
            string state = (string)e["state"];
            if (state == "failed")
            {
                // A walk short of blocks for its steps is no way all the same (20.10 e402: «no path … I need 3 block(s) to
                // stand on … have 0», reason no_item — Олеся on a ledge over the village, three walks failed, not «stuck»).
                // Nor a way up out of the deep it lacks the blocks for (26.11 «Тест-100» e2: Гостомысл at the bottom of a
                // ravine, «deep under the ground: a way up … takes 15 block(s) to stand on … I have 0», reason no_item — goto,
                // come, the chains' walks failed so for 1.5 hours and he was never «stuck»: no unstuck, no spawn point).
                string msg = (string)e["msg"] ?? "";
                if ((string)e["reason"] == "no_path" || ((msg.Contains("no path to") || msg.Contains("deep under the ground")) && msg.Contains("block(s) to stand on"))) NotePathFail();
            }
            else if (state == "started")
            {
                workId = (string)e["id"];
                workFrom = bot != null ? bot.ServerPos.XYZ.Clone() : null;
            }
            else if (state == "done" && workFrom != null && workId == (string)e["id"])
            {
                double went = bot == null ? 0 : bot.ServerPos.XYZ.DistanceTo(workFrom);
                workFrom = null;
                if (went >= WorkMetres) NotStuck("a work ended done " + N(went) + " m from where it began");
            }
        }

        /// <summary>An order or a chain step failed on the way (a "no_path" reason): counted where the bot stands.</summary>
        void NotePathFail()
        {
            if (bot == null) return;
            Vec3d at = bot.ServerPos.XYZ;
            LingerCaught(CaughtSeconds);        // dearer to walk through for a while (Linger.cs)
            pathFails.Add(new[] { Seconds, at.X, at.Y, at.Z });
            if (pathFails.Count > 64) pathFails.RemoveAt(0);
            if (stuckNow != null) stuckNow["fails"] = (int)stuckNow["fails"] + 1;
        }

        int PathFailsNear(Vec3d at)
        {
            int n = 0;
            foreach (double[] f in pathFails)
            {
                if (Seconds - f[0] <= FailWindow && Math.Sqrt(Sq(f[1] - at.X) + Sq(f[2] - at.Y) + Sq(f[3] - at.Z)) <= GoneMetres) n++;
            }
            return n;
        }

        void NotStuck(string why)
        {
            pathFails.Clear();
            if (stuckNow == null) return;
            stuckNow = null;
            stuckWhere = null;
            Log("no longer stuck: " + why);
        }

        /// <summary>Once a second (TickSecond): stood still long enough with its walks failing right there — stuck.</summary>
        void StuckTick()
        {
            LingerTick();           // treading on the spot while walking: dearer to walk through (Linger.cs)
            if (bot == null || !bot.Alive)
            {
                stoodAt = null;
                workFrom = null;
                if (stuckNow != null) NotStuck("out of the world");
                return;
            }
            double now = Seconds;
            Vec3d at = bot.ServerPos.XYZ;
            if (stoodAt == null || at.DistanceTo(stoodAt) > StillMetres)
            {
                stoodAt = at.Clone();
                stoodSince = now;
            }
            if (stuckNow != null)
            {
                double gone = at.DistanceTo(stuckWhere);
                if (gone > GoneMetres) NotStuck("moved " + N(gone) + " m from " + P(stuckWhere));
                return;
            }
            if (now - stoodSince < StillSeconds || SleepsTill > 0 || holding || bot.MountedOn != null) return;
            pathFails.RemoveAll(f => now - f[0] > FailWindow);
            int fails = PathFailsNear(at);
            if (fails < StuckFails) return;
            stuckWhere = at.Clone();
            stuckNow = new JObject
            {
                ["since"] = (long)Math.Round(Now() - (now - stoodSince)),
                ["reason"] = "no_path",
                ["where"] = Arr(at),
                ["fails"] = fails,
            };
            Log("stuck at " + P(at) + ": " + fails + " walks failed here in 10 min, still for " + (int)((now - stoodSince) / 60) + " min");
        }

        // ---- why an order failed, in a word ----

        /// <summary>
        /// Why an order failed, from the words of its message (the message stays as it is): no_path (no way there, caught or
        /// stuck on the way, cannot get closer, keeps walking away...), not_loaded (the place or the bot is not loaded), no_item
        /// (nothing of the kind in the bag or the stores, a tool broke), busy (another work, eating), hazard (fire, death),
        /// blocked (locked, someone's claim, taken, no room), other.
        /// </summary>
        internal static string FailReason(string msg)
        {
            if (string.IsNullOrEmpty(msg)) return "other";
            string m = (StripBag(msg) ?? msg).ToLowerInvariant();
            if (HasAny(m, "not loaded", "did not load", "unloaded", "is loading", "still loading", "not in the world",
                "left the world (unload", "left the world (outofrange")) return "not_loaded";
            if (HasAny(m, "left the world (death", "left the world (combusted", "died", "too close to the fire", "drown", "lava",
                "suffocat", "hostile", "danger")) return "hazard";
            if (HasAny(m, "not idle", "already running", "eating already", "finish the current work", "finish the previous",
                "already waiting for", "busy")) return "busy";
            if (HasAny(m, "no path", "stuck on the way", "caught on the way", "cannot get closer", "keeps walking away", "could not get through",
                "could not get to", "could not reach", "cannot get within reach", "cannot reach", "can't reach", "unreachable", "not reachable",
                "no way out", "no way to", "cannot swim closer", "stuck on the ladder", "ladder took too long", "nowhere to get off",
                "no place to get onto the ladder", "no place to stand where", "drifted out of reach")
                || ((m.Contains("walking to") || m.Contains("swimming to")) && m.Contains("took too long"))) return "no_path";
            if (HasAny(m, "locked", "claim", "forbidden", "not allowed", "may not", "only the admin", "debug orders are off", "occupied",
                "someone sleeps", "someone stands", "someone already", "is taken by", "got taken", "reserved for", "holds another",
                "holds something else", "bakes something else", "on that firepit already", "on that fire already", "a pot stands on",
                "something stands on", "blocked", "does not allow", "do not allow", "denied", "refus", "enough changes for", "is sealed",
                "bag is full", "with room", "no room")) return "blocked";
            if (HasAny(m, "i have no", "i have nothing", "have no ", "nothing like that in my bag", "not in my bag", "none in my bag", "in my bag or",
                "no seeds", "no fertilizer", "no bait", "no fuel", "no firewood", "no water in my", "no container for water", "no creature in my bag",
                "no knife", "nothing to light", "nothing to fire", "nothing to eat", "not enough", "ran out of", "i need ", "need a ", "need an ",
                "need fuel", "missing", " lack ", "used up", "no container nearby has that", "no more in the chests")) return "no_item";
            int k = m.IndexOf(" broke", StringComparison.Ordinal);       // "my axe broke", not "the plan is broken"
            if (k >= 0 && (k + 6 >= m.Length || m[k + 6] != 'n')) return "no_item";
            return "other";
        }

        static bool HasAny(string m, params string[] keys)
        {
            foreach (string k in keys) if (m.IndexOf(k, StringComparison.Ordinal) >= 0) return true;
            return false;
        }

        // ---- unstuck ----

        const int UnstuckRadius = 12, ReachDepth = 3000;
        const double UnstuckTpFar = 300;            // tp=true moves at once from farther than this (macros.py HOPS_FROM: a walk in hops)

        class Spot
        {
            public BlockPos Cell;
            public double Dist;
        }

        /// <summary>
        /// unstuck [tp=true]: out of a place the bot cannot leave on foot. Home is its spawn point (where it comes back after a
        /// death: by its village or its house), else the middle of its zone, else the world spawn; with home more than 64 m off,
        /// a place some 32 m that way stands for it. At home: nothing to do. The way open from where it stands, as the search
        /// sees it: a stretch of it walked (some 10 m), since a body caught on the way («stuck on the way», «cannot get closer»)
        /// is stuck all the same. Not open: the nearest place within 12 m it can get to (a step, or a walk) from which the way
        /// is open: there. Neither, and tp=true (the admin's or a routine's, never an agent's): moved to its spawn point (else
        /// the world spawn), onto free dry ground 3 blocks or more from any fire (11.10: a bot put by the village fire burned
        /// there). Without tp=true it never teleports. One line: where it went and why.
        /// </summary>
        /// <summary>A block whose top is a whole floor (its boxes cover the cell's top): the ground, planks, a slab top —
        /// not a chandelier, a shelf, a fence (19.10 W8: off the bookshelf onto a candle chandelier's top).</summary>
        bool FullTop(BlockPos p)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Cuboidf[] boxes = ba.GetBlock(p).GetCollisionBoxes(ba, p);
            if (boxes == null) return false;
            foreach (Cuboidf c in boxes)
                if (c != null && c.X1 <= 0.05f && c.Z1 <= 0.05f && c.X2 >= 0.95f && c.Z2 >= 0.95f && c.Y2 >= 0.45f && c.Y2 <= 1.0f) return true;
            return false;
        }

        /// <summary>
        /// Feet on something no search starts from — a bookshelf, a chest, a table (18.10 e285: Клод on a bookshelf in the
        /// base's store, «no path» to come, «no ladder» to climb, «no way out on foot» to unstuck; the admin lifted him off):
        /// a step down onto the floor beside, as a player steps off it. did[0] true when it stepped.
        /// </summary>
        IEnumerable<object> StepOffFurniture(bool[] did)
        {
            if (bot == null || InDeepWater()) yield break;
            BlockPos body = BodyFeet(), cell = FeetCell(bot.ServerPos.XYZ);
            // Only a body in a cell a block takes (not a doorway, not open air over something odd).
            if (Standable(cell) || Standable(body) || RoutePass(body)) yield break;
            BlockPos best = null;
            double bestD = double.MaxValue;
            for (int dx = -2; dx <= 2; dx++)
                for (int dz = -2; dz <= 2; dz++)
                    foreach (int dy in new[] { 0, -1, -2 })
                    {
                        if (dx == 0 && dz == 0 && dy == 0) continue;
                        BlockPos n = body.AddCopy(dx, dy, dz);
                        if (!Standable(n) || !FullTop(n.DownCopy())) continue;     // a floor, not the top of a lamp or a shelf
                        double d = HorizDist(Center(n), bot.ServerPos.XYZ) + 0.3 * Math.Abs(dy);
                        if (d < bestD) { bestD = d; best = n; }
                    }
            if (best == null) yield break;
            string on = sapi.World.BlockAccessor.GetBlock(body.DownCopy()).Code?.ToShortString() ?? "?";
            var ok = new bool[1];
            foreach (object s in StepTo(Center(best), 0.3, 4, ok)) yield return s;
            if (BodyFeet().Y <= best.Y && HorizDist(bot.ServerPos.XYZ, Center(best)) < 0.9 || Standable(BodyFeet()))
            {
                did[0] = true;
                Progress("stepped down off the " + on + " at " + P(body) + " onto " + P(best));
            }
        }

        /// <summary>
        /// Shut in where no walk, ladder or steps get out (19.10 e290: Клод in a hole at 512120 88 511905 — «no way out on
        /// foot within 12 m», «dug 0 of 2 planned blocks», then down to 78, «pull me out»): a stair dug up and out towards
        /// the goal, as a player digs out with a pick — each step the block ahead a level up and the head's room over both;
        /// natural ground only (nothing someone built, no claim), never by water; at most 32 steps, until the sky is over
        /// the bot and the way to the goal is open. did: [0] steps climbed, [1] blocks dug. most: steps at most; pocket: out
        /// of a pocket (Pits.cs OutOfPocket) — up first, down from there is a drop, else on along the level, and onto
        /// natural ground only, not onto boughs.
        /// </summary>
        IEnumerable<object> DigStairsOut(Vec3d goal, int[] did, int most = 32, bool pocket = false)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            System.Func<BlockPos, bool> wetBy = c =>
            {
                if (ba.GetBlock(c, BlockLayersAccess.Fluid).Id != 0) return true;
                foreach (BlockFacing f in BlockFacing.ALLFACES) if (ba.GetBlock(c.AddCopy(f), BlockLayersAccess.Fluid).Id != 0) return true;
                return false;
            };
            // And only what the tools carried dig (rock wants a pickaxe, Steps.cs CutOk): 26.10 Ратмир and Забава in the sinkhole
            // by Железный Брод — «digging out: 512151 110 513886 would not come away», the stair planned up a claystone wall
            // with a flint shovel, and no other way was tried.
            System.Func<BlockPos, bool> diggable = c =>
            {
                if (Free(c)) return true;
                if (!NaturalGround(c) || WorkBlocked(c, null) != null || wetBy(c) || StepBarsMe(c)) return false;
                Block b = ba.GetBlock(c, BlockLayersAccess.Solid);
                return b.RequiredMiningTier <= CarriedTier(ToolFor(b));
            };
            // Cells stood in: a stair out never comes back to one. 20.10 e403 Олеся on a flat ledge, the goal below: «digging
            // out: 32 steps on, now at 504811 127 514904» — 30 s to and fro between two cells, nothing dug, then the tp.
            var stood = new HashSet<long> { Key(BodyFeet()) };
            for (int step = 0; step < most; step++)
            {
                BlockPos feet = BodyFeet();
                if (step > 0 && SkyOver(feet, false) && PathExists(bot.ServerPos.XYZ, goal, 2)) yield break;
                bool up = !SkyOver(feet, false) || goal.Y > feet.Y + 0.5;
                double dx = goal.X - (feet.X + 0.5), dz = goal.Z - (feet.Z + 0.5);
                BlockFacing main = Math.Abs(dx) >= Math.Abs(dz) ? (dx >= 0 ? BlockFacing.EAST : BlockFacing.WEST) : (dz >= 0 ? BlockFacing.SOUTH : BlockFacing.NORTH);
                var sides = new List<BlockFacing> { main };
                foreach (BlockFacing f in BlockFacing.HORIZONTALS) if (f != main && f != main.Opposite) sides.Add(f);
                List<BlockPos> cut = null;
                BlockPos stand = null;
                foreach (bool u in pocket ? new[] { true, false } : new[] { up })
                {
                    foreach (BlockFacing f in sides)
                    {
                        BlockPos ahead = feet.AddCopy(f);
                        var cells = u ? new List<BlockPos> { feet.UpCopy(2), ahead.UpCopy(), ahead.UpCopy(2) } : new List<BlockPos> { ahead, ahead.UpCopy() };
                        BlockPos floor = u ? ahead : ahead.DownCopy();
                        if (Free(floor) || wetBy(floor) || pocket && !NaturalGround(floor)) continue;   // something to stand on, not a drop or water
                        bool ok = true;
                        foreach (BlockPos c in cells) ok &= diggable(c);
                        if (!ok) continue;
                        cut = cells;
                        stand = u ? ahead.UpCopy() : ahead;
                        up = u;
                        break;
                    }
                    if (cut != null) break;
                }
                if (cut == null)
                {
                    if (step == 0) Progress("no stair to dig out of here: built, claimed, wet or too hard for my tools all round");
                    yield break;
                }
                if (stood.Contains(Key(stand)))
                {
                    Progress("digging out: round and round at " + P(feet) + ", no stair out from here");
                    yield break;
                }
                foreach (BlockPos c in cut)
                {
                    if (Free(c)) continue;
                    var outcome = new string[3];
                    string fail = null;
                    IEnumerator<object> dig = DigBlock(c, outcome, null, false, BreakWhy.Way).GetEnumerator();
                    while (true)
                    {
                        try { if (!dig.MoveNext()) break; }
                        catch (TaskFail f) { fail = f.Message; break; }
                        yield return dig.Current;
                    }
                    if (!Free(c))
                    {
                        Progress("digging out: " + P(c) + " would not come away" + (fail != null ? " (" + Clip(fail, 80) + ")" : ""));
                        yield break;
                    }
                    did[1]++;
                }
                // Onto the step slowly, as up a staircase (Steps.cs StairUp): a walk's search does not take a step it was
                // not shown (19.10 W6: «could not step up to 512120 79 511906» with the cells dug).
                string walkFail = null;
                IEnumerator<object> go = CenterOn(Center(stand)).GetEnumerator();
                while (true)
                {
                    try { if (!go.MoveNext()) break; }
                    catch (TaskFail f) { walkFail = f.Message; break; }
                    yield return go.Current;
                }
                if (walkFail != null || HorizDist(bot.ServerPos.XYZ, Center(stand)) > 0.9 || BodyFeet().Y < stand.Y)
                {
                    Progress("digging out: could not step " + (up ? "up " : "") + "to " + P(stand) + " (at " + P(BodyFeet()) + ")"
                        + (walkFail != null ? ": " + Clip(walkFail, 80) : ""));
                    yield break;
                }
                did[0]++;
                stood.Add(Key(BodyFeet()));
                if (did[0] == 1 || did[0] % 4 == 0) Progress("digging out: " + did[0] + " steps " + (up ? "up" : "on") + ", now at " + P(BodyFeet()));
            }
        }

        IEnumerable<object> UnstuckSkill(JObject o)
        {
            bool tp = BotDef.BoolArg(o["tp"], "tp") ?? false;
            bool agent = job != null && (job.Id ?? "").StartsWith("a", StringComparison.Ordinal);
            string homeName;
            bool exact;
            Vec3d home = HomeOf(out homeName, out exact);
            Vec3d start = bot.ServerPos.XYZ.Clone();
            // toward=x,z (or x,y,z): out that way, not to the spawn point — up from a translocator's hall deep under the land
            // toward where the trip goes on (21.10 eng-mod, e431: from Ледовая at 37 the hops over the land found no way,
            // unstuck found one up — to the base, 7 km off the other way). tp=true still means the spawn point.
            bool towardY;
            Vec3d toward = TowardArg(o["toward"], start.Y, out towardY);
            if (toward != null)
            {
                home = toward;
                exact = towardY;
                homeName = "the way toward " + (int)Math.Floor(toward.X) + " " + (int)Math.Floor(toward.Z);
            }
            if (tp && !agent && footFailedWhere != null && Seconds - footFailedAt < 600 && footFailedWhere.DistanceTo(start) < 2.5)
            {
                Progress("on foot I got nowhere from here " + (int)(Seconds - footFailedAt) + " s ago: to my spawn point at once");
                foreach (object s in UnstuckTeleport(footFailedWhy)) yield return s;
                yield break;
            }
            // tp=true with the spawn point beyond any walk out (farther than a walk in hops goes, 300 m): a few metres of
            // open way here get it nowhere near — 21.10 21:08 and 21:38 (e433) the overseer's tp for Клод by Ледовая, 7.7 km
            // from home with the way back by the translocator broken: «walked out 8.96 m … the way there is open», done, and
            // he stood where he was. To the spawn point at once, as the admin's tp is meant.
            if (tp && toward == null && !agent && HorizDist(start, home) > UnstuckTpFar)
            {
                string why = homeName + " is " + (int)HorizDist(start, home) + " m off, beyond a walk out of here";
                Progress(why + ": to my spawn point at once (tp=true)");
                foreach (object s in UnstuckTeleport(why)) yield return s;
                yield break;
            }
            foreach (object s in LoadAround(start, 44)) yield return s;
            // On a bookshelf, a chest, a table: down off it first; from the floor the walks go on (doors and all).
            var off = new bool[1];
            foreach (object s in StepOffFurniture(off)) yield return s;
            if (off[0])
            {
                NotStuck("unstuck: stepped down off furniture");
                job.Status = "stepped down onto " + P(BodyFeet()) + ": from the floor the walk goes on as usual";
                yield break;
            }
            // Down in a hole, or buried in gravel: climbed out first, as a player would (Pits.cs).
            if (InHole())
            {
                var did = new int[2];
                foreach (object s in ClimbOut(home, did)) yield return s;
            }
            Vec3d goal = null;
            string goalName = homeName;
            double far = HorizDist(start, home);
            if (far <= 64)
            {
                foreach (object s in LoadAround(home, 8)) yield return s;
                if (exact) goal = home;
                else
                {
                    int gy;
                    Classify((int)Math.Floor(home.X), (int)Math.Floor(home.Z), out gy);
                    BlockPos c = gy > 0 ? StandNear((int)Math.Floor(home.X), gy + 1, (int)Math.Floor(home.Z), 3, false) : null;
                    if (c != null) goal = Center(c);
                }
            }
            else
            {
                // A long way: whether it gets some 32 m that way (the search's nodes do not go much further).
                double ax = (home.X - start.X) / far, az = (home.Z - start.Z) / far;
                foreach (double turn in new[] { 0.0, 0.5, -0.5, 1.0, -1.0 })
                {
                    double cx = ax * Math.Cos(turn) - az * Math.Sin(turn), cz = ax * Math.Sin(turn) + az * Math.Cos(turn);
                    foreach (double d in new[] { 32.0, 24.0, 40.0 })
                    {
                        int x = (int)Math.Floor(start.X + cx * d), z = (int)Math.Floor(start.Z + cz * d);
                        int gy;
                        Classify(x, z, out gy);
                        BlockPos c = gy > 0 ? StandNear(x, gy + 1, z, 2, false) : null;
                        if (c == null) continue;
                        goal = Center(c);
                        goalName = homeName + " (" + (int)far + " m off; the way " + (int)d + " m towards it, to " + P(c) + ")";
                        break;
                    }
                    if (goal != null) break;
                }
            }
            if (goal == null) goal = home;
            // In deep water the search sees nothing (it starts under the surface): ashore first, as a walk does.
            if (InDeepWater())
            {
                string wet = null;
                IEnumerator<object> swim = SwimTo(goal, 2, 60).GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!swim.MoveNext()) break;
                    }
                    catch (TaskFail f)
                    {
                        wet = f.Message;
                        break;
                    }
                    yield return swim.Current;
                }
                if (wet != null) Progress("in the water: " + wet);
            }
            Vec3d here = bot.ServerPos.XYZ.Clone();
            if (here.DistanceTo(goal) < 2.5)
            {
                NotStuck("unstuck: at " + goalName);
                job.Status = "not stuck: I am at " + goalName + " (" + P(here) + ")";
                yield break;
            }
            Progress("looking for a way to " + goalName + " from " + P(here));
            foreach (object s in SearchTurn()) yield return s;
            bool open = PathExists(here, goal, 2);
            yield return null;
            if (!open)
            {
                foreach (object s in SearchTurn()) yield return s;
                bool up;
                Ladder ladder = LadderRoute(here, goal, out up);
                if (ladder != null)
                {
                    IEnumerator<object> climb = Climb(ladder, up).GetEnumerator();
                    string trouble = null;
                    try
                    {
                        while (true)
                        {
                            try { if (!climb.MoveNext()) break; }
                            catch (TaskFail f) { trouble = f.Message; break; }
                            yield return climb.Current;
                        }
                    }
                    finally { climb.Dispose(); }
                    if (trouble != null) Progress(trouble);
                    here = bot.ServerPos.XYZ.Clone();
                    foreach (object s in SearchTurn()) yield return s;
                    open = PathExists(here, goal, 2);
                    yield return null;
                }
            }
            string walkFail = null;
            if (open)
            {
                // Open as the search sees it (it never looks at the cell it starts from); a body caught on the way is stuck
                // all the same: a stretch of that way, walked (some 10 m, or all of it when shorter).
                Vec3d stretch = Stretch(here, goal, 10);
                IEnumerator<object> walk = WalkTo(stretch, 1.5).GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!walk.MoveNext()) break;
                    }
                    catch (TaskFail f)
                    {
                        walkFail = f.Message;
                        break;
                    }
                    yield return walk.Current;
                }
                Vec3d at = bot.ServerPos.XYZ;
                double went = at.DistanceTo(here);
                if ((walkFail == null && at.DistanceTo(stretch) <= 2.5) || went >= GoneMetres)
                {
                    NotStuck("unstuck: walked " + N(went) + " m on the way to " + goalName);
                    job.Status = "walked out " + N(went) + " m on the way to " + goalName + ", now at " + P(at)
                        + (walkFail != null ? " (then: " + Clip(walkFail, 80) + ")" : "") + ": the way there is open";
                    yield break;
                }
                if (walkFail == null) walkFail = "no headway, " + N(at.DistanceTo(stretch)) + " m short of " + P(stretch);
                Progress("the way to " + goalName + " is open as the search sees it, but walking it failed: " + Clip(walkFail, 100));
                // The body does not take it (07.11 «Брод» №53: Забава in a pit two deep by the cellar, «open» four times and
                // the tp at last): out as from a shut place — a hole climbed, the spots round, steps, a stair dug up.
                open = false;
                if (InHole())
                {
                    var did = new int[2];
                    foreach (object s in ClimbOut(goal, did)) yield return s;
                    if (did[0] + did[1] > 0 && !InHole())
                    {
                        Vec3d up = bot.ServerPos.XYZ.Clone();
                        foreach (object s in SearchTurn()) yield return s;
                        bool way = PathExists(up, goal, 2);
                        yield return null;
                        if (way)
                        {
                            NotStuck("unstuck: climbed out of the hole towards " + goalName);
                            job.Status = "climbed out of the hole (" + did[0] + " under the feet, " + did[1] + " dug), now at " + P(up)
                                + ": from there the way to " + goalName + " is open";
                            yield break;
                        }
                    }
                }
            }
            // Not open from here: places round about it gets to, the nearest first; from which of them is the way open?
            IBlockAccessor ba = sapi.World.BlockAccessor;
            int reachTests = 0, walkTests = 0, openTests = 0;
            foreach (Spot sp in open ? new List<Spot>() : UnstuckSpots(here, UnstuckRadius))
            {
                if (openTests >= 10) break;
                Vec3d cv = Center(sp.Cell);
                Vec3d from = bot.ServerPos.XYZ;
                if (HorizDist(from, cv) < 0.6 || FireWithin(ba, sp.Cell, 2)) continue;
                // tp=true comes after a walk out failed: a step of a metre or two to where the search sees the way open
                // is no way out (17.10 19:38 and 19:43, e174: Клод «stepped out 0.72 m … the way is open», twice, and
                // stood in the tunnel as before) — such spots are passed over, and none further means the spawn point.
                // So too after a walk on the way the search saw open failed: the same search from a step off says no more (14.11
                // «Проба» e94: Забава «stepped out 1.32 m … the way is open», twice, and «нет пути» on to the kiln as before) —
                // on to the climb, the steps and the stair below.
                if ((tp || walkFail != null) && HorizDist(start, cv) < 2.5) continue;
                bool step = HorizDist(from, cv) <= 2.2 && Math.Abs(cv.Y - from.Y) <= 1.2 && StraightWalkable(from, cv);
                if (!step)
                {
                    if (reachTests >= 24 || walkTests >= 3) continue;
                    reachTests++;
                    foreach (object s in SearchTurn()) yield return s;
                    bool reach = PathExists(from, cv, 0, ReachDepth);
                    yield return null;
                    if (!reach) continue;
                    walkTests++;     // the same ground as where it stands: seldom open when that was not
                }
                openTests++;
                foreach (object s in SearchTurn()) yield return s;
                bool ok = PathExists(cv, goal, 2);
                yield return null;
                if (!ok) continue;
                // There: a few careful straight steps, or a walk.
                string fail = null;
                var arrived = new bool[1];
                IEnumerator<object> go = (step ? StepTo(cv, 0.3, 4, arrived) : WalkTo(cv, 0.6)).GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!go.MoveNext()) break;
                    }
                    catch (TaskFail f)
                    {
                        fail = f.Message;
                        break;
                    }
                    yield return go.Current;
                }
                Vec3d now = bot.ServerPos.XYZ;
                if (fail != null || HorizDist(now, cv) > 0.9 || Math.Abs(now.Y - cv.Y) > 1.1)
                {
                    Progress("could not get to " + P(sp.Cell) + (fail != null ? ": " + Clip(fail, 80) : ""));
                    continue;
                }
                NotStuck("unstuck: out to " + P(sp.Cell));
                job.Status = (step ? "stepped" : "walked") + " out to " + P(now) + " (" + N(start.DistanceTo(now)) + " m): from there the way to "
                    + goalName + " is open";
                yield break;
            }
            // Under the ground, the way out further than the places round (a cave it walked or fell into): out by the cave's
            // mouth on foot, as a player walks out of a cave (DeepPit.cs MouthOut; 12.11 «Проба» e27: Василиса down a sinkhole
            // into a cave, its mouth 16 m off — «no way out on foot within 12 m», twice). Out under the sky the walks go on.
            if (!open && !InDeepWater())
            {
                var outside = new bool[1];
                string mouthFail = null;
                Vec3d before = bot.ServerPos.XYZ.Clone();
                IEnumerator<object> mo = MouthOut(outside).GetEnumerator();
                while (true)
                {
                    try { if (!mo.MoveNext()) break; }
                    catch (TaskFail f) { mouthFail = f.Message; break; }
                    yield return mo.Current;
                }
                if (outside[0])
                {
                    Vec3d now = bot.ServerPos.XYZ.Clone();
                    foreach (object s in SearchTurn()) yield return s;
                    bool on = PathExists(now, goal, 2);
                    yield return null;
                    NotStuck("unstuck: out of the cave by its mouth");
                    job.Status = "walked out from under the ground by the cave's mouth (" + N(now.DistanceTo(before)) + " m), now at " + P(now)
                        + " under the open sky" + (on ? ": from there the way to " + goalName + " is open" : "; the way on to " + goalName + " is the walk's from here (over the land)");
                    yield break;
                }
                if (mouthFail != null) Progress("out by the cave's mouth: " + Clip(mouthFail, 160));
            }
            // A way too long for the search: the way over the land to the goal, hop by hop (Routes.cs; 18.10 e218 e268
            // Смоляной Бор: the north-eastern edge of the plaza and the low ground by the water, 100–200 m from the fire —
            // «no way out on foot within 12 m» while the residents walked out round the ridge by themselves).
            // Under an open shaft in a wide place below the ground (a cave it fell into): up the shaft as out of a hole
            // first (Pits.cs), then the way over the land from the top.
            bool climbed = false;
            if (!open && SkyOver(BodyFeet(), false) && !InDeepWater())
            {
                var did = new int[2];
                foreach (object s in ClimbOut(goal, did, true)) yield return s;
                climbed = did[0] + did[1] > 0;
                if (climbed) Progress("up the shaft: " + did[0] + " under the feet, " + did[1] + " dug; now at " + P(bot.ServerPos.XYZ));
            }
            if (routeDepth == 0 && HorizDist(bot.ServerPos.XYZ, goal) > 24)
            {
                var walked = new bool[1];
                Vec3d before = bot.ServerPos.XYZ.Clone();
                foreach (object s in WalkLandRoute(goal, 2.5, 0, walked)) yield return s;
                double went = bot.ServerPos.XYZ.DistanceTo(before);
                if (walked[0] || went >= GoneMetres)
                {
                    NotStuck("unstuck: over the land " + N(went) + " m towards " + goalName);
                    job.Status = (climbed ? "climbed out and " : "") + "walked out over the land " + N(went) + " m towards " + goalName
                        + ", now at " + P(bot.ServerPos.XYZ);
                    yield break;
                }
            }
            if (climbed && bot.ServerPos.XYZ.DistanceTo(start) >= 1.5 && PathExists(bot.ServerPos.XYZ, goal, 2))
            {
                NotStuck("unstuck: climbed out towards " + goalName);
                job.Status = "climbed out to " + P(bot.ServerPos.XYZ) + ": from there the way to " + goalName + " is open";
                yield break;
            }
            // Twice: up a shaft part of the way (a pillar to a ledge of soft ground over the rock), the steps and the stair
            // from there once more (26.10 Ратмир in the sinkhole: up 4 to 113 on his own soil, the step off it «cannot get
            // closer … 1.03 m left», «no way out» — and the next unstuck from 113 cut its steps up the soil and got out).
            for (int pass = 0; pass < 2; pass++)
            {
                double passY = bot.ServerPos.Y;
                // A ledge or a drop no walk takes: steps from the bag — or, with none, back down its own steps or a cut down the
                // edge (Steps.cs). 20.10 e402 Олеся on a ledge 10 blocks over Смоляной Бор, her pillars 30 m off: «no way out on
                // foot within 12 m» three times, then the tp.
                if (!open && !InDeepWater())
                {
                    var over = new bool[1];
                    string stepFail = null;
                    IEnumerator<object> st = StepsOver(goal, 2.5, over).GetEnumerator();
                    while (true)
                    {
                        try { if (!st.MoveNext()) break; }
                        catch (TaskFail f) { stepFail = f.Message; break; }
                        yield return st.Current;
                    }
                    if (over[0])
                    {
                        NotStuck("unstuck: by steps towards " + goalName);
                        job.Status = "got out by steps towards " + goalName + ", now at " + P(bot.ServerPos.XYZ)
                            + (PathExists(bot.ServerPos.XYZ, goal, 2) ? ": from there the way is open" : "");
                        yield break;
                    }
                    if (stepFail != null) Progress("steps: " + Clip(stepFail, 160));
                }
                // Shut in all the same: a stair dug up and out with the pick, as a player digs out (Stuck.cs DigStairsOut).
                if (!open && !InDeepWater())
                {
                    var dug = new int[2];
                    Vec3d before = bot.ServerPos.XYZ.Clone();
                    foreach (object s in DigStairsOut(goal, dug)) yield return s;
                    if (dug[0] > 0 && (PathExists(bot.ServerPos.XYZ, goal, 2) || bot.ServerPos.XYZ.DistanceTo(before) >= GoneMetres))
                    {
                        NotStuck("unstuck: dug out towards " + goalName);
                        job.Status = "dug a stair out, " + dug[0] + " steps (" + dug[1] + " blocks), now at " + P(bot.ServerPos.XYZ)
                            + (PathExists(bot.ServerPos.XYZ, goal, 2) ? ": from there the way to " + goalName + " is open" : "");
                        yield break;
                    }
                }
                // Shut in with a door beside: out through it (DeepPit.cs DoorOut; 21.10 lab, Будимир in an old ruin).
                if (!open && !InDeepWater())
                {
                    var through = new bool[1];
                    foreach (object s in DoorOut(through)) yield return s;
                    if (through[0])
                    {
                        NotStuck("unstuck: out through a door");
                        job.Status = "went out through the door, now at " + P(bot.ServerPos.XYZ)
                            + (PathExists(bot.ServerPos.XYZ, goal, 2) ? ": from there the way to " + goalName + " is open" : "");
                        yield break;
                    }
                }
                // Deep under the ground (a cave, the sky far over): straight up a shaft (DeepPit.cs; 21.10 lab, Марфа 33 blocks
                // down in claystone, «walls or a drop all round»).
                if (!open && !InDeepWater())
                {
                    var up = new bool[1];
                    string shaftFail = null;
                    IEnumerator<object> sh = ShaftOut(goal, up).GetEnumerator();
                    while (true)
                    {
                        try { if (!sh.MoveNext()) break; }
                        catch (TaskFail f) { shaftFail = f.Message; break; }
                        yield return sh.Current;
                    }
                    if (up[0])
                    {
                        NotStuck("unstuck: up a shaft out of the deep");
                        job.Status = "climbed out of the deep up a shaft, now at " + P(bot.ServerPos.XYZ)
                            + (PathExists(bot.ServerPos.XYZ, goal, 2) ? ": from there the way to " + goalName + " is open" : "");
                        yield break;
                    }
                    if (shaftFail != null) Progress("up a shaft: " + Clip(shaftFail, 200));
                }
                if (open || InDeepWater() || bot.ServerPos.Y < passY + 1.9) break;
                Progress("higher by " + (int)Math.Round(bot.ServerPos.Y - passY) + ", at " + P(BodyFeet()) + ": the way out once more from here");
            }
            // Down in a hollow: what getting out takes, said (Pits.cs HollowNeeds) — 26.10 Забава's «walls or a drop all round»
            // and «no ladder within 16 m» told nobody that six blocks of soil thrown down would do.
            string needs = HollowNeeds(HollowHere());
            string none = "no way out on foot within " + UnstuckRadius + " m of " + P(here) + " to " + goalName
                + (walkFail != null ? ": the way is open as the search sees it, but walking it failed (" + Clip(walkFail, 100) + ")"
                                    : needs != "" ? ": " + needs : ": walls or a drop all round, or a way too long for my search");
            if (bot.ServerPos.XYZ.DistanceTo(here) < GoneMetres)
            {
                footFailedAt = Seconds;
                footFailedWhere = bot.ServerPos.XYZ.Clone();
                footFailedWhy = none;
            }
            if (!tp) throw new TaskFail(none + "; unstuck tp=true moves me to my spawn point");
            if (agent) throw new TaskFail(none + "; tp=true is not for agents: the routine or the admin moves me");
            foreach (object s in UnstuckTeleport(none)) yield return s;
        }

        /// <summary>toward= as "x,z", "x,y,z" or [x,z] / [x,y,z]: the cell's middle (y the feet's when not given); null when none.</summary>
        static Vec3d TowardArg(JToken t, double y, out bool withY)
        {
            withY = false;
            if (t == null || t.Type == JTokenType.Null) return null;
            var nums = new List<double>();
            if (t is JArray a)
            {
                foreach (JToken v in a) if (v.Type == JTokenType.Integer || v.Type == JTokenType.Float) nums.Add((double)v);
            }
            else
            {
                foreach (string w in ((string)t).Split(new[] { ',', ' ', ';' }, StringSplitOptions.RemoveEmptyEntries))
                {
                    double v;
                    if (double.TryParse(w, System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out v)) nums.Add(v);
                }
            }
            if (nums.Count == 2) return new Vec3d(Math.Floor(nums[0]) + 0.5, y, Math.Floor(nums[1]) + 0.5);
            withY = nums.Count >= 3;
            if (withY) return new Vec3d(Math.Floor(nums[0]) + 0.5, nums[1], Math.Floor(nums[2]) + 0.5);
            return null;
        }

        // Where and when an unstuck on foot last failed: a tp=true soon after from the same spot moves at once (20.10 e403:
        // the overseer's tp for Олеся went 30 s through the same walks and digs again first, and her agent's goto broke in).
        double footFailedAt = -1e9;
        Vec3d footFailedWhere;
        string footFailedWhy;

        /// <summary>unstuck tp=true's end: to the spawn point (else the world spawn), onto free dry ground away from fire.</summary>
        IEnumerable<object> UnstuckTeleport(string none)
        {
            string toName;
            bool toExact;
            Vec3d to = SpawnSpot(out toName, out toExact);
            foreach (object s in LoadAround(to, 32)) yield return s;
            int tx = (int)Math.Floor(to.X), tz = (int)Math.Floor(to.Z);
            if (LoadArea(tx - 32, tz - 32, tx + 32, tz + 32) > 0) throw new TaskFail(none + "; " + toName + " did not load: not moved");
            int ty = (int)Math.Floor(to.Y);
            if (!toExact)
            {
                int gy;
                Classify(tx, tz, out gy);
                if (gy > 0) ty = gy + 1;
            }
            // Onto free dry ground there, away from any fire.
            BlockPos stand = StandNear(tx, ty, tz, 6, true);
            if (stand == null) throw new TaskFail(none + "; no free ground away from fire at " + toName + " " + tx + " " + ty + " " + tz + ": not moved");
            Vec3d dest = Center(stand);
            StopStroll();
            OwnJump();
            bot.TeleportToDouble(dest.X, dest.Y, dest.Z);
            anchor = dest.Clone();
            lastPos = dest.Clone();
            footFailedWhere = null;
            NotStuck("unstuck tp=true: moved to " + toName);
            yield return 1.0;
            job.Status = "moved to " + toName + " at " + P(dest) + " (tp=true): " + none;
        }

        /// <summary>The point of the search's way from `from` to `to` some len metres along it: the end when the way is shorter, `to` when there is none.</summary>
        Vec3d Stretch(Vec3d from, Vec3d to, double len)
        {
            List<Vec3d> way = WayWith(from, to, bot.CollisionBox, PathDepth, 2);
            if (way == null) return to;
            double along = 0;
            for (int i = 1; i < way.Count; i++)
            {
                along += way[i - 1].DistanceTo(way[i]);
                if (along >= len) return way[i];
            }
            return way[way.Count - 1];
        }

        /// <summary>Where the bot belongs: its spawn point, else the middle of its zone, else the world spawn (exact: its height known).</summary>
        Vec3d HomeOf(out string name, out bool exact)
        {
            ITreeAttribute sp = bot.Attributes.GetTreeAttribute("claudebotSpawn");
            exact = sp != null;
            if (sp != null)
            {
                name = "my spawn point " + sp.GetInt("x") + " " + sp.GetInt("y") + " " + sp.GetInt("z");
                return SpawnCell(sp);
            }
            double x1, z1, x2, z2;
            if (ZoneOf(out x1, out z1, out x2, out z2))
            {
                name = "my zone " + (int)x1 + "," + (int)z1 + " to " + (int)(x2 - 1) + "," + (int)(z2 - 1);
                return new Vec3d((x1 + x2) / 2, bot.ServerPos.Y, (z1 + z2) / 2);
            }
            name = "the world spawn";
            EntityPos ds = sapi.World.DefaultSpawnPosition;
            return ds != null ? new Vec3d(ds.X, bot.ServerPos.Y, ds.Z) : new Vec3d(sapi.WorldManager.MapSizeX / 2.0, bot.ServerPos.Y, sapi.WorldManager.MapSizeZ / 2.0);
        }

        /// <summary>
        /// The spawn point's spot, a few steps off a fire when it lies on or next to one (07.11 «Железный Брод» №38: the
        /// village's fire was built on the spawn point 512123 117 513829 — unstuck and the walk «home» put the residents
        /// against it, and «not stuck: I am at my spawn point» kept them there, burning). Not loaded: as it is.
        /// </summary>
        Vec3d SpawnCell(ITreeAttribute sp)
        {
            var at = new Vec3d(sp.GetInt("x") + 0.5, sp.GetInt("y"), sp.GetInt("z") + 0.5);
            try
            {
                IBlockAccessor ba = sapi.World.BlockAccessor;
                var p = new BlockPos(sp.GetInt("x"), sp.GetInt("y"), sp.GetInt("z"), 0);
                if (ba.GetChunkAtBlockPos(p) == null || !FireWithin(ba, p, 1)) return at;
                for (int r = 2; r <= 5; r++)
                {
                    BlockPos best = null;
                    double bestD = double.MaxValue;
                    for (int dx = -r; dx <= r; dx++)
                        for (int dz = -r; dz <= r; dz++)
                        {
                            if (Math.Max(Math.Abs(dx), Math.Abs(dz)) != r) continue;
                            for (int dy = -2; dy <= 1; dy++)
                            {
                                var c = new BlockPos(p.X + dx, p.Y + dy, p.Z + dz, 0);
                                if (!Standable(c) || ba.GetBlock(c, BlockLayersAccess.Fluid).Id != 0 || FireWithin(ba, c, 1)) continue;
                                double d = Math.Sqrt(dx * dx + dz * dz) + Math.Abs(dy) * 0.5;
                                if (d < bestD) { bestD = d; best = c; }
                            }
                        }
                    if (best != null) return new Vec3d(best.X + 0.5, best.Y, best.Z + 0.5);
                }
            }
            catch (Exception e) { Log("spawn cell: " + e.Message); }
            return at;
        }

        /// <summary>Where unstuck tp=true takes the bot: its spawn point, else the world spawn (exact: its height known).</summary>
        Vec3d SpawnSpot(out string name, out bool exact)
        {
            ITreeAttribute sp = bot.Attributes.GetTreeAttribute("claudebotSpawn");
            exact = sp != null;
            if (sp != null)
            {
                name = "my spawn point";
                return SpawnCell(sp);
            }
            name = "the world spawn";
            EntityPos ds = sapi.World.DefaultSpawnPosition;
            return ds != null ? ds.XYZ : new Vec3d(sapi.WorldManager.MapSizeX / 2.0, 0, sapi.WorldManager.MapSizeZ / 2.0);
        }

        /// <summary>
        /// Cells to stand in within r of the bot (3 up and down), not in water nor in its own column: the nearest first,
        /// all of those a step away, further ones thinned out to one in 2 m; at most 48.
        /// </summary>
        List<Spot> UnstuckSpots(Vec3d here, int r)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            BlockPos feet = FeetCell(here);
            var all = new List<Spot>();
            for (int dx = -r; dx <= r; dx++)
            {
                for (int dz = -r; dz <= r; dz++)
                {
                    if (dx * dx + dz * dz > r * r || (dx == 0 && dz == 0)) continue;
                    for (int dy = -3; dy <= 3; dy++)
                    {
                        var p = new BlockPos(feet.X + dx, feet.Y + dy, feet.Z + dz, 0);
                        if (!Standable(p) || ba.GetBlock(p, BlockLayersAccess.Fluid).Id != 0) continue;
                        all.Add(new Spot { Cell = p, Dist = HorizDist(here, Center(p)) + Math.Abs(dy) * 0.7 });
                    }
                }
            }
            all.Sort((a, b) => a.Dist.CompareTo(b.Dist));
            var picked = new List<Spot>();
            foreach (Spot s in all)
            {
                if (s.Dist > 2.2)
                {
                    bool close = false;
                    foreach (Spot q in picked)
                    {
                        if (q.Dist > 2.2 && Sq(q.Cell.X - s.Cell.X) + Sq(q.Cell.Y - s.Cell.Y) + Sq(q.Cell.Z - s.Cell.Z) < 4.0)
                        {
                            close = true;
                            break;
                        }
                    }
                    if (close) continue;
                }
                picked.Add(s);
                if (picked.Count >= 48) break;
            }
            return picked;
        }

        /// <summary>
        /// The nearest cell to stand in round x,y,z (r across, 4 up and down), not in water; with clearOfFire 3 blocks or
        /// more from any fire or firepit (lit or not: it may be lit). Null when there is none.
        /// </summary>
        BlockPos StandNear(int x, int y, int z, int r, bool clearOfFire)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            BlockPos best = null;
            double bestD = double.MaxValue;
            BlockPos feet = bot != null ? FeetCell(bot.ServerPos.XYZ) : null;
            for (int dx = -r; dx <= r; dx++)
            {
                for (int dz = -r; dz <= r; dz++)
                {
                    for (int dy = -4; dy <= 4; dy++)
                    {
                        double d = dx * dx + dz * dz + 2.0 * dy * dy;
                        if (d >= bestD) continue;
                        var p = new BlockPos(x + dx, y + dy, z + dz, 0);
                        if (!Standable(p) || ba.GetBlock(p, BlockLayersAccess.Fluid).Id != 0) continue;
                        if (StoreUnder(p)) continue;        // not on a basket or a chest (StoreTops.cs)
                        if (clearOfFire && FireWithin(ba, p, 3)) continue;
                        if (ShutPocket(p) && !p.Equals(feet)) continue;
                        best = p;
                        bestD = d;
                    }
                }
            }
            return best;
        }

        /// <summary>
        /// A cell a body stands in but cannot walk out of to any side — no room beside it at its height (to walk or drop), no
        /// step a block up with head room, no door, no ladder: a pocket nobody gets into either. 15.11 «Проба» валундрагм: the
        /// cellar's vessel at 48757 110 60716 with a hole in the wall beside it (48756 110 60716, two high, open only over the
        /// vessel a block high): StandNear took it for the place by the vessel (the cell inside the cellar, as near, came
        /// later in its loop), and three residents walked for it again and again from the land over it.
        /// </summary>
        bool ShutPocket(BlockPos p)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            if (ba.GetBlock(p).Climbable || ba.GetBlock(p.UpCopy()).Climbable) return false;
            bool headRoom = Free(p.UpCopy(2));
            foreach (BlockFacing f in BlockFacing.HORIZONTALS)
            {
                var n = new BlockPos(p.X + f.Normali.X, p.Y, p.Z + f.Normali.Z, 0);
                bool open;
                if (IsDoor(n, out open) || IsDoor(n.UpCopy(), out open)) return false;
                if (Free(n) && Free(n.UpCopy()) || Standable(n)) return false;
                if (headRoom && Standable(n.UpCopy())) return false;
            }
            return true;
        }

        /// <summary>A fire (FireAt: a lit firepit, fire, a charcoal pit, a burning kiln) or any firepit within r blocks across of p, a block up or down.</summary>
        bool FireWithin(IBlockAccessor ba, BlockPos p, int r)
        {
            for (int dx = -r; dx <= r; dx++)
            {
                for (int dz = -r; dz <= r; dz++)
                {
                    for (int dy = -1; dy <= 1; dy++)
                    {
                        if (FireAt(ba, p.X + dx, p.Y + dy, p.Z + dz)) return true;
                        Block b = ba.GetBlock(new BlockPos(p.X + dx, p.Y + dy, p.Z + dz, 0));
                        if (b != null && b.Code != null && b.Code.Path.StartsWith("firepit", StringComparison.Ordinal)) return true;
                    }
                }
            }
            return false;
        }

        /// <summary>The ground round a point loaded (the search sees nothing beyond the loaded chunks); up to 10 s.</summary>
        IEnumerable<object> LoadAround(Vec3d c, int r)
        {
            int x = (int)Math.Floor(c.X), z = (int)Math.Floor(c.Z);
            for (int i = 0; i < 40 && LoadArea(x - r, z - r, x + r, z + r) > 0; i++) yield return 0.25;
        }

        /// <summary>Waits for the path searches' share of this second (Doors.cs: all the bots' searches share 0.5 s a second).</summary>
        IEnumerable<object> SearchTurn()
        {
            for (int i = 0; i < 30 && !SearchBudgetLeft; i++) yield return 0.2;
        }
    }
}
