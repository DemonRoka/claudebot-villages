using System;
using System.Collections.Generic;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.MathTools;
using Vintagestory.API.Datastructures;

namespace ClaudeBot
{
    /// <summary>
    /// When a fight can no longer be pressed safely (21.11, the autobattle): the body stops going at the creature and only
    /// gets away, striking while it is on the body, as a player backs off from a bear he cannot beat. No extra speed, reach
    /// or health: the same legs and weapon as the fight. The order then ends with an honest result — got away, killed it
    /// after all, or died — and says why it stopped (CombatMath.UnsafeReason).
    /// </summary>
    public partial class ClaudeBotSystem
    {
        const double CorneredSeconds = 1.0;     // wanting a step out of its reach and finding no footing this long
        const double CorneredGap = 0.5;         // seen cornered no longer ago than this: else it is an old streak
        const double ApproachStall = 20;        // a shooter not closed on by a metre in this long
        const double DisengageClear = 14;       // got away: this far and it no longer after the body
        const double DisengageLongest = 45;

        /// <summary>The largest blow the creature may deal: its melee task's or its shot's damage, or more if it already
        /// struck harder (a difficulty multiplier).</summary>
        double FoeDanger(Fight f) => Math.Max(f.MaxHitTaken, Math.Max(BlowOf(f.Foe), ShotOf(f.Foe)));

        const double ShyFor = 120;              // how long a shooter got away from is not charged again while it only aims

        long shyId = -1;
        double shyAt, shyUntil, shyDanger;

        /// <summary>A fight with a shooter ended by getting away from it while the body could not take a blow of it: noted,
        /// so its next look at the body (it walks closer, aiming) is not a new fight (ChargingFoe) — the loop «shooter —
        /// away — shooter» that ran 19 pairs a round and carried the body 119 blocks off. A fresh blow of its, or the
        /// body mended past its blow, starts a fight as ever.</summary>
        void NoteShy(Fight f)
        {
            if (f.Player || f.Unsafe == null || f.Foe == null || !RangedOpponent(f.Foe)) return;
            shyId = f.Foe.EntityId;
            shyAt = Seconds;
            shyUntil = Seconds + ShyFor;
            shyDanger = FoeDanger(f);
        }

        /// <summary>Whether this creature is the shooter got away from (NoteShy) and still no business of a fight: it has
        /// struck nothing since and the body is still hurt past one of its blows.</summary>
        bool ShyOf(Entity e)
        {
            if (e == null || e.EntityId != shyId || Seconds >= shyUntil) return false;
            if (FoeLastHit(e.EntityId) > shyAt) return false;
            return CombatMath.UnsafeReason(HealthNow(), shyDanger, true, 0, CorneredSeconds, 0, ApproachStall) != null;
        }

        const double RefugeFar = 128;           // the village's spawn point (its fire, its people) run to from this near
        const double RefugeHere = 6;            // already this near it: nothing to run to
        const int RefugeTries = 3;

        /// <summary>Where to get away to: the body's spawn point (the village's centre and fire, claudebotSpawn) when it is
        /// near enough and not past the creature (running there must not run into it). Null: away as before.</summary>
        Vec3d Refuge(Entity foe)
        {
            ITreeAttribute sp = bot.Attributes.GetTreeAttribute("claudebotSpawn");
            if (sp == null || foe == null) return null;
            var home = new Vec3d(sp.GetInt("x") + 0.5, sp.GetInt("y"), sp.GetInt("z") + 0.5);
            Vec3d at = bot.ServerPos.XYZ, enemy = foe.ServerPos.XYZ;
            double toHome = HorizDist(at, home);
            if (toHome <= RefugeHere || toHome > RefugeFar) return null;
            if (HorizDist(home, enemy) < HorizDist(at, enemy) - 2) return null;    // the creature stands between
            return home;
        }

        /// <summary>The walk to the refuge by the pathfinder, left as soon as the creature is on the body (the next round
        /// strikes back) or a neighbour takes it on.</summary>
        IEnumerable<object> FleeHome(Fight f, Vec3d home)
        {
            FightLog("get away home: " + P(home));
            using (IEnumerator<object> walk = WalkTo(home, RefugeHere - 2, 8).GetEnumerator())
            {
                while (true)
                {
                    try { if (!walk.MoveNext()) break; }
                    catch (TaskFail) { break; }
                    yield return walk.Current;
                    if (!f.Foe.Alive || BlowTarget(f.Foe, FightSlack()) != null && SwingingAtBody(f.Foe) || OtherPresses(f))
                    {
                        bot.wppathTraverser.Stop();
                        yield break;
                    }
                }
            }
        }

        /// <summary>Why the fight should not be pressed on, or null. Not for a player (that reflex has its own flight) nor
        /// a retreat (already one).</summary>
        string UnsafeToGoOn(Fight f, double d)
        {
            if (f.Player || f.Retreat || f.Unsafe != null) return null;
            string several = GroupUnsafe(f);
            if (several != null) return several;
            bool shooter = RangedOpponent(f.Foe);
            if (shooter)
            {
                // A blow that would land now is closed on: the 20 s count only while none would (also near, behind a corner).
                if (d < f.ApproachBest - 1) { f.ApproachBest = d; f.ApproachBestAt = Seconds; }
                else if (f.ApproachBestAt < 0 || BlowTarget(f.Foe, FightSlack()) != null) f.ApproachBestAt = Seconds;
            }
            double cornered = f.NoLaneSince >= 0 && Seconds - f.NoLaneSeen <= CorneredGap ? Seconds - f.NoLaneSince : 0;
            double stalled = shooter ? Seconds - f.ApproachBestAt : 0;
            return CombatMath.UnsafeReason(HealthNow(), FoeDanger(f), f.HitsTaken > 0 || HealthShare() < 0.97f, cornered, CorneredSeconds, stalled, ApproachStall);
        }

        /// <summary>The fight after <see cref="UnsafeToGoOn"/>: away at the body's sprint (out of a shooter's sight where
        /// there is cover), a blow only while it is in reach and on the body. Ends "retreated" once it is well off and no
        /// longer after the body.</summary>
        IEnumerable<object> DisengageSteps(Fight f)
        {
            while (true)
            {
                if (f.Foe.Alive) RetargetNearest(f);
                CallMates(f);
                Entity foe = f.Foe;
                bool wolf = IsAdultWolf(foe);
                if (!foe.Alive)
                {
                    f.Result = foe.DespawnReason != null && foe.DespawnReason.Reason != EnumDespawnReason.Death ? "gone" : "killed";
                    yield break;
                }
                if (!foe.IsInteractable || foe.ServerPos.Dimension != bot.ServerPos.Dimension) { f.Result = "gone"; yield break; }
                double d = foe.ServerPos.DistanceTo(bot.ServerPos.XYZ);
                bool after = AimsAt(foe, bot) || PursuingBody(foe) || Seconds - FoeLastHit(foe.EntityId) < 3;
                if (!after && Grouped(f))
                    foreach (Threat t in Field(f))
                        if (t.AtMe && t.Foe.Alive) { after = true; break; }
                if (d > HelpRange + 8 || (d >= DisengageClear && !after)) { f.Result = "retreated"; NoteShy(f); yield break; }
                if (Seconds - f.UnsafeAt > DisengageLongest) { f.Result = after ? "long" : "retreated"; NoteShy(f); yield break; }
                if (f.TerrainRoute != null)
                {
                    foreach (object step in CombatStep(f, 0.25, wolf: wolf, routeOnly: true)) yield return step;
                    continue;
                }
                // On the body and in reach: the blow with the step back (the same round as the fight) — turning the back
                // on it then only takes the blow for nothing.
                if (BlowTarget(foe, FightSlack()) != null && (SwingingAtBody(foe) || after))
                {
                    foreach (object step in MeleeRound(f, wolf)) yield return step;
                    continue;
                }
                if (RangedOpponent(foe) && !OtherPresses(f) && Seconds >= f.NextCoverLook && bot.OnGround && !CoveredFrom(bot.ServerPos.XYZ, foe))
                {
                    f.NextCoverLook = Seconds + 0.8;
                    var route = FindCombatRoute(bot.ServerPos.XYZ, foe.ServerPos.XYZ, foe);
                    if (route != null)
                    {
                        f.TerrainRoute = route;
                        f.TerrainWaypoint = 0;
                        f.TerrainUntil = Seconds + 2;
                        f.TerrainRoutes++;
                        f.CoverMoves++;
                        FightLog("disengage, cover route: " + string.Join(" -> ", route.ConvertAll(point => P(point))));
                        continue;
                    }
                }
                // Towards its own people and their fire, as a player runs home (29.11 «Проба»: the body got away 12–32 m into
                // the dark, came back to its work there and was set on again): the village's spawn point by the pathfinder.
                if (f.HomeTries < RefugeTries && Seconds >= f.NextHomeLook)
                {
                    f.NextHomeLook = Seconds + 2;
                    Vec3d home = Refuge(foe);
                    if (home != null)
                    {
                        f.HomeTries++;
                        Vec3d was = bot.ServerPos.XYZ;
                        foreach (object step in FleeHome(f, home)) yield return step;
                        if (HorizDist(was, bot.ServerPos.XYZ) > 1) continue;
                    }
                }
                Vec3d before = bot.ServerPos.XYZ;
                foreach (object step in CombatStep(f, 0.25, flee: true)) yield return step;
                if (HorizDist(before, bot.ServerPos.XYZ) >= 0.05) f.FleeStuck = 0;
                else
                {
                    yield return null;          // (never spin within one tick)
                    // No straight step off twice over: by the pathfinder (22.11: 45 s in a bowtorn's sight on a slope).
                    if (++f.FleeStuck >= 2 && bot.OnGround)
                    {
                        f.FleeStuck = 0;
                        foreach (object step in FleeByPath(f)) yield return step;
                    }
                }
            }
        }
    }
}
