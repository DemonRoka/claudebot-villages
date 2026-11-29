using System;
using System.Collections.Generic;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.MathTools;

namespace ClaudeBot
{
    /// <summary>
    /// Residents fighting together (22.11, the admin: the code coordinates them, no mind asked). Each body picks its own
    /// foe out of the field (CombatField.cs) by one cost, CombatMath.TargetCost, reading what its neighbours strike:
    ///   - the one it can strike now, the one striking it, the one nearly dead come first;
    ///   - one that is after a hurt neighbour is taken off him, the worse he is the sooner;
    ///   - two on a foe is the help wanted, a third goes for another one while there is another;
    ///   - a hurt one gets away towards the neighbour best able to cover, and is no help called (CombatSafety.cs).
    /// No leader and no plan to keep: every body decides from what it sees, so nothing breaks when one falls or runs.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        const double SwitchEvery = 0.7;         // a foe is changed no oftener (one dead or out of reach: at once)
        const double SwitchGain = 1.5;          // and only for one this much better
        const double AvoidFor = 8;              // one that could not be got to: not picked again this long
        const double CallEvery = 1.5;
        const double ContinueWithin = 3;        // a fight just over and foes still in the field: on with the next one

        readonly Dictionary<long, double> avoidFoe = new Dictionary<long, double>();
        Vec3d battlePlace;

        /// <summary>The place the fighting keeps to: where this fight began, or the one just before it - a fight after a
        /// fight does not carry the body off step by step into the wild.</summary>
        Vec3d AnchorFor(Fight f)
        {
            Vec3d here = bot.ServerPos.XYZ;
            if (battlePlace == null || Seconds - lastFightEnd > 10 || HorizDist(battlePlace, here) > HelpRange * 2)
                battlePlace = here;
            return battlePlace;
        }

        internal Entity FightTarget => fight != null && !fight.Picking && !fight.Retreat && fight.Unsafe == null ? fight.Foe : null;

        internal float ShareOfHealth() => bot == null || !bot.Alive ? 0 : HealthShare();

        bool Avoided(Entity e)
        {
            double until;
            return avoidFoe.TryGetValue(e.EntityId, out until) && Seconds < until;
        }

        /// <summary>Too hurt to come to a neighbour's help against it: one more blow would be its death.</summary>
        bool TooHurtToHelp(Entity foe)
        {
            if (foe is EntityPlayer) return false;
            // (29.11 «Проба»: a resident at 5,7 of 15 went to strike a drifter set on a neighbour and died — half its health
            // and two of the creature's blows to spare, else it stays out of a neighbour's fight)
            return HealthShare() < 0.5f || HealthNow() <= 2 * Math.Max(BlowOf(foe), ShotOf(foe));
        }

        double CostOf(Fight f, Threat t, double power, bool meleeUpon)
        {
            Vec3d feet = bot.ServerPos.XYZ;
            int allies = 0;
            foreach (ClaudeBotSystem m in mates)
                if (m.FightTarget == t.Foe) allies++;
            double protect = t.AtMate != null ? 1.2 - t.AtMate.ShareOfHealth() : 0;
            double cost = CombatMath.TargetCost(t.Foe.ServerPos.DistanceTo(feet), WeaponRange(),
                Math.Ceiling(Math.Max(0.1, HealthOf(t.Foe)) / Math.Max(0.5, power)), BlowTarget(t.Foe) != null,
                t.AtMe, SwingingAtBody(t.Foe), protect, t.Shooter, meleeUpon, allies);
            if (f != null && t.Foe == f.Foe) cost -= SwitchGain;
            return cost;
        }

        /// <summary>The best foe to strike out of the field, or null.</summary>
        Threat BestThreat(Fight f, out bool currentStands)
        {
            currentStands = false;
            List<Threat> all = Field(f);
            bool meleeUpon = false;
            foreach (Threat t in all)
                if (t.AtMe && !t.Shooter && t.Foe.Alive && HorizDist(bot.ServerPos.XYZ, t.Foe.ServerPos.XYZ) < t.Reach + 2.5)
                    meleeUpon = true;
            ItemStack held = bot.RightHandItemSlot?.Itemstack;
            double power = 0.5;
            if (held != null)
                try { power = Math.Max(0.5, held.Collectible.GetAttackPower(held)); } catch (Exception) { }
            Threat best = null;
            double low = double.MaxValue;
            foreach (Threat t in all)
            {
                if (!t.Foe.Alive || !t.Foe.IsInteractable || Avoided(t.Foe) || BelowBattleLedge(t.Foe)) continue;
                if (f != null && t.Foe == f.Foe) currentStands = true;
                double cost = CostOf(f, t, power, meleeUpon);
                if (cost < low) { low = cost; best = t; }
            }
            return best;
        }

        /// <summary>Between rounds: the foe changed for a better one. Never in an ordered fight or a hunt - that foe was
        /// chosen - nor of one foe alone.</summary>
        void Retarget(Fight f, bool atOnce = false)
        {
            if (!Grouped(f) || f.Ordered) return;
            List<Threat> all = Field(f);
            if (all.Count < 2) return;
            if (!atOnce && Seconds < f.SwitchAt) return;
            bool stands;
            Threat best = BestThreat(f, out stands);
            if (best != null && best.Foe != f.Foe) SwitchFoe(f, best.Foe, best.AtMate);
        }

        /// <summary>The swing under way and its foe stepped out, another one stepped in: the blow is that one's.</summary>
        void StrikeWhoIsThere(Fight f)
        {
            if (!Grouped(f) || f.Ordered || BlowTarget(f.Foe, FightSlack()) != null) return;
            foreach (Threat t in Field(f))
            {
                if (t.Foe == f.Foe || !t.Foe.Alive || BlowTarget(t.Foe) == null) continue;
                SwitchFoe(f, t.Foe, t.AtMate);
                return;
            }
        }

        /// <summary>Getting away: the blows on the way are for the nearest of those after the body.</summary>
        void RetargetNearest(Fight f)
        {
            // (an ordered fight and a hunt keep their foe: the blows on the way are its own; no flicker between two)
            if (!Grouped(f) || f.Ordered || Seconds < f.SwitchAt) return;
            Threat near = null;
            double best = f.Foe.Alive ? f.Foe.ServerPos.DistanceTo(bot.ServerPos.XYZ) - 0.5 : double.MaxValue;
            foreach (Threat t in Field(f))
            {
                if (!t.AtMe || t.Foe == f.Foe || !t.Foe.Alive) continue;
                double d = t.Foe.ServerPos.DistanceTo(bot.ServerPos.XYZ);
                if (d < best) { best = d; near = t; }
            }
            if (near != null) SwitchFoe(f, near.Foe, null);
        }

        void SwitchFoe(Fight f, Entity to, ClaudeBotSystem friend)
        {
            FightLog("switch: " + f.FoeCode + " #" + f.Foe.EntityId + " -> " + to.Code.Path + " #" + to.EntityId
                + (friend != null ? " (after " + friend.Def.Name + ")" : ""));
            f.Foe = to;
            f.FoeCode = to.Code.Path;
            f.Friend = friend;
            f.SwitchAt = Seconds + SwitchEvery;
            f.Switches++;
            f.MaxHitTaken = 0;
            f.WalkFails = 0;
            f.SpotSteps = 0;
            f.ApproachBest = double.MaxValue;
            f.ApproachBestAt = -1;
            f.NoLaneSince = -1;
            f.TerrainRoute = null;
            f.WolfJumpHeading = null;
            f.WolfJumpDodged = false;
            f.CoverHoldUntil = 0;
            f.RoomUntil = 0;
            if (friend != null) friend.Helps(def.Name);
        }

        /// <summary>It cannot be got to: left for another of them (false: there is no other).</summary>
        bool LeaveForAnother(Fight f)
        {
            if (!Grouped(f) || f.Ordered) return false;
            avoidFoe[f.Foe.EntityId] = Seconds + AvoidFor;
            bool stands;
            Threat best = BestThreat(f, out stands);
            if (best == null || best.Foe == f.Foe) return false;
            SwitchFoe(f, best.Foe, best.AtMate);
            return true;
        }

        /// <summary>Still more of them, or not safe alone: the neighbours not fighting yet are called again.</summary>
        void CallMates(Fight f)
        {
            if (!Grouped(f) || f.Ordered || mgr == null || Seconds < f.CallAt) return;
            f.CallAt = Seconds + CallEvery;
            Threat worst = null;
            int onMe = 0;
            foreach (Threat t in Field(f))
            {
                if (!t.AtMe || !t.Foe.Alive) continue;
                onMe++;
                if (worst == null || t.Danger > worst.Danger) worst = t;
            }
            if (worst == null || (onMe < 2 && f.Unsafe == null)) return;
            foreach (ClaudeBotSystem m in mates)
                try { m.HelpAsked(worst.Foe, this); } catch (Exception ex) { Log("help: " + ex.Message); }
        }

        /// <summary>A fight just over and the field not empty: the next foe, with no new charge waited for.</summary>
        Threat NextOfGroup()
        {
            if (Seconds - lastFightEnd > ContinueWithin || lastFight == null || (string)lastFight["result"] != "killed") return null;
            bool stands;
            Threat next = BestThreat(null, out stands);
            if (next == null) return null;
            if (next.AtMate != null && TooHurtToHelp(next.Foe)) return null;
            if (ShouldRetreat(next.Foe)) return null;       // (one stronger: the charge's look decides, as ever)
            return next;
        }

        /// <summary>No step left to get away by (a slope, a fence, a pit's lip): by the pathfinder, as it walks anywhere -
        /// to the neighbour who can cover, else away from the nearest; left as soon as one of them is upon it.</summary>
        IEnumerable<object> FleeByPath(Fight f)
        {
            var to = new List<Vec3d>();
            Vec3d enemy = f.Foe.ServerPos.XYZ;
            foreach (ClaudeBotSystem m in mates)
            {
                if (m.Body == null || !m.Body.Alive || m.ShareOfHealth() <= 0.3f) continue;
                Vec3d at = m.Body.ServerPos.XYZ;
                if (HorizDist(at, enemy) > HorizDist(bot.ServerPos.XYZ, enemy) + 1) to.Add(at);
            }
            to.AddRange(RetreatPoints(f.Foe, 12));
            int tried = 0;
            foreach (Vec3d point in to)
            {
                if (++tried > 4) yield break;
                Vec3d from = bot.ServerPos.XYZ;
                FightLog("get away by path: " + P(point));
                using (IEnumerator<object> walk = WalkTo(point, 1.6, 3).GetEnumerator())
                {
                    while (true)
                    {
                        try { if (!walk.MoveNext()) break; }
                        catch (TaskFail) { break; }
                        yield return walk.Current;
                        if (!f.Foe.Alive || BlowTarget(f.Foe) != null && SwingingAtBody(f.Foe) || OtherPresses(f))
                        {
                            bot.wppathTraverser.Stop();
                            yield break;
                        }
                    }
                }
                if (HorizDist(from, bot.ServerPos.XYZ) > 1) yield break;
                yield return null;
            }
        }
    }
}
