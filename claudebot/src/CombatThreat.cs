using System;
using System.Collections.Generic;
using System.Reflection;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    public partial class ClaudeBotSystem
    {
        const BindingFlags TaskField = BindingFlags.Instance | BindingFlags.NonPublic;
        static readonly FieldInfo MeleeReachField = typeof(AiTaskMeleeAttack).GetField("minDist", TaskField);
        static readonly FieldInfo MeleeVerticalField = typeof(AiTaskMeleeAttack).GetField("minVerDist", TaskField);
        static readonly FieldInfo MeleeStartedField = typeof(AiTaskMeleeAttack).GetField("lastCheckOrAttackMs", TaskField);
        static readonly FieldInfo MeleeContactField = typeof(AiTaskMeleeAttack).GetField("damagePlayerAtMs", TaskField);
        static readonly FieldInfo MeleeSpentField = typeof(AiTaskMeleeAttack).GetField("damageInflicted", TaskField);
        static readonly FieldInfo MeleeConfigRField = typeof(AiTaskBaseR).GetField("baseConfig", TaskField);
        static readonly FieldInfo MeleeStartedRField = typeof(AiTaskBaseR).GetField("executionStartTimeMs", TaskField);
        static readonly FieldInfo MeleeSpentRField = typeof(AiTaskMeleeAttackR).GetField("damageInflicted", TaskField);

        static readonly Dictionary<string, double[]> meleeProfiles = new Dictionary<string, double[]>();
        double meleeProfileReach, meleeProfileHeight, shotProfileDamage;

        IAiTask ActiveMeleeAttack(Entity foe)
        {
            IAiTask[] tasks = foe.GetBehavior<EntityBehaviorTaskAI>()?.TaskManager?.ActiveTasksBySlot;
            if (tasks == null) return null;
            foreach (IAiTask task in tasks)
                if ((task is AiTaskMeleeAttack attack && attack.TargetEntity == bot) ||
                    (task is AiTaskMeleeAttackR attackR && attackR.TargetEntity == bot))
                    return task;
            return null;
        }

        bool PursuingBody(Entity foe)
        {
            IAiTask[] tasks = foe.GetBehavior<EntityBehaviorTaskAI>()?.TaskManager?.ActiveTasksBySlot;
            if (tasks == null) return false;
            foreach (IAiTask task in tasks)
                if ((task is AiTaskSeekEntity seek && seek.TargetEntity == bot) ||
                    (task is AiTaskSeekEntityR seekR && seekR.TargetEntity == bot))
                    return true;
            return false;
        }

        void ReadMeleeProfile(Entity foe)
        {
            // By the type's code: several foes are asked for each tick, and each has Properties of its own.
            string code = foe.Code.ToShortString();
            double[] known;
            if (meleeProfiles.TryGetValue(code, out known))
            {
                meleeProfileReach = known[0];
                meleeProfileHeight = known[1];
                shotProfileDamage = known[2];
                return;
            }
            meleeProfileReach = 0;
            meleeProfileHeight = 0;
            shotProfileDamage = 0;
            var behaviors = foe.Properties?.Server?.BehaviorsAsJsonObj;
            if (behaviors == null) return;
            foreach (var behavior in behaviors)
            {
                if (behavior["code"].AsString(null) != "taskai" || !behavior["aitasks"].Exists) continue;
                foreach (var task in behavior["aitasks"].AsArray())
                {
                    string name = task["code"].AsString("");
                    shotProfileDamage = Math.Max(shotProfileDamage, TaskNumber(task, "projectileDamage", code, 0));
                    if (!name.StartsWith("meleeattack", StringComparison.OrdinalIgnoreCase)) continue;
                    meleeProfileReach = Math.Max(meleeProfileReach,
                        TaskNumber(task, "maxAttackDistance", code, TaskNumber(task, "minDist", code, 2)));
                    meleeProfileHeight = Math.Max(meleeProfileHeight,
                        TaskNumber(task, "maxAttackVerticalDistance", code, TaskNumber(task, "minVerDist", code, 1)));
                }
            }
            meleeProfiles[code] = new[] { meleeProfileReach, meleeProfileHeight, shotProfileDamage };
        }

        /// <summary>What a shot of this creature deals by its own tasks (a bowtorn's arrow, a drifter's stone); 0: no shooter.</summary>
        double ShotOf(Entity foe)
        {
            ReadMeleeProfile(foe);
            return shotProfileDamage;
        }

        double MeleeRetreatSpeed(Entity foe, double untilOwnStrike)
        {
            Cuboidf frame = foe.SelectionBox, body = bot.SelectionBox;
            if (frame == null || body == null) return 0;

            // What a player sees (CombatSkill.cs): the swing by its start, after the body's reaction; when its blow comes
            // guessed from that start; the reach by its kind, judged by eye - not the beast's timer and reach read out.
            SwingSight swing = SwingSeen(foe);
            bool noticed = swing != null && Seconds >= swing.Noticed;
            bool pursuing = PursuingBody(foe);
            if (!noticed && !pursuing && Seconds - FoeLastHit(foe.EntityId) > 2) return 0;

            ReadMeleeProfile(foe);
            double reach = (meleeProfileReach > 0 ? meleeProfileReach : 2) + (fight?.Judge ?? 0);
            double height = meleeProfileHeight > 0 ? meleeProfileHeight : 1;
            long now = sapi.World.ElapsedMilliseconds, contactAt = now + 200;
            bool strikeSpent = false;
            if (noticed)
            {
                contactAt = now + (long)(Math.Max(0, swing.Start + SwingGuess - Seconds) * 1000);
                strikeSpent = Seconds - swing.Start > SwingGuess + SwingOver;
            }
            if (reach <= 0 || height <= 0 || (strikeSpent && !pursuing)) return 0;

            // Where it is as the eye has it: a moment ago (CombatSkill.cs SeenFoe), not the game's position this tick.
            FoeSample seen = SeenFoe(foe);
            Vec3d feet = bot.ServerPos.XYZ, enemy = seen.Pos;
            double dx = feet.X - enemy.X, dz = feet.Z - enemy.Z;
            // From the very point the game's contact is measured from (AiTaskMeleeAttack.hasDirectContact: the body's
            // middle moved by Ahead(half its width, its yaw) — for a creature that lies behind it, not at the muzzle). Taken
            // at the muzzle the beast reached a whole body farther, and the body backed out of its own weapon's reach:
            // 3 blows of 129 landed on a nightmare drifter with a falx (22.11).
            Vec3d contact = enemy.AddCopy(0, 0, 0).Ahead(frame.XSize / 2, 0f, seen.Yaw);
            Vec3d velocity = seen.Motion;
            double closingSpeed = CombatMath.ClosingSpeed(dx, dz, velocity.X * 60, velocity.Z * 60);
            // A player knows he sees late and keeps that much farther off: a seasoned one nearly all of it, a clumsy one
            // a little (23.11: with the late eye and no such room a black bear, slower than a sprint, killed even a
            // skilled spearman in 3 s - it was half a block nearer than seen at every one of its checks).
            reach += Math.Max(0, closingSpeed) * EyeLag() * CombatSkill;
            double clearance = CombatMath.MeleeContactClearance(feet.X - contact.X, enemy.Y - feet.Y + frame.Y2 / 2, feet.Z - contact.Z,
                0, reach, height, body.X1, body.Y1, body.Z1, body.X2, body.Y2, body.Z2);
            if (double.IsPositiveInfinity(clearance)) return 0;
            // Short look-ahead: the target can stop or change direction as soon as its AI switches tasks.
            double warning = noticed && !strikeSpent ? Math.Clamp((contactAt - now) / 1000.0, 0.10, 0.28) : 0.22;
            double spare = double.PositiveInfinity;
            if (untilOwnStrike > 0)
            {
                Vec3d origin = MeleeOrigin(feet);
                spare = WeaponRange() + FightSlack() - origin.DistanceTo(NearestBlowPoint(foe, origin));
            }
            double sprint = CombatSprintSpeed();
            // Ground drag and acceleration vary with the surface. Budget movement using a little less than the
            // flat-ground terminal speed, with room left in the weapon range for braking.
            return sprint * CombatMath.RetreatFraction(clearance, closingSpeed, warning, spare, untilOwnStrike, sprint * 120);
        }
    }
}
