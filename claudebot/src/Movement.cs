using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// Ladders and water, where the game's pathfinder does not take the bot: up a ladder as a player climbs one
    /// (walking into it), down it sneaking, and swimming with the head above water to a bank one can climb out on;
    /// treading water instead of sinking while it waits, and up for air before it runs out.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        bool steering;                 // a controller below drives the controls itself

        void TakeControls()
        {
            bot.wppathTraverser.Stop();
            bot.linepathTraverser.Stop();
            steering = true;
        }

        void ReleaseControls()
        {
            steering = false;
            if (bot == null) return;
            EntityControls c = bot.ServerControls;
            c.Forward = false;
            c.Jump = false;
            c.Sneak = false;
            c.Sprint = false;
            c.WalkVector.Set(0, 0, 0);
            c.FlyVector.Set(0, 0, 0);
        }

        // ---- water ----

        bool InDeepWater() => bot.Swimming || (bot.FeetInLiquid && !bot.OnGround);

        float OxygenShare()
        {
            EntityBehaviorBreathe b = bot.GetBehavior<EntityBehaviorBreathe>();
            return b == null || b.MaxOxygen <= 0 ? 1f : b.Oxygen / b.MaxOxygen;
        }

        bool treading, surfacing;
        double surfaceSince, surfaceAgain;
        BlockPos surfaceBank;

        /// <summary>
        /// Every tick, before the work: short of air with the head under water, the body comes up for it as a player does,
        /// whatever the work; that waits meanwhile (18.10 e298: Богумила dug cattail roots on the pond's floor, e299: a
        /// craft that replaced her swim out left her standing on the bottom — «died (Suffocation)» both; treading water
        /// only held a body that was swimming). True while it rises.
        /// </summary>
        bool AirReflex()
        {
            if (bot == null || !bot.Alive || steering) return false;      // a swim steers itself up for air (SwimTo)
            EntityBehaviorBreathe b = bot.GetBehavior<EntityBehaviorBreathe>();
            if (b == null) return false;
            double eye = bot.ServerPos.Y + (bot.Swimming ? bot.Properties.SwimmingEyeHeight : bot.Properties.EyeHeight);
            Block at = sapi.World.BlockAccessor.GetBlock(new BlockPos((int)Math.Floor(bot.ServerPos.X), (int)Math.Floor(eye), (int)Math.Floor(bot.ServerPos.Z), 0), BlockLayersAccess.Fluid);
            bool under = at != null && at.Id != 0 && at.IsLiquid() && !b.HasAir;
            if (!surfacing && !(under && OxygenShare() < 0.55f && Seconds >= surfaceAgain)) return false;
            EntityControls c = bot.ServerControls;
            if (surfacing && under && Seconds - surfaceSince > 40)
            {
                // No way up found (no ice to break, no open water within 16, no bank): the work's own way out, a while.
                surfacing = false;
                surfaceAgain = Seconds + 20;
                c.Jump = false;
                c.FlyVector.Set(0, 0, 0);
                Log("could not come up for air at " + P(bot.ServerPos.AsBlockPos) + " in 40 s");
                return false;
            }
            if (!under && (!InDeepWater() || OxygenShare() > 0.95f || surfaceBank == null))
            {
                // Out (or up with the air back): treading water holds it there (TreadWater), the work goes on.
                surfacing = false;
                c.Jump = false;
                c.FlyVector.Set(0, 0, 0);
                Log("came up for air at " + P(bot.ServerPos.AsBlockPos));
                return false;
            }
            if (!surfacing)
            {
                surfacing = true;
                surfaceSince = Seconds;
                bot.wppathTraverser.Stop();
                bot.linepathTraverser.Stop();
                // Up, and to the nearest bank one climbs out on: a body on the bottom does not float up (19.10 W5 on the copy:
                // up alone, it stood on the pond's floor at 114 and lost 6 hp), it walks out along the bottom as the floor rises.
                surfaceBank = NearestBank(bot.ServerPos.XYZ, new List<BlockPos>());
                if (job != null) Progress("out of air under water at " + P(bot.ServerPos.AsBlockPos) + ": up for it first"
                    + (surfaceBank != null ? ", to the bank at " + P(surfaceBank) : ""));
            }
            // Ice or a roof of rock over the water: the ice broken overhead, or to open water (Swim.cs; 22.10 the lakes froze).
            Vec3d capAim = null;
            if (under)
            {
                string said;
                capAim = CappedAirWay(out said);
                if (said != null && job != null) Progress(said);
            }
            double dx = 0, dz = 0;
            if (capAim != null || surfaceBank != null)
            {
                Vec3d aim = capAim ?? Center(surfaceBank);
                dx = aim.X - bot.ServerPos.X;
                dz = aim.Z - bot.ServerPos.Z;
                double len = Math.Sqrt(dx * dx + dz * dz);
                if (len > 0.3) { dx /= len; dz /= len; bot.ServerPos.Yaw = (float)Math.Atan2(dx, dz); }
                else dx = dz = 0;
            }
            c.Forward = true;
            c.Sneak = false;
            c.WalkVector.Set(dx * WalkSpeed, 0, dz * WalkSpeed);
            c.FlyVector.Set(dx * WalkSpeed, 0.07, dz * WalkSpeed);
            c.Jump = bot.CollidedHorizontally || dx == 0 && dz == 0;
            // The stroke itself, as a swimmer's kick (the controls alone left a body on the pond's floor where it stood,
            // 19.10 W5): up and towards the bank.
            var m = bot.ServerPos;
            m.Motion.Y = Math.Max(m.Motion.Y, 0.04);
            if (dx != 0 || dz != 0)
            {
                m.Motion.X = dx * 0.03;
                m.Motion.Z = dz * 0.03;
            }
            return true;
        }

        bool edgeHeld;
        double edgeSaid, edgeAtTime = -1e9;
        BlockPos edgeAt;

        /// <summary>
        /// Every tick: walking with a drop of more than four blocks just ahead (no ground under the next step: a cliff, the
        /// mouth of a cave), the body sneaks, as a player holds the key at an edge — the game's physics then keeps it on the
        /// ground (19.10: Твердислав, walking on from the top of his own pillar towards the boulders on the cliff, went into
        /// the cave's mouth 504781 514946 — 18 blocks down, twice, «died (Gravity)»). A drop of up to three is a walker's
        /// step and stays one; the controllers that move the body themselves (ladders, columns, swimming) are left alone.
        /// </summary>
        void EdgeGuard()
        {
            if (bot == null || !bot.Alive || steering) { edgeHeld = false; return; }
            EntityControls c = bot.ServerControls;
            double vx = c.WalkVector.X, vz = c.WalkVector.Z, len = Math.Sqrt(vx * vx + vz * vz);
            bool deadly = false;
            if (bot.OnGround && len > 1e-4 && !InDeepWater())
            {
                int feet = (int)Math.Floor(bot.ServerPos.Y + 0.01);
                // No further than where the walk ends: a precise step (a winding stair's, 0.15) stops short of what lies
                // past it (Железный Брод №25: a step down the stair over a cave «not walkable: an edge with a drop of more
                // than four blocks» — the look 0.85 ahead went past the step's middle into the hollow beyond).
                Vec3d end = bot.wppathTraverser.Active ? bot.wppathTraverser.CurrentTarget
                    : bot.linepathTraverser.Active ? bot.linepathTraverser.CurrentTarget : null;
                double reach = end == null ? double.MaxValue : HorizDist(bot.ServerPos.XYZ, end);
                foreach (double look in new[] { 0.45, 0.85 })
                {
                    double ahead = Math.Min(look, reach);
                    double ax = bot.ServerPos.X + vx / len * ahead, az = bot.ServerPos.Z + vz / len * ahead;
                    int x = (int)Math.Floor(ax), z = (int)Math.Floor(az);
                    if (x == (int)Math.Floor(bot.ServerPos.X) && z == (int)Math.Floor(bot.ServerPos.Z)) continue;
                    if (EdgeGround(x, feet, z)) continue;
                    // The feet still on a block there: the body does not fall while any part of it bears on one, as a
                    // player's does not (13.11 «Проба» e51: Лука's way to the hunt went diagonally past the corner of a pit
                    // five deep, 48809 60771; the look 0.45 ahead, a hair off the diagonal, fell into the pit's corner cell
                    // while the body passed over the blocks beside it — «an edge with a drop … not walking off it», caught,
                    // a step back and the same way again, four to six times a walk).
                    bool bears = false;
                    for (int i = 0; i < 4 && !bears; i++)
                    {
                        int cx = (int)Math.Floor(ax + (i % 2 == 0 ? -EdgeFeet : EdgeFeet)), cz = (int)Math.Floor(az + (i < 2 ? -EdgeFeet : EdgeFeet));
                        if (cx == x && cz == z) continue;
                        bears = EdgeGround(cx, feet, cz);
                    }
                    if (!bears)
                    {
                        deadly = true;
                        break;
                    }
                }
            }
            if (deadly)
            {
                edgeAt = bot.ServerPos.AsBlockPos;          // for the walk's failure to name (Skills.cs WayHint)
                edgeAtTime = Seconds;
                if (!edgeHeld) Linger(FeetCell(bot.ServerPos.XYZ), EdgeSeconds);     // the next way keeps off it if it can (Linger.cs)
                // Sneaking alone did not hold it (21.10 lab: Марфа «an edge … not walking off it» at 512297 151, 13 lower
                // 4 s later and dead; again on the stand on her slope rebuilt): the game holds a sneaking body at an edge
                // only on the ground and not rising (the stand's trace: sneak True, then off it, over a birch's crown). So
                // no jump, and the walker itself stopped (it sets its step again every tick): the walk fails there, and the
                // steps take the way down (a column, a cut, a jump it lives through). A ridge one block wide may stop it
                // short too: a failed walk, never a death.
                if (bot.wppathTraverser.Active) bot.wppathTraverser.Stop();
                if (bot.linepathTraverser.Active) bot.linepathTraverser.Stop();
                c.WalkVector.Set(0, 0, 0);
                c.Forward = false;
                c.Sneak = true;
                c.Jump = false;
                if (!edgeHeld && job != null && Seconds - edgeSaid > 20)
                {
                    edgeSaid = Seconds;
                    Progress("an edge with a drop of more than four blocks at " + P(bot.ServerPos.AsBlockPos) + ": not walking off it");
                }
                edgeHeld = true;
            }
            else if (edgeHeld && len < 1e-4 && bot.OnGround)
            {
                // still at the edge, the step it was stopped from not given again yet: still held (on the stand the hold let
                // go the next tick — the walk stopped, «no edge ahead» — and the walker's next step went over it unsneaking)
                c.Sneak = true;
            }
            else if (edgeHeld)
            {
                c.Sneak = false;
                edgeHeld = false;
            }
        }

        const double EdgeFeet = 0.2;            // half the feet's width counted as bearing (the body's box is 0.6 across)

        /// <summary>A floor in the column (x, z) down to four under the feet, a block to step up on, or water to swim in.</summary>
        bool EdgeGround(int x, int feet, int z)
        {
            for (int dy = 1; dy <= 5; dy++)
            {
                var p = new BlockPos(x, feet - dy, z, 0);
                if (!Free(p) || dy == 1 && !Free(p.UpCopy())) return true;      // a floor down to four under, or a block to step up on
                // Water down there is no drop: one swims in it (25.10 eng-voda: a lake or a river deeper than four
                // stopped the walk at its bank — «an edge with a drop», a river a wall). Lava is one.
                if (SwimWater(p)) return true;
            }
            return false;
        }

        const double DropDrift = 0.01;         // a careful step off an edge: at most this much on per 1/60 s (0.6 m/s)
        Vec3d footing;                          // where the feet last stood on the ground (DropStraight; FallDear)

        /// <summary>
        /// Before each physics step: walked off an edge over a drop of two or more, the body goes down into the cell just past
        /// the edge, as a careful walker steps off — not on at the walk's pace over the lower cells beyond. 07.11 «Железный
        /// Брод» №52, the hillside south-west of the village, each cell 2–4 lower than the one before, each a drop the ways
        /// take (the game's search up to four, the land's three): at 3.5 m/s the body flew over three or four of them in one
        /// fall — Будимир 129 → 118 (−5.5), Тихомир 144 → 134 (−4.4) and 124 → 117 (−2.0); EdgeGuard looks a cell ahead and
        /// saw a drop of four at most. In the air the step is no longer pressed and the pace it had let go of, so the fall is
        /// that one cell's drop; a step down of one is walked on as before.
        /// </summary>
        void DropStraight()
        {
            if (bot == null || !bot.Alive)
            {
                footing = null;
                return;
            }
            EntityPos pos = bot.ServerPos;
            if (bot.OnGround)
            {
                if (footing == null) footing = new Vec3d();
                footing.Set(pos.X, pos.Y, pos.Z);
                return;
            }
            if (footing == null || steering || bot.Swimming || bot.FeetInLiquid) return;
            EntityControls c = bot.ServerControls;
            if (c.IsClimbing || !bot.wppathTraverser.Active && !bot.linepathTraverser.Active) return;
            if (pos.Motion.Y > 0 || pos.Y > footing.Y + 0.001) return;     // a jump up a step, not a way down
            int feet = (int)Math.Floor(footing.Y + 0.01), x = (int)Math.Floor(pos.X), z = (int)Math.Floor(pos.Z);
            if (!Free(new BlockPos(x, feet - 1, z, 0)) || !Free(new BlockPos(x, feet - 2, z, 0))) return;     // a step down of one
            c.WalkVector.X = 0;
            c.WalkVector.Z = 0;
            double h = Math.Sqrt(pos.Motion.X * pos.Motion.X + pos.Motion.Z * pos.Motion.Z);
            if (h > DropDrift)
            {
                pos.Motion.X *= DropDrift / h;
                pos.Motion.Z *= DropDrift / h;
            }
        }

        /// <summary>
        /// A fall that hurt (Wounds.cs): from where the feet left the ground to where they landed, every cell between dear to
        /// the next ways (Linger.cs), as a place the body was caught at three times — a way round is taken when there is one
        /// (Брод №52: Тихомир fell twice on the one hillside within 6 s), none barred.
        /// </summary>
        void FallDear()
        {
            if (bot == null || footing == null) return;
            Vec3d b = bot.ServerPos.XYZ, a = HorizDist(footing, b) > 8 ? b : footing;     // far: put there, not walked off
            int ya = (int)Math.Floor(a.Y + 0.01), yb = (int)Math.Floor(b.Y + 0.01);
            int n = Math.Max(1, (int)Math.Ceiling(HorizDist(a, b) / 0.5));
            var done = new HashSet<long>();
            for (int i = 0; i <= n; i++)
            {
                double f = (double)i / n;
                int x = (int)Math.Floor(a.X + (b.X - a.X) * f), z = (int)Math.Floor(a.Z + (b.Z - a.Z) * f);
                for (int y = Math.Min(ya, yb); y <= Math.Max(ya, yb); y++)
                    if (done.Add(LingerKey(x, y, z))) Linger(new BlockPos(x, y, z, 0), 0, 3);
            }
            Emit(Ev("bot", "msg", "fell " + (ya - yb) + " from " + P(a) + " to " + P(b) + ": the way down there is dear to my walks now"));
        }

        /// <summary>
        /// Every tick: idle in deep water the bot would sink and drown, so it treads water (as a player holds a
        /// key) whenever nothing else steers it.
        /// </summary>
        void TreadWater()
        {
            if (bot != null) CountSwim();               // how much of a walk was swum (Swim.cs)
            if (bot == null || !bot.Alive || steering) return;
            bool walking = bot.wppathTraverser.Active || bot.linepathTraverser.Active;
            if (bot.Swimming && !walking)
            {
                EntityControls c = bot.ServerControls;
                c.Forward = true;
                c.WalkVector.Set(0, 0, 0);
                c.FlyVector.Set(0, OxygenShare() < 0.6f ? 0.05 : 0.03, 0);
                treading = true;
            }
            else if (treading)
            {
                treading = false;
                if (!walking)
                {
                    bot.ServerControls.Forward = false;
                    bot.ServerControls.FlyVector.Set(0, 0, 0);
                }
            }
        }

        /// <summary>
        /// Swims towards the target, head above water, up and over a bank it bumps into. Done on firm ground (ashore
        /// anywhere, the walk goes on from there) or within near of the target.
        /// </summary>
        IEnumerable<object> SwimTo(Vec3d target, double near, double timeout)
        {
            TakeControls();
            // Ashore first, as a player does: the bank nearest that one climbs out on, on the side of the target — not
            // straight at a target across the water or along a bank too high (18.10 e261 Вышата: 3 minutes «swimming
            // towards» 11 blocks, a block in 12 s pressed along the bank, a way on foot found before it).
            // A goal on the water itself (a spot of a pond, a block under it) is reached swimming over it, not from a bank
            // (18.–19.10 Смоляной Бор: «cannot swim closer to 504760.5 112 514929.5 (0.01 m left): no bank…» — the goal the
            // pond's floor under the body, six walks so).
            bool wet = WetGoal(target);
            var bad = new List<BlockPos>();
            string along = null;
            BlockPos bank = !wet && HorizDist(bot.ServerPos.XYZ, target) > near + 1 ? BankNear(target, bad, out along) : null;
            Vec3d aim = bank != null ? Center(bank) : target;
            double start = Seconds, lastGain = Seconds, best = HorizDist(bot.ServerPos.XYZ, aim);
            Progress(along ?? "swimming towards " + P(aim) + (bank != null ? " (the bank nearest on the way)" : wet ? " (a place on the water)" : ""));
            try
            {
                while (true)
                {
                    double d = HorizDist(bot.ServerPos.XYZ, target), da = HorizDist(bot.ServerPos.XYZ, aim);
                    if (!InDeepWater() && (bot.OnGround || d <= near)) break;
                    if (wet && d <= Math.Max(near, 1.0)) break;                  // over the place, swimming
                    if (da < best - 0.5)
                    {
                        best = da;
                        lastGain = Seconds;
                    }
                    if (bank != null && Seconds - lastGain > 6)
                    {
                        // Not to be got onto (too high from the water, a wall of reeds): the next bank, along the shore.
                        bad.Add(bank);
                        bank = BankNear(target, bad, out along);
                        aim = bank != null ? Center(bank) : target;
                        best = HorizDist(bot.ServerPos.XYZ, aim);
                        lastGain = Seconds;
                        Progress(along ?? "swimming towards " + P(aim) + (bank != null ? " (another bank: that one too high to climb out on)" : ""));
                    }
                    if (Seconds - lastGain > 12) throw new TaskFail(SwimFail(target, d));
                    if (Seconds - start > timeout) throw new TaskFail("swimming to " + P(target) + " took too long");
                    // Short of air under ice or a roof of rock, or ice right over the head: through the ice, or to open water (Swim.cs).
                    Vec3d to = aim;
                    if (ShortOfAirUnder() || IceOverHead())
                    {
                        string said;
                        Vec3d air = CappedAirWay(out said);
                        if (said != null) Progress(said);
                        if (air != null) to = air;
                    }
                    EntityControls c = bot.ServerControls;
                    double dx = to.X - bot.ServerPos.X, dz = to.Z - bot.ServerPos.Z, len = Math.Sqrt(dx * dx + dz * dz);
                    if (len > 0.01)
                    {
                        dx /= len;
                        dz /= len;
                    }
                    if (bank == null && to == aim && d <= near || len < 0.3) dx = dz = 0;
                    c.Forward = true;
                    c.Sneak = false;
                    c.WalkVector.Set(dx * WalkSpeed, 0, dz * WalkSpeed);
                    double up = OxygenShare() < 0.5f ? 0.05 : 0.03;               // short of air: up first
                    c.FlyVector.Set(dx * WalkSpeed, bot.CollidedHorizontally ? 0.05 : up, dz * WalkSpeed);
                    c.Jump = bot.CollidedHorizontally;                            // a bank: up and over it
                    if (len > 0.01) bot.ServerPos.Yaw = (float)Math.Atan2(dx, dz);
                    yield return null;
                }
            }
            finally
            {
                ReleaseControls();
            }
        }

        /// <summary>
        /// The bank to climb out on: a cell one stands in, next to the water, no higher than a block over its surface,
        /// within R blocks — the nearest, with the way to the target after it counted half; none of `bad`.
        /// </summary>
        BlockPos NearestBank(Vec3d target, List<BlockPos> bad, int R = 12)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var here = bot.ServerPos.AsBlockPos;
            // The water's top over the bot, whether it swims at the top or is pushed along the bottom.
            int surface = here.Y;
            for (int k = -1; k < 8; k++)
            {
                Block fl = ba.GetBlock(new BlockPos(here.X, here.Y + k, here.Z, 0), BlockLayersAccess.Fluid);
                if (fl != null && fl.Id != 0 && fl.IsLiquid()) surface = here.Y + k;
                else if (k > 0 && surface >= here.Y) break;
            }
            BlockPos best = null;
            double bestCost = double.MaxValue;
            for (int dx = -R; dx <= R; dx++)
            {
                for (int dz = -R; dz <= R; dz++)
                {
                    if (dx * dx + dz * dz > R * R) continue;
                    for (int y = surface; y <= surface + 2; y++)
                    {
                        var p = new BlockPos(here.X + dx, y, here.Z + dz, 0);
                        Block pf = ba.GetBlock(p, BlockLayersAccess.Fluid);
                        if (pf != null && pf.Id != 0 && pf.IsLiquid()) continue;
                        if (!Standable(p)) continue;
                        bool byWater = false;
                        foreach (BlockFacing f in BlockFacing.HORIZONTALS)
                        {
                            for (int dy = -1; dy <= 0 && !byWater; dy++)
                            {
                                Block w = ba.GetBlock(p.AddCopy(f).Add(0, dy, 0), BlockLayersAccess.Fluid);
                                if (w != null && w.Id != 0 && w.IsLiquid()) byWater = true;
                            }
                        }
                        if (!byWater) continue;
                        bool isBad = false;
                        foreach (BlockPos b in bad) if (Math.Abs(b.X - p.X) <= 1 && Math.Abs(b.Z - p.Z) <= 1) isBad = true;
                        if (isBad) continue;
                        double c = Math.Sqrt(dx * dx + dz * dz) + 0.5 * HorizDist(Center(p), target);
                        if (c < bestCost)
                        {
                            bestCost = c;
                            best = p;
                        }
                        break;                                  // the lowest standing cell of the column
                    }
                }
            }
            return best;
        }

        /// <summary>
        /// Out of water a block deep (a watering hole, a ditch): forward and up with a jump towards where the way goes, as
        /// a player presses jump against the edge. Done when the feet are out of the water (and a little on), or after 2 s.
        /// </summary>
        IEnumerable<object> JumpOut(Vec3d toward)
        {
            TakeControls();
            double until = Seconds + 2;
            try
            {
                while (Seconds < until && InWater())
                {
                    EntityControls c = bot.ServerControls;
                    double dx = toward.X - bot.ServerPos.X, dz = toward.Z - bot.ServerPos.Z, len = Math.Sqrt(dx * dx + dz * dz);
                    if (len > 0.01)
                    {
                        dx /= len;
                        dz /= len;
                        bot.ServerPos.Yaw = (float)Math.Atan2(dx, dz);
                    }
                    c.Forward = true;
                    c.WalkVector.Set(dx * WalkSpeed, 0, dz * WalkSpeed);
                    c.FlyVector.Set(dx * WalkSpeed, 0.06, dz * WalkSpeed);
                    c.Jump = true;
                    yield return null;
                }
                double on = Seconds + 0.4;                  // onto the edge, clear of the hole
                while (Seconds < on)
                {
                    bot.ServerControls.Jump = false;
                    yield return null;
                }
            }
            finally
            {
                ReleaseControls();
            }
        }

        // ---- ladders ----

        bool IsLadder(BlockPos p)
        {
            Block b = sapi.World.BlockAccessor.GetBlock(p, BlockLayersAccess.Solid);
            return b != null && b.Id != 0 && b.IsClimbable(p);
        }

        /// <summary>The step from a ladder cell towards the wall it hangs on: the thin side of its box.</summary>
        Vec3i LadderWall(BlockPos p)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Cuboidf[] boxes = ba.GetBlock(p, BlockLayersAccess.Solid).GetCollisionBoxes(ba, p);
            if (boxes == null || boxes.Length == 0) return new Vec3i(0, 0, 0);
            Cuboidf c = boxes[0];
            if (c.X2 - c.X1 < 0.5) return new Vec3i((c.X1 + c.X2) / 2 < 0.5 ? -1 : 1, 0, 0);
            if (c.Z2 - c.Z1 < 0.5) return new Vec3i(0, 0, (c.Z1 + c.Z2) / 2 < 0.5 ? -1 : 1);
            return new Vec3i(0, 0, 0);
        }

        /// <summary>A ladder column: x, z, the lowest and highest ladder cell, the wall side, and where one gets off at the top.</summary>
        class Ladder
        {
            public int X, Z, Bottom, Top;
            public Vec3i Wall;
            public BlockPos Landing;            // feet cell beside the top, on firm ground
            public BlockPos Foot => new BlockPos(X, Bottom, Z, 0);
        }

        Ladder LadderAt(BlockPos any)
        {
            if (!IsLadder(any)) return null;
            var l = new Ladder { X = any.X, Z = any.Z, Bottom = any.Y, Top = any.Y };
            while (l.Bottom > 1 && IsLadder(new BlockPos(l.X, l.Bottom - 1, l.Z, 0))) l.Bottom--;
            while (IsLadder(new BlockPos(l.X, l.Top + 1, l.Z, 0))) l.Top++;
            l.Wall = LadderWall(new BlockPos(l.X, l.Top, l.Z, 0));
            // Off at the top: onto the wall it hangs on first, else any side with firm ground.
            var tops = new List<BlockPos>();
            tops.Add(new BlockPos(l.X + l.Wall.X, l.Top + 1, l.Z + l.Wall.Z, 0));
            foreach (BlockFacing f in BlockFacing.HORIZONTALS) tops.Add(new BlockPos(l.X + f.Normali.X, l.Top + 1, l.Z + f.Normali.Z, 0));
            foreach (BlockPos t in tops)
            {
                // A ladder/fence has collision boxes but is not a floor to stand on.
                if (Standable(t) && FullCube(sapi.World.BlockAccessor.GetBlock(t.DownCopy(), BlockLayersAccess.Solid)))
                {
                    l.Landing = t;
                    break;
                }
            }
            return l;
        }

        /// <summary>The ladder columns around: by their lowest cell, the nearest first.</summary>
        List<Ladder> LaddersAround(Vec3d around, int r, int vr)
        {
            var list = new List<Ladder>();
            var seen = new HashSet<long>();
            foreach (BlockPos p in FindBlocks(around, r, vr, b => b.Climbable, 400))
            {
                if (seen.Contains(((long)p.X << 32) ^ p.Z) || !IsLadder(p)) continue;
                Ladder l = LadderAt(p);
                if (l == null) continue;
                seen.Add(((long)l.X << 32) ^ l.Z);
                if (l.Top - l.Bottom >= 1 || l.Landing != null) list.Add(l);
            }
            return list;
        }

        /// <summary>
        /// Up or down a ladder column as a player climbs: up by walking into the rungs, down sneaking (no jump on a
        /// ladder: one jumps off it), off at the top onto the landing. No progress for a few seconds means something
        /// blocks the way (a closed trapdoor, a block).
        /// </summary>
        IEnumerable<object> Climb(Ladder l, bool up)
        {
            var hold = new Vec3d(l.X + 0.5 - 0.05 * l.Wall.X, 0, l.Z + 0.5 - 0.05 * l.Wall.Z);
            float yaw = (float)Math.Atan2(l.Wall.X, l.Wall.Z);
            if (up)
            {
                if (l.Landing == null) throw new TaskFail("nowhere to get off at the top of the ladder: a firm landing is needed");
                // Already beside/on this column: resume at this height, never demand a walk to its bottom. A ladder that
                // ends a block over the floor (19.10 Инженер 5: Нарам in the cellar of village 1, the rungs from 113, the
                // floor 112 under a layer of snow — «stuck on the way» to a foot in the air) is caught with a jump.
                Vec3d at = bot.ServerPos.XYZ;
                bool beside = HorizDist(at, hold) <= 1.35 && at.Y >= l.Bottom - 1.3 && at.Y <= l.Top + 1.3;
                if (!beside)
                {
                    BlockPos foot = Standable(l.Foot) ? l.Foot : l.Foot.DownCopy();
                    foreach (object s in WalkTo(new Vec3d(foot.X + 0.5, foot.Y, foot.Z + 0.5), 1.2)) yield return s;
                }
            }
            else
            {
                if (l.Landing == null) throw new TaskFail("no place to get onto the ladder at " + l.X + " " + l.Top + " " + l.Z + " from above");
                foreach (object s in WalkTo(new Vec3d(l.Landing.X + 0.5, l.Landing.Y, l.Landing.Z + 0.5), 0.6)) yield return s;
            }
            Progress("climbing " + (up ? "up" : "down") + " the ladder at " + l.X + " " + l.Bottom + ".." + l.Top + " " + l.Z);
            TakeControls();
            try
            {
                EntityControls c = bot.ServerControls;
                double lastY = bot.ServerPos.Y, lastMove = Seconds, start = Seconds;
                int nudges = 0;
                bool onIt = false;
                while (true)
                {
                    double y = bot.ServerPos.Y;
                    if (Math.Abs(y - lastY) > 0.05 || (!onIt && HorizDist(bot.ServerPos.XYZ, hold) > 0.2))
                    {
                        if (Math.Abs(y - lastY) > 0.05) lastY = y;
                        lastMove = Seconds;
                    }
                    if (Seconds - start > 20 + (l.Top - l.Bottom) * 2) throw new TaskFail("the ladder took too long: something in the way at " + N(y));
                    double px = hold.X - bot.ServerPos.X, pz = hold.Z - bot.ServerPos.Z;
                    c.Forward = true;
                    c.Jump = false;
                    c.Sprint = false;
                    bot.ServerPos.Yaw = yaw;
                    if (up)
                    {
                        // Over the top: on to the landing, then done once standing there.
                        if (y >= l.Top + 0.95)
                        {
                            BlockPos land = l.Landing;
                            if (land == null) throw new TaskFail("nowhere to get off at the top of the ladder");
                            if (bot.OnGround && HorizDist(bot.ServerPos.XYZ, new Vec3d(land.X + 0.5, 0, land.Z + 0.5)) < 0.25) break;
                            double lx = land.X + 0.5 - bot.ServerPos.X, lz = land.Z + 0.5 - bot.ServerPos.Z, ll = Math.Max(0.01, Math.Sqrt(lx * lx + lz * lz));
                            c.Sneak = false;
                            c.WalkVector.Set(lx / ll * 0.025, bot.OnGround ? 0 : 0.01, lz / ll * 0.025);
                        }
                        else
                        {
                            onIt = onIt || c.IsClimbing;
                            c.Sneak = false;
                            c.Jump = !onIt && bot.OnGround && y < l.Bottom - 0.05;          // up to rungs that start over the floor
                            bool last = y >= l.Top - 0.1;
                            double wx = last ? l.Wall.X * 0.02 : GameMath.Clamp(px * 0.3, -0.015, 0.015);
                            double wz = last ? l.Wall.Z * 0.02 : GameMath.Clamp(pz * 0.3, -0.015, 0.015);
                            c.WalkVector.Set(wx, GameMath.Clamp(0.1 * (l.Top + 1.1 - y), 0.01, 0.04), wz);
                        }
                    }
                    else
                    {
                        if (y <= l.Bottom + 0.1 && (bot.OnGround || c.IsClimbing || Seconds - lastMove > 0.6)) break;     // on the floor at the foot
                        onIt = onIt || c.IsClimbing;
                        // Into the shaft over the top rung first (not sneaking: that stops one at an edge), then down.
                        c.Sneak = onIt;
                        c.WalkVector.Set(GameMath.Clamp(px * 0.3, -0.02, 0.02), onIt ? -0.035 : 0, GameMath.Clamp(pz * 0.3, -0.02, 0.02));
                    }
                    if (Seconds - lastMove > 2.5)
                    {
                        if (up && y >= l.Top + 0.5 && nudges < 3 && l.Landing != null)
                        {
                            // Hanging at the lip: a push towards the landing, as a player leans onto it.
                            bot.ServerPos.Motion.Add((l.Landing.X - l.X) * 0.04, 0.02, (l.Landing.Z - l.Z) * 0.04);
                            nudges++;
                            lastMove = Seconds;
                        }
                        else throw new TaskFail("stuck on the ladder at " + l.X + " " + N(y) + " " + l.Z + ": something blocks the way " + (up ? "up" : "down"));
                    }
                    yield return null;
                }
            }
            finally
            {
                ReleaseControls();
            }
            if (up)
            {
                bot.ServerPos.Motion.X = 0;
                bot.ServerPos.Motion.Z = 0;
                yield return 0.6;
                Vec3d land = new Vec3d(l.Landing.X + 0.5, l.Landing.Y, l.Landing.Z + 0.5);
                if (!bot.OnGround || HorizDist(bot.ServerPos.XYZ, land) > 0.4 || Math.Abs(bot.ServerPos.Y - land.Y) > 0.6)
                    throw new TaskFail("stuck on the ladder: not safely off yet at " + P(bot.ServerPos.XYZ) + ": retry climb up from this height");
            }
        }

        /// <summary>
        /// A ladder that joins the bot's level to the target's when no walk does: a way to its foot and from its top
        /// (going up), or the other way round. The shortest such detour, or null.
        /// </summary>
        Ladder LadderRoute(Vec3d from, Vec3d to, out bool up)
        {
            up = to.Y > from.Y;
            var mid = new Vec3d((from.X + to.X) / 2, (from.Y + to.Y) / 2, (from.Z + to.Z) / 2);
            int r = (int)Math.Min(40, Math.Max(16, HorizDist(from, to) / 2 + 12));
            int vr = (int)Math.Min(32, Math.Abs(to.Y - from.Y) / 2 + 8);
            Ladder best = null;
            double bestCost = double.MaxValue;
            int tried = 0;
            foreach (Ladder l in LaddersAround(mid, r, vr))
            {
                if (l.Landing == null) continue;
                if (++tried > 12 || !SearchBudgetLeft) break;
                var foot = new Vec3d(l.X + 0.5, l.Bottom, l.Z + 0.5);
                var land = new Vec3d(l.Landing.X + 0.5, l.Landing.Y, l.Landing.Z + 0.5);
                // Leaving a pit can require going UP even when home is below the rim.
                foreach (bool climbUp in new[] { true, false })
                {
                    Vec3d enter = climbUp ? foot : land, leave = climbUp ? land : foot;
                    bool onColumn = climbUp && HorizDist(from, foot) <= 1.35 && from.Y >= l.Bottom - 1.3 && from.Y < l.Top + 0.95;
                    if (onColumn) enter = from;
                    double cost = from.DistanceTo(enter) + Math.Abs(leave.Y - enter.Y) + leave.DistanceTo(to);
                    if (cost >= bestCost) continue;
                    if ((!onColumn && !ReachableTrial(from, enter)) || !(leave.DistanceTo(to) < 1.6 || PathExists(leave, to, 1, TrialDepth))) continue;
                    best = l;
                    up = climbUp;
                    bestCost = cost;
                }
            }
            return best;
        }

        /// <summary>climb up|down: the nearest ladder (or the one at x,z) all the way, and off at the other end.</summary>
        IEnumerable<object> ClimbSkill(JObject o)
        {
            string dir = ((string)o["dir"] ?? (string)o["what"] ?? "up").ToLowerInvariant();
            bool up = dir != "down";
            Ladder l = null;
            if (o["x"] != null && o["z"] != null)
            {
                int x = (int)o["x"], z = (int)o["z"];
                int y0 = o["y"] != null ? (int)o["y"] : (int)bot.ServerPos.Y;
                for (int dy = -12; dy <= 12 && l == null; dy++) if (IsLadder(new BlockPos(x, y0 + dy, z, 0))) l = LadderAt(new BlockPos(x, y0 + dy, z, 0));
                if (l == null) throw new TaskFail("no ladder at " + x + " " + z);
            }
            else
            {
                double best = double.MaxValue;
                foreach (Ladder c in LaddersAround(bot.ServerPos.XYZ, 16, 12))
                {
                    var end = up ? new Vec3d(c.X + 0.5, c.Bottom, c.Z + 0.5) : (c.Landing == null ? null : new Vec3d(c.Landing.X + 0.5, c.Landing.Y, c.Landing.Z + 0.5));
                    if (end == null) continue;
                    double d = end.DistanceTo(bot.ServerPos.XYZ);
                    if (d < best)
                    {
                        best = d;
                        l = c;
                    }
                }
                if (l == null && up && InHole())
                {
                    // No ladder, but down in a hole: out of it as a player climbs out (Pits.cs).
                    var did = new int[2];
                    foreach (object s in ClimbOut(bot.ServerPos.XYZ, did)) yield return s;
                    if (did[0] + did[1] == 0) throw new TaskFail("down in a hole at " + P(bot.ServerPos.XYZ) + " with no ladder within 16 m, and no way to climb out: nothing in my bag to stand on and no soft ground to dig");
                    job.Status = "climbed out of the hole: " + did[0] + " block(s) under my feet, " + did[1] + " dug by hand; now at " + P(bot.ServerPos.XYZ);
                    yield break;
                }
                if (l == null) throw new TaskFail("no ladder within 16 m to climb " + (up ? "up" : "down"));
            }
            foreach (object s in Climb(l, up)) yield return s;
            job.Status = "climbed " + (up ? "up" : "down") + " the ladder at " + l.X + " " + l.Z + "; now at " + P(bot.ServerPos.XYZ);
        }
    }
}
