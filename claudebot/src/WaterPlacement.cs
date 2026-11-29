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
        // The player's SpillContents requires a non-null IPlayer in WorldMap.TryAccess.
        // This NPC adapter uses the same liquid properties, native content removal and fluid-layer
        // updates after WorkBlocked checks. A prepared one-cell basin prevents flooding slopes.
        string WaterBasinProblem(BlockPos p, JObject o, bool allowSoil = false, bool hasWater = false)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            string denied = WorkBlocked(p, ForPlayer(o));
            if (denied != null) return denied;
            Block middle = ba.GetBlock(p, BlockLayersAccess.Solid);
            bool soil = allowSoil && middle.Code.Path.StartsWith("soil-") && ba.GetBlockEntity(p) == null;
            Block fluid = ba.GetBlock(p, BlockLayersAccess.Fluid);
            bool expectedWater = hasWater && fluid.LiquidCode == "water" && fluid.LiquidLevel == 7;
            if ((middle.Id != 0 && !soil) || (fluid.Id != 0 && !expectedWater))
                return "the water basin is not empty at " + P(p);
            if (ba.GetBlock(p.UpCopy(), BlockLayersAccess.Solid).Id != 0 || ba.GetBlock(p.UpCopy(), BlockLayersAccess.Fluid).Id != 0)
                return "the water basin has a covered opening at " + P(p);
            foreach (BlockFacing side in new[] { BlockFacing.DOWN, BlockFacing.NORTH, BlockFacing.EAST, BlockFacing.SOUTH, BlockFacing.WEST })
            {
                BlockPos wall = p.AddCopy(side);
                Block block = ba.GetBlock(wall, BlockLayersAccess.Solid);
                if (block.Id == 0 || block.GetLiquidBarrierHeightOnSide(side.Opposite, wall) < 1f)
                    return "the water basin needs a solid floor and four walls at " + P(p);
            }
            return UseCheck(p.DownCopy(), o, "basin floor");
        }

        IEnumerable<object> PourWater(JObject o)
        {
            if (sapi.World.Config.GetBool("noLiquidSourceTransport", false))
                throw new TaskFail("this world's rules do not allow carrying water sources");
            var at = o["at"] as JArray;
            if (at == null || at.Count != 3) throw new TaskFail("water pour needs exact at=[x,y,z] of a prepared basin");
            var p = new BlockPos((int)at[0], (int)at[1], (int)at[2], 0);
            IBlockAccessor ba = sapi.World.BlockAccessor;
            for (int i = 0; i < 40 && LoadArea(p.X - 2, p.Z - 2, p.X + 2, p.Z + 2) > 0; i++) yield return 0.25;
            if (ba.GetBlock(p, BlockLayersAccess.Fluid).LiquidCode == "water")
            {
                string existingProblem = WaterBasinProblem(p, o, false, true);
                if (existingProblem != null) throw new TaskFail(existingProblem);
                job.Status = "fresh water already at " + P(p) + "; no water spent";
                yield break;
            }
            bool prepare = (bool?)o["prepare"] ?? false;
            string problem = WaterBasinProblem(p, o, prepare);
            if (problem != null) throw new TaskFail(problem);
            string what = (string)o["what"];
            System.Func<ItemStack, bool> named = what == null ? (System.Func<ItemStack, bool>)(st => st != null) : Matcher(what);
            System.Func<ItemStack, bool> usable = st => named(st) && WaterIn(st) >= 10f
                && ((BlockLiquidContainerBase)st.Collectible).AllowHeldLiquidTransfer;
            ItemSlot vessel = null;
            var carried = new List<ItemSlot> { bot.RightHandItemSlot, bot.LeftHandItemSlot };
            for (int i = 0; i < bag.Count; i++) carried.Add(bag[i]);
            foreach (ItemSlot slot in carried) if (!slot.Empty && usable(slot.Itemstack)) { vessel = slot; break; }
            var from = o["source"] as JArray;
            if (vessel == null && from != null && from.Count == 3)
            {
                foreach (object step in WaterSkill(new JObject { ["what"] = what ?? "woodbucket", ["at"] = from.DeepClone() }))
                    yield return step;
                foreach (ItemSlot slot in carried) if (!slot.Empty && usable(slot.Itemstack)) { vessel = slot; break; }
            }
            if (vessel == null) throw new TaskFail("need a carried container with at least 10 litres of fresh water; fill a wooden bucket first");
            var lc = (BlockLiquidContainerBase)vessel.Itemstack.Collectible;
            var props = lc.GetContentProps(vessel.Itemstack);
            if (props == null || !props.AllowSpill || props.WhenSpilled == null
                || props.WhenSpilled.Action != WaterTightContainableProps.EnumSpilledAction.PlaceBlock)
                throw new TaskFail("the game does not allow this water to be poured as a source");
            // Read the patched asset properties without crossing the game's .NET10 Dictionary
            // boundary, which the source-mod compiler cannot reference directly.
            var spill = lc.GetContent(vessel.Itemstack).Collectible.Attributes["waterTightContainerProps"]["whenSpilled"];
            string sourceCode = spill["stackByFillLevel"][((int)WaterIn(vessel.Itemstack)).ToString()]["code"].AsString(null)
                ?? spill["stack"]["code"].AsString(null);
            Block source = sourceCode == null ? null : sapi.World.GetBlock(new AssetLocation(sourceCode));
            if (source == null || source.LiquidCode != "water" || source.LiquidLevel != 7)
                throw new TaskFail("this volume of water cannot make a permanent source under the game's rules");
            BlockPos bank = WaterBank(p);
            if (bank == null) throw new TaskFail("no dry bank beside the prepared water basin");
            foreach (object step in WalkTo(new Vec3d(bank.X + 0.5, bank.Y, bank.Z + 0.5), 0.35)) yield return step;
            problem = WaterBasinProblem(p, o, prepare);
            if (problem != null) throw new TaskFail(problem);
            if (prepare && ba.GetBlock(p, BlockLayersAccess.Solid).Id != 0)
            {
                var outcome = new string[2];
                foreach (object step in DigBlock(p, outcome)) yield return step;
                problem = WaterBasinProblem(p, o);
                if (problem != null) throw new TaskFail(outcome[1] ?? outcome[0] ?? problem);
            }
            FaceTowards(Center(p));
            PlayAnim("interactstatic");
            try { yield return 0.6; }
            finally { StopAnim("interactstatic"); }
            problem = WaterBasinProblem(p, o);
            if (problem != null) throw new TaskFail(problem);
            if (!DryWaterBank(bot.ServerPos.AsBlockPos) || bot.ServerPos.DistanceTo(Center(p)) > 2.5)
                throw new TaskFail("cannot pour water from dry land beside the basin");
            if (vessel.Empty || !usable(vessel.Itemstack)) throw new TaskFail("the filled water container changed while I walked");
            // No yield while the vessel is detached. Cancellation cannot discard it.
            lc = (BlockLiquidContainerBase)vessel.Itemstack.Collectible;
            var one = new DummySlot(vessel.TakeOut(1));
            float before = WaterIn(one.Itemstack), after = before;
            try
            {
                ItemStack liquid = lc.TryTakeContent(one.Itemstack, lc.GetContent(one.Itemstack).StackSize);
                if (liquid == null) throw new TaskFail("the bucket no longer contains fresh water");
                try
                {
                    ba.SetBlock(source.Id, p, BlockLayersAccess.Fluid);
                    ba.TriggerNeighbourBlockUpdate(p);
                    source.OnNeighbourBlockChange(sapi.World, p, p.DownCopy());
                    ba.MarkBlockDirty(p);
                }
                catch
                {
                    // Refund only if placement did not happen. Never duplicate an existing source.
                    if (ba.GetBlock(p, BlockLayersAccess.Fluid).Id != source.Id)
                        lc.TryPutLiquid(one.Itemstack, liquid, before);
                    throw;
                }
                after = WaterIn(one.Itemstack);
            }
            finally
            {
                ItemStack rest = PutInBag(one.Itemstack);
                if (rest != null) sapi.World.SpawnItemEntity(rest, bot.ServerPos.XYZ.AddCopy(0, 0.5, 0));
                vessel.MarkDirty();
                SyncGear();
                SaveBag();
            }
            if (ba.GetBlock(p, BlockLayersAccess.Fluid).LiquidCode != "water" || after >= before)
                throw new TaskFail("the bucket did not fill the basin; water spent " + (before - after) + " litres");
            sapi.World.PlaySoundAt(new AssetLocation("game:sounds/effect/water-pour"), p, 0, null);
            // Neighbour updates can reveal unsupported terrain. A spilled source is not yet a
            // working irrigation basin: verify retention after the native fluid update.
            yield return 2.0;
            problem = WaterBasinProblem(p, o, false, true);
            Block settled = ba.GetBlock(p, BlockLayersAccess.Fluid);
            if (problem != null || settled.LiquidCode != "water" || settled.LiquidLevel != 7)
                throw new TaskFail("water was poured but the basin did not retain a source; inspect its floor and walls; container recovered");
            job.Status = "poured " + (before - after) + " litres of fresh water into basin at " + P(p) + "; container recovered";
        }
    }
}
