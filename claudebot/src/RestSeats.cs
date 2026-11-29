using System;
using System.Collections.Generic;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.MathTools;

namespace ClaudeBot
{
    public partial class ClaudeBotSystem
    {
        // Reserved before walking, released by RestSkill's finally (also on cancellation).
        Vec3d restSeat;

        bool RestSeatFree(Vec3d seat, Vec3d fire)
        {
            if (seat == null || fire == null || seat.DistanceTo(fire) > 3.45 || HorizDist(seat, fire) < 1.8) return false;
            var p = new BlockPos((int)Math.Floor(seat.X), (int)Math.Floor(seat.Y), (int)Math.Floor(seat.Z), 0);
            string code = sapi.World.BlockAccessor.GetBlock(p).Code.Path;
            if (!code.StartsWith("plankslab-") || !code.Contains("-down-") || !Standable(p) || WorkBlocked(p, talkPartner) != null) return false;
            foreach (ClaudeBotSystem other in mgr.Bots)
                if (other != this && other.InWorld && other.restSeat != null && other.restSeat.DistanceTo(seat) < 0.9) return false;
            foreach (Entity entity in sapi.World.GetEntitiesAround(seat, 0.75f, 1.5f,
                         e => e != bot && e.Alive && e is EntityAgent))
                if (HorizDist(entity.ServerPos.XYZ, seat) < 0.75) return false;
            return true;
        }

        bool OnRestSeat(Vec3d seat)
        {
            Vec3d p = bot.ServerPos.XYZ;
            return Math.Floor(p.X) == Math.Floor(seat.X) && Math.Floor(p.Z) == Math.Floor(seat.Z)
                && Math.Abs(p.Y - seat.Y) < 0.12;
        }

        IEnumerable<object> WalkToRestSeat(Vec3d fire)
        {
            var candidates = new List<Vec3d>();
            if (restSeat != null && RestSeatFree(restSeat, fire)) candidates.Add(restSeat);
            var registry = BuildingBoxes.Of(sapi);
            if (registry != null)
                foreach (BlockPos p in registry.BenchSeatsNear(fire))
                {
                    var seat = new Vec3d(p.X + 0.5, p.Y + 0.5, p.Z + 0.5);
                    if (RestSeatFree(seat, fire) && (restSeat == null || restSeat.DistanceTo(seat) > 0.1)) candidates.Add(seat);
                }
            candidates.Sort((a, b) => bot.ServerPos.XYZ.SquareDistanceTo(a).CompareTo(bot.ServerPos.XYZ.SquareDistanceTo(b)));
            restSeat = null;
            int attempts = 0;
            foreach (Vec3d seat in candidates)
            {
                if (++attempts > 3) break;
                if (!RestSeatFree(seat, fire)) continue;
                restSeat = seat;
                bot.ServerControls.FloorSitting = false;
                bool reached = true;
                using (IEnumerator<object> walk = WalkTo(seat, 0.2).GetEnumerator())
                {
                    while (true)
                    {
                        object step;
                        try { if (!walk.MoveNext()) break; step = walk.Current; }
                        catch (TaskFail) { reached = false; break; }
                        yield return step;
                    }
                }
                // Let ordinary gravity settle feet onto the half slab; never teleport or alter blocks.
                yield return 0.3;
                if (reached && RestSeatFree(seat, fire) && OnRestSeat(seat))
                {
                    Progress("took a free bench seat at " + P(seat));
                    yield break;
                }
                restSeat = null;
            }
        }
    }
}
