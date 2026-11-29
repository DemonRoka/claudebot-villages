using System;
using System.Collections.Generic;
using System.IO;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Config;
using Vintagestory.API.Datastructures;
using Vintagestory.API.MathTools;

namespace ClaudeBot
{
    /// <summary>
    /// Life between tasks. A bot with nothing to do strolls about its zone (the yard the admin drew on the map in the
    /// panel; with none, a few steps around where its last work ended): an easy walk to a spot a few steps away, a stop,
    /// a look around, and on again a little later. It strolls only while a player is near enough to see it, never opens
    /// doors or wades into water on a stroll, and stops at once for any order, a word to it, or "жди здесь" (it then stays
    /// put until its next work). Idle outside its zone for a while, it walks back into it. Turned off per bot (wander=false).
    /// </summary>
    public partial class ClaudeBotSystem
    {
        const float StrollSpeed = 0.014f;       // an easy pace (a walk is 0.025)

        bool strolling, strollDone, strollStuck, holding, hadWork;
        double strollNext, strollStarted, strollLastGain, strollBest, outsideSince, homeNext;
        Vec3d strollTo, anchor;
        int homeJobs;

        /// <summary>The zone from the list, as x1 &lt;= x2, z1 &lt;= z2; false when there is none.</summary>
        bool ZoneOf(out double x1, out double z1, out double x2, out double z2)
        {
            x1 = z1 = x2 = z2 = 0;
            JArray zn = def == null ? null : def.Zone;
            if (zn == null || zn.Count < 4) return false;
            double a = (double)zn[0], b = (double)zn[1], c = (double)zn[2], d = (double)zn[3];
            x1 = Math.Min(a, c);
            x2 = Math.Max(a, c) + 1;
            z1 = Math.Min(b, d);
            z2 = Math.Max(b, d) + 1;
            return true;
        }

        /// <summary>Called by IdleTick twice a second while the bot has no work.</summary>
        void LifeTick()
        {
            if (bot == null || !bot.Alive || def == null) return;
            if (ReceivingNow)
            {
                StopStroll();
                return;
            }
            if (strolling)
            {
                StrollStep();
                return;
            }
            if (!holding && AshoreWhenIdle()) return;      // nothing to do on the water: to the bank (Swim.cs)
            if (!def.Wander || holding || attention != null || eatUntil > 0) return;
            if (anchor == null) anchor = bot.ServerPos.XYZ.Clone();
            double x1, z1, x2, z2;
            bool zone = ZoneOf(out x1, out z1, out x2, out z2);
            Vec3d at = bot.ServerPos.XYZ;
            if (zone && (at.X < x1 - 2 || at.X > x2 + 2 || at.Z < z1 - 2 || at.Z > z2 + 2))
            {
                // Outside its zone with nothing to do: back home after a while (not at once: it may have just finished there).
                if (outsideSince <= 0) outsideSince = Seconds;
                if (Seconds - outsideSince < 90 || Seconds < homeNext) return;
                homeNext = Seconds + (GoHome(x1, z1, x2, z2) ? 300 : 15);     // the zone still loading: soon again
                return;
            }
            outsideSince = 0;
            if (Seconds < strollNext) return;
            strollNext = Seconds + 20 + sapi.World.Rand.NextDouble() * 25;      // stands a while between strolls
            if (!SomeoneToSee() || !bot.OnGround || InDeepWater()) return;
            if (!zone)
            {
                x1 = anchor.X - 8;
                x2 = anchor.X + 8;
                z1 = anchor.Z - 8;
                z2 = anchor.Z + 8;
            }
            Vec3d to = StrollTarget(x1, z1, x2, z2, zone ? (double?)null : anchor.Y);
            if (to != null) StartStroll(to);
        }

        /// <summary>A player close enough to see the bot (in a sandbox with claudebot-debug.txt, always: for testing).</summary>
        bool SomeoneToSee()
        {
            foreach (IPlayer p in sapi.World.AllOnlinePlayers)
            {
                if (p.Entity != null && p.Entity.ServerPos.DistanceTo(bot.ServerPos.XYZ) < 128) return true;
            }
            return File.Exists(Path.Combine(GamePaths.DataPath, "claudebot-debug.txt"));
        }

        /// <summary>A free spot on the ground of the zone a few steps away, on about the bot's level (and of the place its work
        /// ended: levelY), reachable without doors, not in a translocator. 14.10 Михаил strolled from the forge down into the
        /// cellar a few levels a stroll, into the translocator there, and stood 7 km away at Узловая.</summary>
        Vec3d StrollTarget(double x1, double z1, double x2, double z2, double? levelY = null)
        {
            Random r = sapi.World.Rand;
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Vec3d from = bot.ServerPos.XYZ;
            int baseY = (int)Math.Floor(from.Y + 0.01);
            for (int tries = 0; tries < 10; tries++)
            {
                int x = (int)Math.Floor(x1 + r.NextDouble() * (x2 - x1)), z = (int)Math.Floor(z1 + r.NextDouble() * (z2 - z1));
                double d = HorizDist(from, new Vec3d(x + 0.5, from.Y, z + 0.5));
                if (d < 3 || d > 14) continue;              // a few steps, not across the whole base at once
                BlockPos p = null;
                for (int dy = 2; dy >= -3 && p == null; dy--)
                {
                    var c = new BlockPos(x, baseY + dy, z, 0);
                    if (Standable(c)) p = c;
                }
                if (p == null) continue;
                if (levelY != null && Math.Abs(p.Y - Math.Floor(levelY.Value + 0.01)) > 3) continue;
                if (ba.GetBlock(p) is Vintagestory.GameContent.BlockStaticTranslocator
                    || ba.GetBlock(p.DownCopy()) is Vintagestory.GameContent.BlockStaticTranslocator) continue;
                if (ba.GetBlock(p, BlockLayersAccess.Fluid).Id != 0 || ba.GetBlock(p.DownCopy(), BlockLayersAccess.Fluid).Id != 0) continue;
                var to = new Vec3d(x + 0.5, p.Y, z + 0.5);
                if (!PathExists(from, to, 0)) continue;
                BlockPos door, a, b;
                if (DoorOnPath(from, to, 0, out door, out a, out b)) continue;      // a stroll opens no doors
                return to;
            }
            return null;
        }

        void StartStroll(Vec3d to)
        {
            strollDone = strollStuck = false;
            if (!NavigateRoomy(to, StrollSpeed, () => strollDone = true, () => strollStuck = true, 0)) return;     // Paths.cs
            strolling = true;
            strollTo = to;
            strollStarted = strollLastGain = Seconds;
            strollBest = bot.ServerPos.DistanceTo(to);
        }

        void StrollStep()
        {
            double d = bot.ServerPos.DistanceTo(strollTo);
            if (strollDone || d <= 1.0)
            {
                StopStroll();
                // There: stands, now and then looks around or turns to look somewhere, and later strolls on.
                Random r = sapi.World.Rand;
                strollNext = Seconds + 10 + r.NextDouble() * 25;
                double c = r.NextDouble();
                if (c < 0.3) Emote("lookaround", 3);
                else if (c < 0.6)
                {
                    double a = r.NextDouble() * Math.PI * 2;
                    FaceTowards(bot.ServerPos.XYZ.Add(Math.Sin(a), 0, Math.Cos(a)));
                }
                return;
            }
            if (d < strollBest - 0.3)
            {
                strollBest = d;
                strollLastGain = Seconds;
            }
            if (strollStuck || Seconds - strollLastGain > 6 || Seconds - strollStarted > 40)
            {
                StopStroll();
                strollNext = Seconds + 15;
            }
        }

        void StopStroll()
        {
            if (!strolling) return;
            strolling = false;
            if (bot != null) bot.wppathTraverser.Stop();
        }

        /// <summary>Something wants the bot (an order, a word to it): no stroll for a while.</summary>
        void PauseStroll(double sec)
        {
            StopStroll();
            strollNext = Math.Max(strollNext, Seconds + sec);
        }

        /// <summary>Every job tick: work stops a stroll and ends "wait here"; when work ends, the bot rests, then strolls there.</summary>
        void LifeBeforeJobs()
        {
            bool busy = job != null || queue.Count > 0;
            if (busy)
            {
                StopStroll();
                outsideSince = 0;     // only continuous idle time, never the duration of an expedition or work
                wetIdleSince = 0;     // (and in the water: Swim.cs AshoreWhenIdle)
                holding = false;
                hadWork = true;
                return;
            }
            if (eatUntil > 0) StopStroll();
            if (hadWork && bot != null)
            {
                hadWork = false;
                anchor = bot.ServerPos.XYZ.Clone();
                strollNext = Math.Max(strollNext, Seconds + 30);
            }
        }

        /// <summary>
        /// Back into the zone: an ordinary walk (doors, ladders) as a quiet job of its own, which any order replaces. No
        /// steps built for it (steps=off) and a spot on the level of its spawn point when that lies in the zone: 20.10
        /// e402 Олеся, idle on the hill after a restart, drew 504810 127 514904 — the top of the ground there is a ledge
        /// 10 blocks over the village in the zone's north edge — climbed onto it by two pillars from her bag and stood
        /// there with none left to get down. False while the zone is still being loaded.
        /// </summary>
        bool GoHome(double x1, double z1, double x2, double z2)
        {
            if (LoadArea((int)x1, (int)z1, (int)x2, (int)z2) > 0) return false;     // asked to load: soon again
            Random r = sapi.World.Rand;
            int? level = null;
            ITreeAttribute sp = bot.Attributes.GetTreeAttribute("claudebotSpawn");
            if (sp != null && sp.GetInt("x") >= x1 && sp.GetInt("x") < x2 && sp.GetInt("z") >= z1 && sp.GetInt("z") < z2) level = sp.GetInt("y");
            for (int tries = 0; tries < 20; tries++)
            {
                int x = (int)Math.Floor(x1 + r.NextDouble() * (x2 - x1)), z = (int)Math.Floor(z1 + r.NextDouble() * (z2 - z1));
                int gy;
                Classify(x, z, out gy);
                if (gy <= 0) continue;
                var p = new BlockPos(x, gy + 1, z, 0);
                if (!Standable(p) || sapi.World.BlockAccessor.GetBlock(p, BlockLayersAccess.Fluid).Id != 0) continue;
                if (level != null && Math.Abs(p.Y - level.Value) > 3 && tries < 16) continue;      // a ledge, a roof, a pit: another
                var home = new Vec3d(x + 0.5, p.Y, z + 0.5);
                queue.Add(new BotJob { Id = "idle-home" + (++homeJobs), Verb = "home", Args = new JObject { ["steps"] = "off" }, Steps = HomeSkill(home).GetEnumerator() });
                return true;
            }
            return true;            // no free ground found in it this time: later
        }

        IEnumerable<object> HomeSkill(Vec3d home)
        {
            foreach (object s in WalkTo(home, 1.5)) yield return s;
            job.Status = "back in its zone";
        }
    }
}
