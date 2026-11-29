using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Config;
using Vintagestory.API.MathTools;
using Vintagestory.API.Server;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// Off a translocator after arriving by it. A static translocator sends whoever stands in it for a few seconds, and the
    /// one at the other end sends them back the same way: a player steps out on arrival. So does the bot, unless a walk of
    /// its own takes it off anyway; the work it is doing goes on (a "wait" in a chain, say).
    /// </summary>
    public partial class ClaudeBotSystem
    {
        Vec3d portalLastPos;
        long portalLastBody = -1;
        double ownJumpUntil;            // the mod's own teleports (tp, place, coming back to life) are no arrival
        double portalStepAt = -1;       // when to step off (a moment after arriving: the arrival settles first)

        /// <summary>Before a teleport of the mod's own.</summary>
        void OwnJump() => ownJumpUntil = Seconds + 3;

        /// <summary>Every job tick: notices an arrival by translocator and steps off it.</summary>
        void PortalTick()
        {
            Vec3d at = bot.ServerPos.XYZ;
            bool jumped = portalLastBody == bot.EntityId && portalLastPos != null
                && HorizDist(at, portalLastPos) > 16 && Seconds > ownJumpUntil;
            portalLastPos = at;
            portalLastBody = bot.EntityId;
            if (jumped && InTranslocator() != null)
            {
                portalStepAt = Seconds + 0.4;
                Log("arrived by translocator at " + P(at));
            }
            if (portalStepAt < 0 || Seconds < portalStepAt) return;
            BlockPos tl = InTranslocator();
            if (tl == null) { portalStepAt = -1; return; }      // off it
            // Walking on already: off it anyway — given a second. Not more: 14.10 Михаил's walk into the translocator was
            // still «active» on arrival, the one look gave up, and in 4 s he was sent back (base ↔ Узловая three times).
            if (bot.wppathTraverser.Active && Seconds < portalStepAt + 1) return;
            portalStepAt = -1;
            StopStroll();
            bot.wppathTraverser.Stop();
            BlockPos cell = FreeCellBeside(tl);
            if (cell == null)
            {
                Log("arrived in a translocator with no free cell beside it");
                return;
            }
            var to = new Vec3d(cell.X + 0.5, cell.Y, cell.Z + 0.5);
            FaceTowards(to.AddCopy(0, 1.5, 0));
            // A straight step: it ends there, or where it gets stuck; a walk of a job right after takes over.
            bot.wppathTraverser.WalkTowards(to, WalkSpeed * 0.8f, 0.25f, () => { }, () => { });
        }

        /// <summary>
        /// The translocator the bot's body is in (any cell the body touches, at the feet or one below), or null. The game
        /// puts an arrival at a corner of the translocator's cell (505495.7 for one at 505496), not in its middle.
        /// </summary>
        BlockPos InTranslocator()
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Vec3d at = bot.ServerPos.XYZ;
            const double r = 0.35;          // half the body and a little
            int fy = (int)Math.Floor(at.Y + 0.01);
            for (int x = (int)Math.Floor(at.X - r); x <= (int)Math.Floor(at.X + r); x++)
            {
                for (int z = (int)Math.Floor(at.Z - r); z <= (int)Math.Floor(at.Z + r); z++)
                {
                    for (int y = fy; y >= fy - 1; y--)
                    {
                        var p = new BlockPos(x, y, z, 0);
                        if (ba.GetBlock(p) is BlockStaticTranslocator) return p;
                    }
                }
            }
            return null;
        }

        /// <summary>
        /// Order "portal" (x,y,z or pos= — the translocator's cell, timeout= 40 s): into it and in it till it sends the bot
        /// (the body some 16 m and more from where it stood), as a player stands in it — not a fixed wait (18.10 e152 Клод:
        /// «goto near 0.3, wait 6» and the game takes 4.4 s of standing in it, counted afresh whenever the server lags: the
        /// leg ended at the same end, «arrival not confirmed», again and again). Pushed off it: back in. Not sent in time:
        /// said so.
        /// </summary>
        IEnumerable<object> PortalSkill(JObject o)
        {
            Vec3d v = TargetOf(o);
            var tl = new BlockPos((int)Math.Floor(v.X), (int)Math.Floor(v.Y), (int)Math.Floor(v.Z), 0);
            IBlockAccessor ba = sapi.World.BlockAccessor;
            // Its land loaded first: one not yet loaded reads as air (19.10 sandbox: Ледовая's, 70 m off and 79 down from
            // the Бор's centre, «no translocator at 504755 37 514955»). The load asked for before the chunk is read: with «not
            // loaded yet» first, a land not loaded at all was never asked for (21.10 e431: Клод 298 m from Ледовая's after
            // the restart, «no translocator» twice in 30 s and not a column loaded).
            int cs = GlobalConstants.ChunkSize, tcx = (int)Math.Floor((double)tl.X / cs), tcz = (int)Math.Floor((double)tl.Z / cs);
            for (int i = 0; i < 120; i++)
            {
                bool loading = LoadArea(tl.X - 2, tl.Z - 2, tl.X + 2, tl.Z + 2) > 0;
                if (!loading && ba.GetChunkAtBlockPos(tl) == null && i % 8 == 0)
                {
                    // Its map there and its blocks not (let go a while ago): asked for again.
                    Keep(tcx, tcz);
                    sapi.WorldManager.LoadChunkColumnPriority(tcx, tcz, new ChunkLoadOptions { KeepLoaded = true });
                }
                if (!loading && ba.GetChunkAtBlockPos(tl) != null
                    && (ba.GetBlock(tl) is BlockStaticTranslocator || ba.GetBlock(tl.DownCopy()) is BlockStaticTranslocator)) break;
                yield return 0.25;
            }
            if (!(ba.GetBlock(tl) is BlockStaticTranslocator) && ba.GetBlock(tl.DownCopy()) is BlockStaticTranslocator) tl = tl.DownCopy();
            if (!(ba.GetBlock(tl) is BlockStaticTranslocator))
                throw new TaskFail("no translocator at " + P(tl) + (ba.GetChunkAtBlockPos(tl) == null ? " (its land did not load in 30 s)" : ""));
            double timeout = Math.Max(10, Math.Min(120, (double?)o["timeout"] ?? 40));
            var inside = new Vec3d(tl.X + 0.5, tl.Y + 0.01, tl.Z + 0.5);
            Vec3d start = bot.ServerPos.XYZ.Clone();
            // The walk into it has a time of its own; the waiting begins in it, the full timeout. 25.10 e481 live 09:36:25 and
            // 10:38:54: Клод's walk to Узловая's took 70 s of the 70 the whole order had, the order said «did not send me in
            // 40 s of standing in it» as the body stepped in — and the game sent it a moment later: at Центральная, his plan
            // and his agent believed him still at Узловая.
            double until = Seconds + timeout + WalkIn;
            double inSince = -1;
            int steps = 0;
            while (Seconds < until)
            {
                if (HorizDist(bot.ServerPos.XYZ, start) > 16 && HorizDist(bot.ServerPos.XYZ, inside) > 16)
                {
                    // Off the one at the other end before the order ends: standing in it, it sends one back in 4 s, and with
                    // no job going PortalTick steps nobody off (19.10 sandbox: Нарам came out at Центральная and was back
                    // at Узловая before his next order, a trip of two translocators).
                    for (int i = 0; i < 6; i++) yield return 0.1;
                    foreach (object s in StepOffTranslocator()) yield return s;
                    job.Status = "through the translocator at " + P(tl) + ": now at " + P(bot.ServerPos.XYZ)
                        + (InTranslocator() != null ? " (still in the one I came out of)" : "");
                    yield break;
                }
                // In this one, not just any: one stands in the one it came out of as the walk to the next one starts. And in
                // its middle, as the game counts it: its platform sends a body that stands on it, not one at the edge of its
                // cell — InTranslocator's «touches it» is the step-off's measure (25.10 e481 live 09:36:39–09:39:22: Клод
                // came out of Узловая's at 511808.3, beside Центральная's 511807, «in the translocator» four orders of 40 s,
                // not sent; walked in from the store at 09:40:33, sent in 7 s).
                BlockPos inNow = InTranslocator();
                Vec3d me = bot.ServerPos.XYZ;
                if (inNow == null || !inNow.Equals(tl) || (int)Math.Floor(me.X) != tl.X || (int)Math.Floor(me.Z) != tl.Z)
                {
                    if (++steps > 6) throw new TaskFail("could not stand in the translocator at " + P(tl) + " (pushed off it again and again)");
                    foreach (object s in WalkTo(inside, 0.3)) yield return s;
                    inSince = -1;
                    continue;
                }
                if (inSince < 0)
                {
                    inSince = Seconds;
                    until = Seconds + timeout;
                    Progress("in the translocator at " + P(tl) + ": waiting to be sent (up to " + (int)timeout + " s)");
                }
                bot.ServerControls.StopAllMovement();
                yield return 0.5;
            }
            // Not sent: off it, so the game does not send it after the order has said it did not (as above).
            foreach (object s in StepOffTranslocator()) yield return s;
            if (inSince < 0)
                throw new TaskFail("did not get into the translocator at " + P(tl) + " in " + (int)(timeout + WalkIn) + " s (the walk to it), now at "
                    + P(bot.ServerPos.XYZ));
            throw new TaskFail("the translocator at " + P(tl) + " did not send me in " + (int)timeout + " s of standing in it "
                + "(not linked or broken? the server's lag resets its count)");
        }

        const double WalkIn = 120;      // seconds for the walk into the translocator of a portal order

        /// <summary>
        /// Off the translocator the body stands in, to a free cell beside it. The game puts an arrival at the edge of its cell
        /// (511808.25 for one at 511807): the cell beside is where it half stands already, so the step goes to its far side,
        /// and a cell farther if the body still touches the translocator.
        /// </summary>
        IEnumerable<object> StepOffTranslocator()
        {
            BlockPos there = InTranslocator();
            BlockPos cell = there == null ? null : FreeCellBeside(there);
            for (int tries = 0; cell != null && tries < 2 && InTranslocator() != null; tries++)
            {
                portalStepAt = -1;
                int sx = Math.Sign(cell.X - there.X), sz = Math.Sign(cell.Z - there.Z);
                var to = new Vec3d(cell.X + 0.5 + 0.2 * sx, cell.Y, cell.Z + 0.5 + 0.2 * sz);
                // A straight step, as PortalTick steps (a walk with a search does not set off from the
                // translocator's cell: 19.10 sandbox, not a block moved).
                StopStroll();
                bot.wppathTraverser.Stop();
                FaceTowards(to.AddCopy(0, 1.5, 0));
                bot.wppathTraverser.WalkTowards(to, WalkSpeed * 0.8f, 0.15f, () => { }, () => { });
                for (int w = 0; w < 25 && InTranslocator() != null; w++) yield return 0.1;
                for (int w = 0; w < 5 && bot.wppathTraverser.Active; w++) yield return 0.1;
                bot.wppathTraverser.Stop();
                var farther = new BlockPos(cell.X + sx, cell.Y, cell.Z + sz, 0);
                if (InTranslocator() != null && Standable(farther) && !(sapi.World.BlockAccessor.GetBlock(farther) is BlockStaticTranslocator)) cell = farther;
            }
        }

        /// <summary>A cell to stand in next to the translocator (sides first, then corners, a step up or down allowed).</summary>
        BlockPos FreeCellBeside(BlockPos tl)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            int[][] around = {
                new[] { 1, 0 }, new[] { -1, 0 }, new[] { 0, 1 }, new[] { 0, -1 },
                new[] { 1, 1 }, new[] { 1, -1 }, new[] { -1, 1 }, new[] { -1, -1 },
            };
            foreach (int dy in new[] { 0, 1, -1 })
            {
                foreach (int[] d in around)
                {
                    var c = new BlockPos(tl.X + d[0], tl.Y + dy, tl.Z + d[1], 0);
                    if (ba.GetBlock(c) is BlockStaticTranslocator || ba.GetBlock(c.DownCopy()) is BlockStaticTranslocator) continue;
                    if (Standable(c) && ba.GetBlock(c, BlockLayersAccess.Fluid).Id == 0) return c;
                }
            }
            return null;
        }
    }
}
