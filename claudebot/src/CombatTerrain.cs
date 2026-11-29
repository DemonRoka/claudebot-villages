using System;
using System.Collections.Generic;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.MathTools;

namespace ClaudeBot
{
    public partial class ClaudeBotSystem
    {
        const double CombatRouteGrid = 0.5;
        const int CombatRouteDepth = 9;
        const int CombatRouteBudget = 100;

        bool BelowBattleLedge(Entity target) => bot.ServerPos.Y - target.ServerPos.Y > 4;

        struct CombatRouteNode
        {
            public int X, Z, Parent, Depth;
            public double Travel;
            public Vec3d Point;
        }

        /// <summary>Search a small patch of supported ground when none of the straight dodges fits.</summary>
        List<Vec3d> FindCombatRoute(Vec3d from, Vec3d enemy, Entity coverFrom = null)
        {
            double initialDistance = HorizDist(from, enemy);
            double closest = Math.Max(0, initialDistance - 0.4);
            int startX = (int)Math.Round(from.X / CombatRouteGrid);
            int startZ = (int)Math.Round(from.Z / CombatRouteGrid);
            var nodes = new List<CombatRouteNode>(CombatRouteBudget + 1) { new CombatRouteNode
            {
                X = startX, Z = startZ, Point = from, Parent = -1
            } };
            var visited = new HashSet<(int, int)>();
            int bestNode = -1;
            double bestScore = 0.08;

            for (int index = 0; index < nodes.Count && nodes.Count <= CombatRouteBudget; index++)
            {
                CombatRouteNode current = nodes[index];
                if (current.Depth >= CombatRouteDepth) continue;
                for (int dx = -1; dx <= 1 && nodes.Count <= CombatRouteBudget; dx++)
                for (int dz = -1; dz <= 1 && nodes.Count <= CombatRouteBudget; dz++)
                {
                    if (index != 0 && dx == 0 && dz == 0) continue;
                    int x = current.X + dx, z = current.Z + dz;
                    if (visited.Contains((x, z))) continue;
                    var point = new Vec3d(x * CombatRouteGrid, from.Y, z * CombatRouteGrid);
                    double step = HorizDist(point, current.Point);
                    if (step < 0.08) continue;
                    if (!CombatRouteSegment(current.Point, point, enemy, closest)) continue;
                    visited.Add((x, z));
                    double travel = current.Travel + step;
                    double distance = HorizDist(point, enemy);
                    double score = distance - initialDistance - travel * 0.16;
                    if (coverFrom != null)
                        score = CoveredFrom(point, coverFrom) ? 8 - travel - Math.Max(0, distance - initialDistance) * 0.2 : -1;
                    if (score > bestScore)
                    {
                        bestScore = score;
                        bestNode = nodes.Count;
                    }
                    nodes.Add(new CombatRouteNode
                    {
                        X = x, Z = z, Parent = index, Depth = current.Depth + 1, Travel = travel, Point = point
                    });
                }
            }

            if (bestNode < 0) return null;
            var route = new List<Vec3d>(CombatRouteDepth);
            for (int index = bestNode; index > 0; index = nodes[index].Parent) route.Add(nodes[index].Point);
            route.Reverse();
            // Merge only sections whose whole chord has the same clearance and separation checks.
            var waypoints = new List<Vec3d>();
            Vec3d anchor = from;
            for (int index = 0; index < route.Count;)
            {
                int next = route.Count - 1;
                while (next > index && !CombatRouteSegment(anchor, route[next], enemy, closest)) next--;
                anchor = route[next];
                waypoints.Add(anchor);
                index = next + 1;
            }
            return waypoints;
        }

        bool CombatRouteSegment(Vec3d from, Vec3d to, Vec3d enemy, double closest)
        {
            double length = HorizDist(from, to);
            int slices = Math.Max(1, (int)Math.Ceiling(length / 0.2));
            for (int i = 1; i <= slices; i++)
            {
                double fraction = (double)i / slices;
                Vec3d point = from.AddCopy((to.X - from.X) * fraction, 0, (to.Z - from.Z) * fraction);
                if (HorizDist(point, enemy) < closest || !CombatFooting(point)) return false;
            }
            return true;
        }

        const double SpotLook = 1.5;        // beyond the blow's reach: how far a spot for a clear blow is still looked for
        const double SpotRadius = 3;
        const int SpotTries = 6;            // steps to a spot without a blow in between; then the ordinary walk

        /// <summary>
        /// The nearest place a straight step on footing reaches from which the weapon's own blow would land on the creature
        /// where it stands (in reach, nothing between); of equally near ones the farthest from it. Null: none within 3 m.
        /// </summary>
        Vec3d BlowSpot(Entity foe, Vec3d feet)
        {
            if (foe.SelectionBox == null) return null;
            Vec3d enemy = foe.ServerPos.XYZ;
            double range = WeaponRange() + FightSlack() - 0.1;
            for (double radius = 0.5; radius <= SpotRadius; radius += 0.25)
            {
                Vec3d best = null;
                double farthest = -1;
                for (int i = 0; i < 16; i++)
                {
                    double heading = i * Math.PI / 8;
                    Vec3d point = feet.AddCopy(Math.Cos(heading) * radius, 0, Math.Sin(heading) * radius);
                    double distance = HorizDist(point, enemy);
                    if (distance <= farthest) continue;
                    // The reach first (numbers), then the blocks: the footing on the way and the blow's line.
                    Vec3d from = MeleeOrigin(point), hit = NearestBlowPoint(foe, from);
                    if (from.DistanceTo(hit) > range || !CombatRouteSegment(feet, point, enemy, 0) || !MeleeLineClear(from, hit)) continue;
                    best = point;
                    farthest = distance;
                }
                if (best != null) return best;
            }
            return null;
        }

        /// <summary>The step to a <see cref="BlowSpot"/> at a walk, left as soon as a blow would land or it swings.</summary>
        IEnumerable<object> StepToBlowSpot(Fight f, Vec3d spot)
        {
            bool moving = false;
            double until = Seconds + 0.3 + HorizDist(bot.ServerPos.XYZ, spot) / 2;
            try
            {
                while (f.Foe.Alive && Seconds < until && bot.OnGround && !bot.FeetInLiquid &&
                    !SwingingAtBody(f.Foe) && BlowTarget(f.Foe, FightSlack()) == null)
                {
                    Vec3d feet = bot.ServerPos.XYZ;
                    double left = HorizDist(feet, spot);
                    if (left <= 0.1) yield break;
                    if (!moving) TakeControls();
                    moving = true;
                    combatBackstepping = true;
                    combatStepWaypoint = spot;
                    FaceTowards(f.Foe.ServerPos.XYZ);
                    bot.ServerControls.Forward = true;
                    bot.ServerControls.Sprint = false;
                    double speed = WalkSpeed / Math.Max(0.3, left);     // (slower over the last 0.3)
                    bot.ServerControls.WalkVector.Set((spot.X - feet.X) * speed, 0, (spot.Z - feet.Z) * speed);
                    yield return null;
                }
            }
            finally
            {
                combatBackstepping = false;
                combatStepWaypoint = null;
                if (moving) ReleaseControls();
            }
        }

        Vec3d FollowCombatRoute(Fight f, Vec3d feet, Vec3d enemy)
        {
            if (f.TerrainRoute == null) return null;
            double distance = HorizDist(feet, enemy);
            while (Seconds < f.TerrainUntil && f.TerrainWaypoint < f.TerrainRoute.Count)
            {
                Vec3d waypoint = f.TerrainRoute[f.TerrainWaypoint];
                double remaining = HorizDist(feet, waypoint);
                if (Math.Abs(waypoint.Y - feet.Y) > 0.15) break;
                if (remaining <= 0.17)
                {
                    f.TerrainWaypoints++;
                    f.TerrainWaypoint++;
                    continue;
                }
                Vec3d destination = f.TerrainRoute[f.TerrainRoute.Count - 1];
                if (HorizDist(destination, enemy) + 0.2 < distance ||
                    !CombatRouteSegment(feet, waypoint, enemy, Math.Max(0, distance - 0.4))) break;
                combatStepWaypoint = waypoint;
                double divisor = Math.Max(0.5, remaining);
                return new Vec3d((waypoint.X - feet.X) / divisor, 0, (waypoint.Z - feet.Z) / divisor);
            }
            if (f.TerrainWaypoint < f.TerrainRoute.Count) f.TerrainRetryAt = Seconds + 0.55;
            f.TerrainRoute = null;
            return null;
        }
    }
}
