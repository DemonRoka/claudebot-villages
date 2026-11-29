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
        IEnumerable<ItemSlot> ProductionSlots()
        {
            yield return bot.RightHandItemSlot;
            yield return bot.LeftHandItemSlot;
            foreach (ItemSlot slot in bag) yield return slot;
        }

        static float LiquidUnits(ItemStack liquid)
        {
            return liquid?.Collectible?.Attributes?["waterTightContainerProps"]["itemsPerLitre"].AsFloat(100) ?? 100;
        }

        JObject HeldLiquids()
        {
            var result = new JObject();
            foreach (ItemSlot slot in ProductionSlots())
            {
                if (slot.Empty || !(slot.Itemstack.Collectible is BlockLiquidContainerBase vessel)) continue;
                ItemStack liquid = vessel.GetContent(slot.Itemstack);
                if (liquid == null) continue;
                string code = liquid.Collectible.Code.Path;
                result[code] = ((double?)result[code] ?? 0) + slot.StackSize * liquid.StackSize / (double)LiquidUnits(liquid);
            }
            return result;
        }

        ItemSlot ProductionSingleVessel(ItemSlot slot)
        {
            if(slot.StackSize==1) return slot;
            foreach(ItemSlot empty in bag)
            {
                if(!empty.Empty) continue;
                empty.Itemstack=slot.TakeOut(1);slot.MarkDirty();empty.MarkDirty();SaveBag();
                return empty;
            }
            throw new TaskFail("need one free bag slot to separate a liquid vessel");
        }

        int ProductionFillVessel(BlockLiquidContainerBase vessel,ItemStack target,ItemStack liquid,float litres)
        {
            // 1.22's empty-vessel overload can return the requested amount even
            // when the source contains less. Account for the actual delta.
            int before=vessel.GetContent(target)?.StackSize ?? 0;
            vessel.TryPutLiquid(target,liquid,Math.Min(litres,liquid.StackSize/LiquidUnits(liquid)));
            return Math.Max(0,(vessel.GetContent(target)?.StackSize ?? 0)-before);
        }

        // Transfer only accepted units; never discard a different liquid or replace
        // a filled vessel. Quantities in the planning catalogue are litres.
        float PourHeldLiquid(BlockLiquidContainerBase target, BlockPos pos, string code, float litres)
        {
            float moved = 0;
            foreach (ItemSlot slot in ProductionSlots())
            {
                if (slot.Empty || !(slot.Itemstack.Collectible is BlockLiquidContainerBase source)) continue;
                while(!slot.Empty && moved+.0001f<litres)
                {
                    ItemStack liquid=source.GetContent(slot.Itemstack);
                    if(liquid==null || liquid.Collectible.Code.Path!=code) break;
                    var single=ProductionSingleVessel(slot);
                    int accepted=target.TryPutLiquid(pos,liquid,litres-moved);
                    if(accepted<=0) break;
                    source.TryTakeContent(single.Itemstack,accepted);single.MarkDirty();
                    moved+=accepted/LiquidUnits(liquid);
                }
                if (moved + .0001f >= litres) break;
            }
            SaveBag();sapi.World.BlockAccessor.GetBlockEntity(pos)?.MarkDirty(true);
            StoreLookClose(pos);            // it saw into what it poured into (StoreLooks.cs)
            return moved;
        }

        IEnumerable<object> LiquidTakeSkill(JObject o)
        {
            string code = ((string)o["what"] ?? "").TrimStart('=');
            float wanted = (float?)o["litres"] ?? 1;
            if (wanted <= 0 || wanted > 50) throw new TaskFail("liquidtake litres must be 0..50");
            foreach(object s in GatherSome(st=>ProductionVesselFits(st,code,Math.Min(wanted,10)),1,new int[1])) yield return s;
            BlockPos pos = TargetOf(o).AsBlockPos;
            string why = WorkBlocked(pos, ForPlayer(o));if (why != null) throw new TaskFail(why);
            foreach (object s in ReachToUse(pos)) yield return s;
            var be = sapi.World.BlockAccessor.GetBlockEntity(pos);
            if (be is BlockEntityBarrel barrel && barrel.Sealed) throw new TaskFail("the barrel is sealed");
            var sourceBlock = sapi.World.BlockAccessor.GetBlock(pos) as BlockLiquidContainerBase;
            var container = be as BlockEntityContainer;
            float moved = 0;
            foreach (ItemSlot targetSlot in ProductionSlots())
            {
                if (targetSlot.Empty || !(targetSlot.Itemstack.Collectible is BlockLiquidContainerBase target)) continue;
                ItemStack existing = target.GetContent(targetSlot.Itemstack);
                if (existing != null && existing.Collectible.Code.Path != code) continue;
                if(target.IsFull(targetSlot.Itemstack)) continue;
                var single=ProductionSingleVessel(targetSlot);
                int slots = sourceBlock != null ? 1 : container?.Inventory.Count ?? 0;
                for (int i = 0; i < slots; i++)
                {
                    ItemSlot from = sourceBlock == null ? container.Inventory[i] : null;
                    var nested = from?.Itemstack?.Collectible as BlockLiquidContainerBase;
                    ItemStack liquid = sourceBlock != null ? sourceBlock.GetContent(pos) : nested?.GetContent(from.Itemstack);
                    if (liquid == null || liquid.Collectible.Code.Path != code) continue;
                    if(from!=null && from.StackSize>1)
                    {
                        ItemSlot empty=null;foreach(ItemSlot candidate in container.Inventory) if(candidate.Empty){empty=candidate;break;}
                        if(empty==null) throw new TaskFail("need a free storage slot to split stacked liquid vessels");
                        empty.Itemstack=from.TakeOut(1);from.MarkDirty();empty.MarkDirty();from=empty;
                    }
                    PlayAnim("interactstatic");yield return .8;StopAnim("interactstatic");
                    int accepted = ProductionFillVessel(target,single.Itemstack,liquid,wanted-moved);
                    if (accepted <= 0) continue;
                    if (sourceBlock != null) sourceBlock.TryTakeContent(pos, accepted);
                    else { nested.TryTakeContent(from.Itemstack, accepted);from.MarkDirty(); }
                    moved += accepted / LiquidUnits(liquid);single.MarkDirty();SaveBag();be?.MarkDirty(true);
                    if (moved + .0001f >= wanted) break;
                    if(target.IsFull(single.Itemstack)) break;
                    if(sourceBlock==null && from!=container.Inventory[i]) i--; // more vessels in this source stack
                }
                if (moved + .0001f >= wanted) break;
            }
            StoreLookClose(pos);            // it saw into what it drew from (StoreLooks.cs)
            if (moved + .0001f < wanted) throw new TaskFail("took " + moved + " L " + code + "; need compatible vessel capacity or more liquid at " + P(pos));
            job.Status = "took " + moved + " L " + code + " from " + P(pos);
        }
    }
}
