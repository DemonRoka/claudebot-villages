using System;

namespace ClaudeBot
{
    /// <summary>
    /// The plain geometry of a fight (Combat.cs): numbers only, no world, no entities, not even the game's API — so it is
    /// tested on its own (operations/npc-combat/test_combat_math.py compiles this file with a small harness).
    /// </summary>
    public static class CombatMath
    {
        /// <summary>The point of a creature's box (its feet f + the box's corners lo..hi) nearest to the point p, a hair
        /// inside its top and bottom: where a blow from p lands first, as the game measures a player's reach.</summary>
        public static double[] NearestOnBox(double px, double py, double pz, double fx, double fy, double fz,
            double x1, double y1, double z1, double x2, double y2, double z2)
        {
            double lo = fy + y1 + 0.05, hi = fy + y2 - 0.05;
            if (hi < lo) lo = hi = fy + (y1 + y2) / 2;
            return new[] { Clamp(px, fx + x1, fx + x2), Clamp(py, lo, hi), Clamp(pz, fz + z1, fz + z2) };
        }

        /// <summary>
        /// A leaping creature leads its target, so the way out of its jump is across its own line of travel, not away from it:
        /// the heading (radians, atan2(z, x)) perpendicular to its horizontal velocity, on the side the body already stands
        /// (<paramref name="dx"/>, <paramref name="dz"/>: body minus creature); dead on its line — the side given. Null when it
        /// does not move towards the body.
        /// </summary>
        public static double? JumpDodgeHeading(double dx, double dz, double vx, double vz, int side)
        {
            if (vx * dx + vz * dz <= 0 || vx * vx + vz * vz < 1e-6) return null;
            double across = Math.Atan2(vz, vx) + Math.PI / 2;
            double offset = dx * Math.Cos(across) + dz * Math.Sin(across);
            return across + (offset < -0.2 || (Math.Abs(offset) <= 0.2 && side < 0) ? Math.PI : 0);
        }

        /// <summary>The ways to step back from a creature, best first: straight away, then aslant, then sideways
        /// (radians added to the heading away from it).</summary>
        public static readonly double[] BackOffsets = { 0, 0.7, -0.7, 1.25, -1.25 };

        /// <summary>Horizontal approach radius that leaves a short weapon within its 3D reach of a low target.</summary>
        public static double ApproachDistance(double reach, double verticalGap, double targetHalfWidth, double maximum)
        {
            double horizontal = Math.Sqrt(Math.Max(0, reach * reach - verticalGap * verticalGap));
            return Math.Max(0.35, Math.Min(maximum, horizontal + targetHalfWidth - 0.35));
        }

        /// <summary>Worst-case melee clearance with the attacker facing the defender. The attacker strikes from the
        /// front of its box to the nearest point on the defender's box. Positive infinity marks vertical separation.</summary>
        public static double MeleeContactClearance(double dx, double attackY, double dz, double attackerHalfWidth,
            double reach, double verticalReach, double x1, double y1, double z1, double x2, double y2, double z2)
        {
            double y = attackY - Clamp(attackY, y1, y2);
            if (Math.Abs(y) >= verticalReach) return double.PositiveInfinity;
            double distance = Math.Sqrt(dx * dx + dz * dz);
            double scale = distance > attackerHalfWidth ? 1 - attackerHalfWidth / distance : 0;
            double x = -dx * scale, z = -dz * scale;
            x -= Clamp(x, x1, x2);
            z -= Clamp(z, z1, z2);
            return Math.Sqrt(x * x + y * y + z * z) - reach;
        }

        /// <summary>Signed speed towards the defender along their separation, in the velocity's units.</summary>
        public static double ClosingSpeed(double dx, double dz, double vx, double vz)
        {
            double distance = Math.Sqrt(dx * dx + dz * dz);
            return distance > 0 ? (dx * vx + dz * vz) / distance : 0;
        }

        /// <summary>Fraction of the sprint needed to preserve space through the foe's next contact check. While winding
        /// up, leave enough room in the weapon's reach for the planned strike whenever the predicted gap permits it.</summary>
        public static double RetreatFraction(double clearance, double closingSpeed, double warning, double weaponSpare,
            double untilStrike, double sprintSpeed)
        {
            if (sprintSpeed <= 0 || warning <= 0) return 0;
            double predicted = clearance - closingSpeed * warning;
            double retreat = (0.60 - predicted) / (sprintSpeed * warning);
            if (predicted > 0.12 && untilStrike > 0)
            {
                double available = weaponSpare + closingSpeed * Math.Min(warning, untilStrike) - 0.15;
                retreat = Math.Min(retreat, available / (sprintSpeed * Math.Max(0.10, untilStrike)));
            }
            return Clamp(retreat, 0, 1);
        }

        /// <summary>The ways back looked at for room (radians off straight away): up to square to the creature — along a
        /// wall, around it in a yard — never towards it.</summary>
        public static readonly double[] RoomOffsets = { 0, 0.5, -0.5, 1.0, -1.0, 1.35, -1.35, Math.PI / 2, -Math.PI / 2 };

        /// <summary>
        /// Which way back (an index of <paramref name="offsets"/>, -1 for none): one with at least <paramref name="needed"/>
        /// of footing, the most free run (up to <paramref name="cap"/>) and the straightest away; a little bias to the side
        /// taken last, so the body circles instead of dithering. Backing into a wall 1 m behind loses to sliding along it.
        /// </summary>
        public static int ChooseRetreat(double[] offsets, double[] free, double needed, double cap, int side)
        {
            int best = -1;
            double top = double.NegativeInfinity;
            for (int i = 0; i < offsets.Length; i++)
            {
                if (free[i] < needed) continue;
                double score = Math.Min(free[i], cap) + 1.5 * Math.Cos(offsets[i]) + (offsets[i] * side > 0 ? 0.15 : 0);
                if (score > top) { top = score; best = i; }
            }
            return best;
        }

        /// <summary>Whether a step of <paramref name="length"/> along <paramref name="heading"/> from (x, z) ends farther from the
        /// creature at (ex, ez) than it began — a step back, not into it.</summary>
        public static bool StepsAway(double x, double z, double ex, double ez, double heading, double length)
        {
            double before = (x - ex) * (x - ex) + (z - ez) * (z - ez);
            double nx = x + Math.Cos(heading) * length, nz = z + Math.Sin(heading) * length;
            return (nx - ex) * (nx - ex) + (nz - ez) * (nz - ez) > before;
        }

        /// <summary>
        /// Why a fight should no longer be pressed, or null (CombatSafety.cs): the next blow of it could kill (once the body
        /// is wounded — an unhurt body that one blow kills fights by keeping out of reach), or two could and there
        /// has been no footing out of its reach for <paramref name="corneredLimit"/> s, or a shooter has not been closed on
        /// for <paramref name="stallLimit"/> s.
        /// </summary>
        public static string UnsafeReason(double hp, double danger, bool wounded, double cornered, double corneredLimit,
            double stalled, double stallLimit)
        {
            if (hp <= 0) return null;
            if (wounded && danger > 0 && hp <= danger)
                return "one more blow of it (up to " + Math.Round(danger, 1) + ") would kill me, I have " + Math.Round(hp, 1) + " hp";
            if (cornered >= corneredLimit && danger > 0 && hp <= danger * 2)
                return "no room to keep out of its reach and two blows of it (up to " + Math.Round(danger, 1) + ") would kill me";
            if (stalled >= stallLimit)
                return "could not close on it safely: it kept its distance for " + Math.Round(stalled) + " s";
            return null;
        }

        /// <summary>A point that counts in a step of a fight with several: a foe (its reach centre to centre, how much it
        /// matters) or a friend (the point alone).</summary>
        public struct Hazard
        {
            public double X, Z, Reach, Weight;
        }

        public const int GroupHeadings = 16;

        /// <summary>
        /// Which of the <paramref name="free"/> headings (evenly round, 0 along +x) to step by with every foe counted, -1
        /// for none with <paramref name="needed"/> of footing. Over a step of two blocks: out of each one's reach and a
        /// margin, by its weight; room to run on; the struck one kept within <paramref name="keep"/> (0: not kept); towards
        /// the covering friend by <paramref name="pull"/> till 3 m from him; never into a friend; a little for the heading
        /// held, so the body circles instead of dithering.
        /// </summary>
        public static int GroupHeading(double x, double z, double[] free, Hazard[] foes, Hazard[] friends, double needed,
            double cap, double targetX, double targetZ, double keep, double toX, double toZ, double pull, double held)
        {
            int best = -1;
            double top = double.NegativeInfinity;
            for (int i = 0; i < free.Length; i++)
            {
                if (free[i] < needed) continue;
                double heading = i * 2 * Math.PI / free.Length, cos = Math.Cos(heading), sin = Math.Sin(heading);
                double length = Math.Min(2, free[i]);
                double ex = x + cos * length, ez = z + sin * length, mx = x + cos * length / 2, mz = z + sin * length / 2;
                double score = 0.45 * Math.Min(free[i], cap);
                foreach (Hazard h in foes)
                {
                    double margin = h.Reach + 1.6, end = Flat(ex, ez, h.X, h.Z), middle = Flat(mx, mz, h.X, h.Z);
                    score -= h.Weight * (1.4 * Math.Max(0, margin - end) + 0.8 * Math.Max(0, margin - middle));
                    score -= h.Weight * 2.5 * Math.Max(0, h.Reach - middle);     // through one of them
                    score += h.Weight * 0.2 * Math.Min(1, end - Flat(x, z, h.X, h.Z));
                }
                if (keep > 0) score -= 0.9 * Math.Max(0, Flat(ex, ez, targetX, targetZ) - keep);
                if (pull > 0)
                {
                    double now = Flat(x, z, toX, toZ);
                    if (now > 3) score += pull * (now - Flat(ex, ez, toX, toZ));
                }
                foreach (Hazard h in friends) score -= 1.5 * Math.Max(0, 1.5 - Flat(ex, ez, h.X, h.Z));
                if (!double.IsNaN(held)) score += 0.35 * Math.Cos(heading - held);
                if (score > top) { top = score; best = i; }
            }
            return best;
        }

        /// <summary>Why a fight with several should no longer be pressed, or null: the next blows of those upon the body,
        /// taken together, could kill it once it is wounded.</summary>
        public static string GroupUnsafeReason(double hp, double burst, int count, bool wounded)
        {
            if (hp <= 0 || burst <= 0 || !wounded || hp > burst) return null;
            return count + " of them are on me and their next blows (up to " + Math.Round(burst, 1) + ") would kill me, I have "
                + Math.Round(hp, 1) + " hp";
        }

        /// <summary>
        /// How dear a foe is to strike next (the least is taken): the walk to it and the blows it still takes; cheaper when
        /// a blow lands now, when it is after the body or striking it, when it is after a neighbour (the worse he is, the
        /// cheaper: <paramref name="protect"/>); a shooter is cheap with nothing upon the body and dear with something;
        /// a second one on it is the help wanted, a third is spare.
        /// </summary>
        public static double TargetCost(double distance, double reach, double swings, bool blowNow, bool atMe, bool swinging,
            double protect, bool shooter, bool meleeUpon, int alliesOn)
        {
            double cost = 0.55 * Math.Max(0, distance - reach) + 0.45 * Math.Min(12, swings);
            if (blowNow) cost -= 3;
            if (atMe) cost -= 1.5;
            if (swinging) cost -= 1.5;
            cost -= 4 * Math.Max(0, protect);
            if (shooter) cost += meleeUpon ? 2 : -2;
            if (alliesOn == 1) cost -= 0.8;
            else if (alliesOn > 1) cost += 2.5 * (alliesOn - 1);
            return cost;
        }

        static double Flat(double ax, double az, double bx, double bz) => Math.Sqrt((ax - bx) * (ax - bx) + (az - bz) * (az - bz));

        static double Clamp(double v, double lo, double hi) => v < lo ? lo : v > hi ? hi : v;
    }
}
