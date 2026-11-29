using System;
using System.Collections.Generic;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// The whole fight as the body sees it (22.11, the admin: dodge, run and strike with every foe in sight counted): the
    /// creatures in plain sight that go for this body or for a neighbour of its village near it, five looks a second. All
    /// of the body's movement in a fight is by all of them - whom it steps out of reach of, which way it backs and runs,
    /// when it is no longer safe to go on. Whom it strikes and who takes which foe: CombatTeam.cs.
    /// A fight with a player and a retreat from a stronger beast are none of this: one foe, as before.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        const double FieldEvery = 0.2;
        const double FieldRange = 24;           // a creature is counted this far; a shooter as far as it is met (30)
        const double FieldShooterRange = 30;
        const double HeardNear = 4;             // this near it is known without a look (behind the back)
        const double SeenMemory = 2;            // out of sight this long it is still counted (behind a tree, a corner)
        const double AimMemory = 2.5;           // between its tasks (a cooldown, a turn) it still goes for whom it went for
        const double CrowdRange = 8;            // another foe this near bends every step of the body
        const double BurstRange = 1.6;          // beyond its reach this far: its blow can be the next one
        const double LeashFrom = 8;             // this far from where the fighting began the steps bend back round to it

        sealed class Threat
        {
            public Entity Foe;
            public bool AtMe, Shooter;
            public ClaudeBotSystem AtMate;      // the neighbour it goes for
            public double Danger, Reach;        // its blow or shot; how near its blow lands, centre to centre
        }

        sealed class FoeAim
        {
            public Entity At;
            public double When;
        }

        readonly List<Threat> field = new List<Threat>();
        readonly List<ClaudeBotSystem> mates = new List<ClaudeBotSystem>();
        readonly Dictionary<long, FoeAim> aims = new Dictionary<long, FoeAim>();
        readonly Dictionary<long, double> threatSeen = new Dictionary<long, double>();
        Fight fieldFor;
        double fieldAt = -999, struckAt = -999;

        static bool Grouped(Fight f) => f != null && !f.Player && !f.Retreat && !f.Picking;

        /// <summary>Whom the creature's mind now goes for (not flees from, not looks at), or null.</summary>
        static Entity AimedBody(Entity e)
        {
            IAiTask[] active = e.GetBehavior<EntityBehaviorTaskAI>()?.TaskManager?.ActiveTasksBySlot;
            if (active == null) return null;
            foreach (IAiTask t in active)
            {
                if (t is AiTaskBaseTargetable tt && !(t is AiTaskFleeEntity) && !(t is AiTaskLookAtEntity) && tt.TargetEntity != null)
                    return tt.TargetEntity;
                if (t is AiTaskSeekEntityR seek && seek.TargetEntity != null) return seek.TargetEntity;
                if (t is AiTaskMeleeAttackR strike && strike.TargetEntity != null) return strike.TargetEntity;
            }
            return null;
        }

        void FindMates()
        {
            mates.Clear();
            if (mgr == null || def == null) return;
            int village = VillageOf(def.Id);
            foreach (ClaudeBotSystem b in mgr.Bots)
            {
                if (b == this || b.Def == null) continue;
                Entity body = b.Body;
                if (body == null || !body.Alive || body.ServerPos.Dimension != bot.ServerPos.Dimension) continue;
                if (body.ServerPos.DistanceTo(bot.ServerPos.XYZ) > HelpRange) continue;
                if (VillageOf(b.Def.Id) == village) mates.Add(b);
            }
        }

        /// <summary>The creatures against the body and its neighbours now (f: the fight, null before one); its own foe
        /// always among them.</summary>
        List<Threat> Field(Fight f)
        {
            if (fieldFor == f && Seconds - fieldAt < FieldEvery) return field;
            fieldFor = f;
            fieldAt = Seconds;
            field.Clear();
            FindMates();
            if (threatSeen.Count > 128) { threatSeen.Clear(); aims.Clear(); }
            Vec3d feet = bot.ServerPos.XYZ, eye = EyeAt(feet);
            int rays = 0;
            int onMe = 0;
            foreach (Entity e in sapi.World.GetEntitiesAround(feet, (float)FieldShooterRange, 12,
                en => en is EntityAgent && en.Alive && !(en is EntityPlayer) && !(en is EntityPlayerBot)))
            {
                bool target = f != null && e == f.Foe;
                if (!target && (!Foe(e) || !e.IsInteractable || e.ServerPos.Dimension != bot.ServerPos.Dimension)) continue;
                // (the hunt's own prey is the hunt's, till it is the fight's)
                if (!target && job != null && job.Verb == "hunt" && e.EntityId == huntPreyId) continue;

                FoeAim aim;
                aims.TryGetValue(e.EntityId, out aim);
                Entity at = AimedBody(e);
                if (at != null)
                {
                    if (aim == null) aims[e.EntityId] = aim = new FoeAim();
                    aim.At = at;
                    aim.When = Seconds;
                }
                else if (aim != null && Seconds - aim.When < AimMemory) at = aim.At;
                bool atMe = at == bot || Seconds - FoeLastHit(e.EntityId) < 3;
                ClaudeBotSystem atMate = null;
                if (!atMe)
                    foreach (ClaudeBotSystem m in mates)
                        if (at != null && m.Body == at || Seconds - m.FoeLastHit(e.EntityId) < 3) { atMate = m; break; }
                if (!target && !atMe && atMate == null) continue;

                bool shooter = RangedOpponent(e);
                double d = e.ServerPos.DistanceTo(feet);
                if (!target)
                {
                    if (d > (shooter ? FieldShooterRange : FieldRange)) continue;
                    if (d > HeardNear)
                    {
                        if (EntitySeen(eye, e, ref rays)) threatSeen[e.EntityId] = Seconds;
                        else
                        {
                            double seen;
                            if (!threatSeen.TryGetValue(e.EntityId, out seen) || Seconds - seen > SeenMemory) continue;
                        }
                    }
                    else threatSeen[e.EntityId] = Seconds;
                }
                ReadMeleeProfile(e);
                double wide = e.SelectionBox == null ? 0.5 : e.SelectionBox.XSize / 2;
                field.Add(new Threat
                {
                    Foe = e, AtMe = atMe, AtMate = atMate, Shooter = shooter,
                    Danger = Math.Max(BlowOf(e), shotProfileDamage),
                    Reach = (meleeProfileReach > 0 ? meleeProfileReach : 1.5) + wide + 0.3
                });
                if (atMe) onMe++;
            }
            if (f != null) f.Most = Math.Max(f.Most, onMe);
            return field;
        }

        /// <summary>Another foe near enough to count in every step.</summary>
        bool Crowded(Fight f)
        {
            if (!Grouped(f)) return false;
            foreach (Threat t in Field(f))
                if (t.Foe != f.Foe && t.Foe.Alive && HorizDist(bot.ServerPos.XYZ, t.Foe.ServerPos.XYZ) < CrowdRange) return true;
            return false;
        }

        /// <summary>The sprint wanted to keep out of the reach of every foe but the one being struck; 0: none is upon it.</summary>
        double OthersRetreatSpeed(Fight f)
        {
            if (!Grouped(f)) return 0;
            double most = 0;
            foreach (Threat t in Field(f))
            {
                if (t.Foe == f.Foe || !t.Foe.Alive) continue;
                if (HorizDist(bot.ServerPos.XYZ, t.Foe.ServerPos.XYZ) > t.Reach + 3) continue;
                most = Math.Max(most, MeleeRetreatSpeed(t.Foe, 0));
            }
            return most;
        }

        bool OtherPresses(Fight f) => OthersRetreatSpeed(f) > 0;

        /// <summary>Far enough from where the fighting began that its steps bend back.</summary>
        bool Straying(Fight f) => Grouped(f) && f.Anchor != null && HorizDist(bot.ServerPos.XYZ, f.Anchor) > LeashFrom;

        /// <summary>Whether a step to there puts the body into another foe's reach (one that is not there already).</summary>
        bool StepIntoOther(Fight f, Vec3d lane, double length)
        {
            if (lane == null || !Grouped(f)) return false;
            Vec3d feet = bot.ServerPos.XYZ, to = feet.AddCopy(lane.X * length, 0, lane.Z * length);
            foreach (Threat t in Field(f))
            {
                if (t.Foe == f.Foe || !t.Foe.Alive) continue;
                Vec3d at = t.Foe.ServerPos.XYZ;
                double then = HorizDist(to, at);
                if (then < t.Reach + 0.4 && then < HorizDist(feet, at)) return true;
            }
            return false;
        }

        /// <summary>
        /// The way to step with all the foes counted (CombatMath.GroupHeading): out of every one's reach, by room on
        /// footing, keeping the one being struck within the weapon's reach; getting away - towards the neighbour who is
        /// best able to cover. Null: no footing for any.
        /// </summary>
        Vec3d GroupWay(Fight f, Vec3d feet, double lookAhead, bool keepTarget)
        {
            if (Seconds < f.GroupUntil)
            {
                Vec3d kept = CombatLane(feet, f.GroupAngle, lookAhead);
                if (kept != null) return kept;
            }
            var all = new List<CombatMath.Hazard>();
            foreach (Threat t in Field(f))
            {
                if (!t.Foe.Alive) continue;
                Vec3d at = t.Foe.ServerPos.XYZ;
                if (HorizDist(feet, at) > CrowdRange + 4) continue;
                double weight = 1 + Math.Min(2, t.Danger / 5);
                if (SwingingAtBody(t.Foe)) weight *= 1.6;
                else if (!t.AtMe) weight *= 0.6;
                all.Add(new CombatMath.Hazard { X = at.X, Z = at.Z, Reach = t.Reach, Weight = weight });
            }
            if (all.Count == 0) return null;

            double[] free = new double[CombatMath.GroupHeadings];
            for (int i = 0; i < free.Length; i++) free[i] = CombatFree(feet, i * 2 * Math.PI / free.Length, RoomLook);

            var friends = new List<CombatMath.Hazard>();
            ClaudeBotSystem cover = null;
            float strongest = 0;
            foreach (ClaudeBotSystem m in mates)
            {
                if (m.Body == null || !m.Body.Alive) continue;
                Vec3d at = m.Body.ServerPos.XYZ;
                friends.Add(new CombatMath.Hazard { X = at.X, Z = at.Z });
                float share = m.ShareOfHealth();
                if (share > strongest && share > 0.3f) { strongest = share; cover = m; }
            }
            Vec3d to = cover != null ? cover.Body.ServerPos.XYZ : feet;
            double pull = cover == null ? 0 : !keepTarget ? 1.2 : all.Count > 1 ? 0.35 : 0;
            if (f.Anchor != null && (keepTarget || cover == null))
            {
                // Round the place instead of off from it (22.11, the stand: 56 blocks backed in 20 s, the village left behind).
                double off = HorizDist(feet, f.Anchor) - LeashFrom;
                if (off > 0)
                {
                    to = f.Anchor;
                    pull = Math.Min(keepTarget ? 2.5 : 1, 0.4 + off * 0.2);
                }
            }
            Vec3d enemy = f.Foe.ServerPos.XYZ;
            double keep = keepTarget ? WeaponRange() + (f.Foe.SelectionBox?.XSize ?? 0.6) / 2 - 0.2 : 0;

            int pick = CombatMath.GroupHeading(feet.X, feet.Z, free, all.ToArray(), friends.ToArray(), lookAhead, RoomLook,
                enemy.X, enemy.Z, keep, to.X, to.Z, pull, Seconds < f.GroupUntil + 1 ? f.GroupAngle : double.NaN);
            if (pick < 0) { f.GroupUntil = 0; return null; }
            f.GroupAngle = pick * 2 * Math.PI / free.Length;
            f.GroupUntil = Seconds + 0.2;
            f.GroupSteps++;
            return CombatLane(feet, f.GroupAngle, lookAhead)
                ?? new Vec3d(Math.Cos(f.GroupAngle), 0, Math.Sin(f.GroupAngle));
        }

        /// <summary>Why not to go on with all of them counted: the next blows of those upon the body could kill it.</summary>
        string GroupUnsafe(Fight f)
        {
            if (!Grouped(f)) return null;
            int count = 0;
            bool other = false;
            double burst = 0;
            foreach (Threat t in Field(f))
            {
                if (!t.AtMe || !t.Foe.Alive || t.Danger <= 0) continue;
                bool next = HorizDist(bot.ServerPos.XYZ, t.Foe.ServerPos.XYZ) <= t.Reach + BurstRange
                    || t.Shooter && ReadyingShot(t.Foe);
                if (!next) continue;
                count++;
                burst += t.Danger;
                other |= t.Foe != f.Foe;
            }
            if (!other) return null;            // its own foe alone: UnsafeReason's
            return CombatMath.GroupUnsafeReason(HealthNow(), burst, count, f.HitsTaken > 0 || HealthShare() < 0.97f);
        }

        /// <summary>The nearest shooter that has the body for its mark, or null.</summary>
        Entity ShooterOnBody(Fight f)
        {
            if (!Grouped(f)) return null;
            Entity found = null;
            double best = double.MaxValue;
            foreach (Threat t in Field(f))
            {
                if (!t.Shooter || !t.AtMe || !t.Foe.Alive) continue;
                double d = t.Foe.ServerPos.DistanceTo(bot.ServerPos.XYZ);
                if (d < best) { best = d; found = t.Foe; }
            }
            return found;
        }
    }
}
