using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    public partial class ClaudeBotSystem
    {
        // Lake ice belongs to the fluid layer. Its own OnBlockBroken restores the original water;
        // glacier ice and custom ice which stays ice when broken are not water sources.
        bool PondSurface(BlockPos p, bool allowIce)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Block fluid = ba.GetBlock(p, BlockLayersAccess.Fluid);
            bool ice = allowIce && fluid is BlockLakeIce
                && !(fluid.Attributes?["stayIceWhenBroken"].AsBool(false) ?? false);
            if (fluid.LiquidCode != "water" && !ice) return false;
            if (ba.GetBlock(p.UpCopy(), BlockLayersAccess.Fluid).Id != 0) return false;
            Block solid = ba.GetBlock(p, BlockLayersAccess.Solid);
            if (solid.GetCollisionBoxes(ba, p)?.Length > 0) return false;
            Block above = ba.GetBlock(p.UpCopy(), BlockLayersAccess.Solid);
            if (above.GetCollisionBoxes(ba, p.UpCopy())?.Length > 0 && !above.Code.Path.StartsWith("snowlayer")) return false;
            return true;
        }

        bool DryWaterBank(BlockPos p)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            return Standable(p) && ba.GetBlock(p, BlockLayersAccess.Fluid).Id == 0
                && ba.GetBlock(p.DownCopy(), BlockLayersAccess.Fluid).Id == 0
                && ba.GetBlock(p.DownCopy(), BlockLayersAccess.Solid).BlockMaterial != EnumBlockMaterial.Ice;
        }

        // Farmland stands at y+0.9375. Floor(Y) names the supporting soil,
        // not the walking cell above it. Use the same cell convention as WaterBank.
        bool DryWaterBankAtFeet()
        {
            Vec3d feet = bot.ServerPos.XYZ;
            // Entity collision separation can leave feet ~0.12 above a full
            // block. Do not mistake that small offset for the next air cell.
            var cell = new BlockPos((int)Math.Floor(feet.X), (int)Math.Ceiling(feet.Y - 0.2),
                                   (int)Math.Floor(feet.Z), 0);
            return DryWaterBank(cell);
        }

        BlockPos WaterBank(BlockPos water)
        {
            BlockPos best = null;
            double bestDistance = double.MaxValue;
            foreach (BlockFacing side in BlockFacing.HORIZONTALS)
            foreach (int dy in new[] { 1, 0, 2 })
            {
                BlockPos p = water.AddCopy(side).Add(0, dy, 0);
                if (!DryWaterBank(p)) continue;
                double distance = Center(p).SquareDistanceTo(bot.ServerPos.XYZ);
                if (distance < bestDistance) { best = p; bestDistance = distance; }
            }
            return best;
        }

        BlockPos SaltWaterNear(Vec3d around, int r)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            r = Math.Min(r, 32);        // (said on a failure only; the load of a wide look kept small)
            BlockPos best = null;
            double bestDistance = double.MaxValue;
            int cx = (int)Math.Floor(around.X), cy = (int)Math.Floor(around.Y), cz = (int)Math.Floor(around.Z);
            for (int x = cx - r; x <= cx + r; x++)
            for (int z = cz - r; z <= cz + r; z++)
            for (int y = cy - 6; y <= cy + 4; y++)
            {
                var p = new BlockPos(x, y, z, 0);
                if (ba.GetBlock(p, BlockLayersAccess.Fluid).LiquidCode != "saltwater") continue;
                double distance = Center(p).SquareDistanceTo(around);
                if (distance < bestDistance) { best = p; bestDistance = distance; }
            }
            return best;
        }

        BlockPos FreshWater(Vec3d around, int r, out BlockPos stand, bool allowIce = false)
        {
            stand = null;
            BlockPos best = null;
            double bestDistance = double.MaxValue;
            int cx = (int)Math.Floor(around.X), cy = (int)Math.Floor(around.Y), cz = (int)Math.Floor(around.Z);
            for (int x = cx - r; x <= cx + r; x++)
            for (int z = cz - r; z <= cz + r; z++)
            for (int y = cy - 6; y <= cy + 4; y++)
            {
                var p = new BlockPos(x, y, z, 0);
                if (!PondSurface(p, allowIce)) continue;
                double distance = Center(p).SquareDistanceTo(around);
                if (distance >= bestDistance) continue;
                BlockPos bank = WaterBank(p);
                if (bank == null) continue;
                best = p; stand = bank; bestDistance = distance;
            }
            return best;
        }

        /// <summary>Reach real fresh water from a dry bank; open one cell of ordinary lake ice if needed.
        /// No water is created by the mod. Snow/ice are broken with the usual mining time, wear and vanilla callback.</summary>
        IEnumerable<object> ReachFreshWater(JObject o, BlockPos[] result, int defaultRadius)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var exact = o["at"] as JArray;
            bool allowIce = (bool?)o["ice"] ?? true;
            Vec3d around = exact != null && exact.Count >= 3
                ? new Vec3d((double)exact[0], (double)exact[1], (double)exact[2])
                : o["x"] != null || o["pos"] != null ? TargetOf(o) : bot.ServerPos.XYZ;
            // 32 by default; a chain that knows no water near (a barrel of limewater far from a pond, 15.11 «Проба» e134: «no fresh
            // water … within 32 m» ×8 in 45 minutes, the pond 67 m off) asks r=64 — 80 at most, the load of the area grows with it.
            int r = Math.Max(1, Math.Min(80, (int?)o["r"] ?? defaultRadius));
            int cx = (int)Math.Floor(around.X), cz = (int)Math.Floor(around.Z);
            for (int i = 0; i < 40 && LoadArea(cx - r, cz - r, cx + r, cz + r) > 0; i++) yield return 0.25;
            if (exact == null && o["x"] != null && o["y"] == null && o["pos"] == null) around = TargetOf(o);
            BlockPos water, bank;
            if (exact != null && exact.Count >= 3)
            {
                water = new BlockPos((int)exact[0], (int)exact[1], (int)exact[2], 0);
                bank = PondSurface(water, allowIce) ? WaterBank(water) : null;
            }
            else
            {
                water = FreshWater(around, r, out bank); // prefer already open water
                if (water == null && allowIce) water = FreshWater(around, r, out bank, true);
            }
            if (water == null || bank == null)
            {
                // The sea is no fresh water: said so, as a player tastes it (24.11 «Проба» e286: Ульяна at the sea, rinse r=32,
                // r=8, r=6 — «no fresh water» each time, not knowing the water by her feet was salt).
                BlockPos sea = SaltWaterNear(around, r);
                throw new TaskFail("no fresh water or usable lake ice with a dry bank within " + r + " m"
                    + (sea != null ? "; the water at " + P(sea) + " is salt (the sea): bowls are rinsed and buckets filled"
                        + " in fresh water — a lake, a river, a pond (где вода)" : ""));
            }
            // Stop inside the bank cell, with room for the body's final movement
            // after Stop(). A border position can slide over the hole as ice opens.
            var bankCenter = new Vec3d(bank.X + 0.5 + (bank.X - water.X) * 0.2, bank.Y,
                                      bank.Z + 0.5 + (bank.Z - water.Z) * 0.2);
            foreach (object step in WalkTo(bankCenter, 0.1)) yield return step;
            if (!DryWaterBankAtFeet() || bot.ServerPos.DistanceTo(Center(water)) > 2.5)
                throw new TaskFail("cannot reach the water while standing on dry land");
            // Recheck the actual world after walking. Do not break a building or new obstruction.
            if (!PondSurface(water, allowIce)) throw new TaskFail("the water access changed while I walked to it");
            BlockPos snow = water.UpCopy();
            Block above = ba.GetBlock(snow, BlockLayersAccess.Solid);
            if (above.Code.Path.StartsWith("snowlayer"))
            {
                string denied = WorkBlocked(snow, ForPlayer(o));
                if (denied != null) throw new TaskFail(denied);
                if (!CanHit(snow)) throw new TaskFail("cannot clear the snow from the dry bank");
                var outcome = new string[2];
                foreach (object step in DigBlock(snow, outcome)) yield return step;
                if (ba.GetBlock(snow, BlockLayersAccess.Solid).Code.Path.StartsWith("snowlayer"))
                    throw new TaskFail(outcome[1] ?? outcome[0] ?? "snow still covers the water");
            }
            Block fluid = ba.GetBlock(water, BlockLayersAccess.Fluid);
            if (fluid is BlockLakeIce)
            {
                if (!allowIce || !PondSurface(water, true)) throw new TaskFail("this ice cannot be opened for fresh water");
                string denied = WorkBlocked(water, ForPlayer(o));
                if (denied != null) throw new TaskFail(denied);
                if (!CanHit(water)) throw new TaskFail("cannot break the lake ice from the dry bank");
                Progress("opening lake ice from dry bank at " + P(water));
                var outcome = new string[2];
                foreach (object step in DigBlock(water, outcome)) yield return step;
                if (ba.GetBlock(water, BlockLayersAccess.Fluid).LiquidCode != "water")
                    throw new TaskFail(outcome[1] ?? outcome[0] ?? "the ice did not open into fresh water");
            }
            if (!PondSurface(water, false) || !DryWaterBankAtFeet())
                throw new TaskFail("the water or dry bank is no longer available");
            result[0] = water;
        }
    }
}
