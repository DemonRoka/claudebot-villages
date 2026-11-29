using System;
using System.Collections.Generic;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    public partial class ClaudeBotSystem
    {
        bool RangedOpponent(Entity foe)
        {
            if (foe.Code?.Path.StartsWith("bowtorn-", StringComparison.Ordinal) == true) return true;
            var tasks = foe.GetBehavior<EntityBehaviorTaskAI>()?.TaskManager?.ActiveTasksBySlot;
            if (tasks != null) foreach (IAiTask task in tasks)
                if (task is AiTaskBaseTargetable target && target.TargetEntity == bot &&
                    (task.GetType().Name == "AiTaskTurretMode" || task.GetType().Name == "AiTaskThrowAtEntity")) return true;
            return false;
        }

        static bool VisibleAnimation(Entity foe, string code)
        {
            var state = foe.AnimManager?.GetAnimationState(code);
            return state != null && state.Running;
        }

        bool ReadyingShot(Entity foe) => AimsAt(foe, bot) &&
            (VisibleAnimation(foe, "hold") || VisibleAnimation(foe, "load") ||
             VisibleAnimation(foe, "load-fromturretpose") || VisibleAnimation(foe, "standthrowleft"));

        Vec3d RangedApproachLane(Fight f)
        {
            if (!bot.OnGround || bot.FeetInLiquid) return null;
            Vec3d feet = bot.ServerPos.XYZ, target = f.Foe.ServerPos.XYZ;
            if (!MeleeLineClear(EyeAt(feet), target.AddCopy(0, f.Foe.LocalEyePos.Y * 0.7, 0))) return null;
            double heading = Math.Atan2(target.Z - feet.Z, target.X - feet.X);
            double angle = ReadyingShot(f.Foe) ? f.WolfSide * 0.4 : 0;
            return CombatLane(feet, heading + angle, 1.2) ?? CombatLane(feet, heading - angle, 1.2);
        }

        bool CoveredFrom(Vec3d feet, Entity foe)
        {
            Vec3d eye = foe.ServerPos.XYZ.Add(0, foe.LocalEyePos.Y, 0);
            // Both chest and head must be screened; a block hiding only the feet is no cover.
            return !MeleeLineClear(eye, feet.AddCopy(0, bot.LocalEyePos.Y, 0)) &&
                   !MeleeLineClear(eye, feet.AddCopy(0, bot.LocalEyePos.Y * 0.65, 0));
        }

        Vec3d IncomingShotDodge(Fight f)
        {
            if (Seconds < f.ProjectileDodgeUntil && f.ProjectileDodge != null)
            {
                double heading = Math.Atan2(f.ProjectileDodge.Z, f.ProjectileDodge.X);
                return CombatLane(bot.ServerPos.XYZ, heading, 1.2);
            }
            Entity nearest = null;
            double earliest = 0.65;
            Vec3d feet = bot.ServerPos.XYZ;
            foreach (Entity shot in sapi.World.GetEntitiesAround(feet, 18, 8, e => e.Alive && e is IProjectile))
            {
                if (shot.EntityId == f.DodgedProjectile || shot.ServerPos.Dimension != bot.ServerPos.Dimension ||
                    (shot as IProjectile).FiredBy == bot) continue;
                Vec3d at = shot.ServerPos.XYZ, velocity = shot.ServerPos.Motion;
                if ((shot as IProjectile).Stuck || velocity.LengthSq() < 0.000001) continue;
                if (!ShotNoticed(shot)) continue;       // (seen in flight only after the body's reaction: CombatSkill.cs)
                Vec3d bodyMotion = bot.ServerPos.Motion;
                double vx = (velocity.X - bodyMotion.X) * 60, vz = (velocity.Z - bodyMotion.Z) * 60;
                double speed2 = vx * vx + vz * vz;
                if (speed2 < 4) continue;
                double dx = feet.X - at.X, dz = feet.Z - at.Z;
                double t = (dx * vx + dz * vz) / speed2;
                if (t < 0 || t > earliest || Math.Sqrt(Sq(dx - vx * t) + Sq(dz - vz * t)) > 1.2) continue;
                if (!MeleeLineClear(EyeAt(feet), at)) continue;
                var physics = shot.GetBehavior<EntityBehaviorPassivePhysics>();
                if (physics == null) continue;
                double contact = double.PositiveInfinity;
                // Use the same gravity/drag integration as our aiming code, from the observed current velocity.
                // A rising arrow can still fall into the body before the horizontal crossing.
                Fly(at, velocity, new Ballistic { Drag = physics.AirDragValue, Grav = physics.GravityPerSecond, Speed = 1 },
                    earliest, (point, elapsed) =>
                    {
                        double x = feet.X + bodyMotion.X * 60 * elapsed;
                        double z = feet.Z + bodyMotion.Z * 60 * elapsed;
                        if (Sq(point.X - x) + Sq(point.Z - z) > 1.2 * 1.2 ||
                            point.Y < feet.Y - 0.3 || point.Y > feet.Y + bot.CollisionBox.Y2 + 0.3) return true;
                        contact = elapsed;
                        return false;
                    });
                if (double.IsPositiveInfinity(contact)) continue;
                nearest = shot;
                earliest = contact;
            }
            if (nearest == null) return null;
            Vec3d p = nearest.ServerPos.XYZ, v = nearest.ServerPos.Motion;
            double across = Math.Atan2(v.Z, v.X) + Math.PI / 2;
            double offset = (feet.X - p.X) * Math.Cos(across) + (feet.Z - p.Z) * Math.Sin(across);
            if (offset < -0.05 || (Math.Abs(offset) <= 0.05 && f.WolfSide < 0)) across += Math.PI;
            Vec3d dodge = CombatLane(feet, across, 1.2) ?? CombatLane(feet, across + Math.PI, 1.2);
            if (dodge == null) return null;
            f.ProjectileDodge = dodge;
            f.ProjectileDodgeUntil = Seconds + Math.Max(0.2, Math.Min(0.55, earliest + 0.12));
            f.DodgedProjectile = nearest.EntityId;
            f.ProjectileDodges++;
            FightLog("dodge projectile #" + nearest.EntityId);
            return dodge;
        }

        /// <summary>A short, interruptible advance: react to an actual projectile, take nearby cover during a
        /// visible windup, otherwise close on the current position instead of chasing an old waypoint.</summary>
        IEnumerable<object> RangedAdvance(Fight f)
        {
            double until = Seconds + 0.35;
            bool controls = false;
            try
            {
                while (f.Foe.Alive && Seconds < until && bot.OnGround && !bot.FeetInLiquid)
                {
                    if (BelowBattleLedge(f.Foe) || BlowTarget(f.Foe, FightSlack()) != null || OtherPresses(f)) yield break;
                    Vec3d feet = bot.ServerPos.XYZ;
                    Vec3d move = IncomingShotDodge(f);
                    bool windup = ReadyingShot(f.Foe);
                    if (move == null && windup && CoveredFrom(feet, f.Foe))
                    {
                        if (f.CoverHoldUntil <= 0) f.CoverHoldUntil = Seconds + 1.6;
                        if (Seconds < f.CoverHoldUntil)
                        {
                            if (controls) { ReleaseControls(); controls = false; combatBackstepping = false; }
                            yield return null;
                            continue;
                        }
                    }
                    else if (!windup) f.CoverHoldUntil = 0;
                    if (move == null && windup && Seconds >= f.NextCoverLook)
                    {
                        f.NextCoverLook = Seconds + 0.8;
                        var route = FindCombatRoute(feet, f.Foe.ServerPos.XYZ, f.Foe);
                        if (route != null)
                        {
                            f.TerrainRoute = route;
                            f.TerrainWaypoint = 0;
                            f.TerrainUntil = Seconds + 2;
                            f.TerrainRoutes++;
                            f.CoverMoves++;
                            FightLog("cover route: " + string.Join(" -> ", route.ConvertAll(point => P(point))));
                            yield break;
                        }
                    }
                    if (move == null)
                    {
                        // An oblique approach leaves space to turn across the projectile's line after release.
                        move = RangedApproachLane(f);
                        if (move == null || StepIntoOther(f, move, 1.2)) yield break;
                    }
                    if (!controls) { TakeControls(); controls = true; }
                    combatBackstepping = true; // use the same support/momentum guard for any deliberate combat step
                    FaceTowards(f.Foe.ServerPos.XYZ);
                    bot.ServerControls.Forward = true;
                    bot.ServerControls.Sprint = false;
                    double speed = CombatSprintSpeed();
                    bot.ServerControls.WalkVector.Set(move.X * speed, 0, move.Z * speed);
                    yield return null;
                }
            }
            finally
            {
                combatBackstepping = false;
                combatStepWaypoint = null;
                if (controls) ReleaseControls();
            }
        }
    }
}
