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
        bool ProductionVesselFits(ItemStack stack,string liquid,float capacity)
        {
            if(!(stack?.Collectible is BlockLiquidContainerTopOpened vessel)) return false;
            var contents=vessel.GetContent(stack);
            return (contents==null || contents.Collectible.Code.Path==liquid)
                && vessel.CapacityLitres-vessel.GetCurrentLitres(stack)+.001>=capacity;
        }
        ItemSlot ProductionVessel(string liquid, float capacity)
        {
            foreach (ItemSlot slot in ProductionSlots())
            {
                if (slot.Empty || !(slot.Itemstack.Collectible is BlockLiquidContainerTopOpened vessel)) continue;
                ItemStack contents = vessel.GetContent(slot.Itemstack);
                if (contents != null && contents.Collectible.Code.Path != liquid) continue;
                if (vessel.CapacityLitres - vessel.GetCurrentLitres(slot.Itemstack) + .001 >= capacity) return slot;
            }
            throw new TaskFail("need a compatible vessel with " + capacity + " L free for " + liquid);
        }

        IEnumerable<object> ProductionPress(JObject recipe, JObject record)
        {
            var pos = ProductionPos(record);
            var press = sapi.World.BlockAccessor.GetBlockEntity(pos) as BlockEntityFruitPress;
            if (press == null) throw new TaskFail("fruit press missing");
            var mash = press.Inventory[0];var bucket = press.Inventory[1];
            float litres = (float)recipe["quantity"];
            if ((string)record["phase"] == "new")
            {
                if (!mash.Empty || !bucket.Empty) throw new TaskFail("fruit press is occupied", "busy");
                int n = (int)recipe["needs"][0]["n"];
                var fruit = ProductionItem((string)recipe["input"], n);
                var props = (JuiceableProperties)ProductionCall(press, "getJuiceableProps", fruit.Itemstack);
                foreach(object s in GatherSome(st=>ProductionVesselFits(st,(string)recipe["output"],litres),1,new int[1])) yield return s;
                foreach(object s in ReachToUse(pos)) yield return s;
                fruit=ProductionItem((string)recipe["input"],n);
                var receiver = ProductionVessel((string)recipe["output"], litres);
                if (props?.PressedStack?.ResolvedItemstack == null) throw new TaskFail("fruit is not pressable");
                PlayAnim("interactstatic");yield return .8;StopAnim("interactstatic");
                record["phase"] = "loading";SaveProduction(record);
                ProductionLoad(receiver, bucket, 1);
                mash.Itemstack = props.PressedStack.ResolvedItemstack.Clone();mash.Itemstack.StackSize = 1;
                mash.Itemstack.Attributes.SetDouble("juiceableLitresLeft", litres);
                mash.Itemstack.Attributes.SetDouble("juiceableLitresTransfered", 0);
                mash.Itemstack.Attributes.SetDouble("squeezeRel", 1);
                ProductionWrite(press,"dryStackSize",GameMath.RoundRandom(sapi.World.Rand,litres*props.PressedDryRatio));
                fruit.TakeOut(n);fruit.MarkDirty();mash.MarkDirty();press.MarkDirty(true);
                record["phase"] = "working";SaveProduction(record);
            }
            if ((string)record["phase"] == "loading") throw new TaskFail("uncertain fruit press transfer; inspect saved batch");
            if ((string)record["phase"] == "working")
            {
                if (mash.Empty || bucket.Empty) throw new TaskFail("fruit press batch or receiving vessel was removed");
                var meta = (AnimationMetaData)ProductionRead(press,"compressAnimMeta");
                var animation = ProductionRead(press,"animUtil");
                meta.AnimationSpeed = .5f;
                ProductionCall(animation,"StartAnimation",meta);
                ProductionWrite(press,"lastLiquidTransferTotalHours",sapi.World.Calendar.TotalHours);
                if ((long)ProductionRead(press,"listenerId") == 0)
                    ProductionWrite(press,"listenerId",press.RegisterGameTickListener(dt=>ProductionCall(press,"onTick100msServer",dt),25));
                try
                {
                    while (!mash.Empty && mash.Itemstack.Attributes.GetDouble("juiceableLitresLeft") >= .01)
                    {
                        if (sapi.World.BlockAccessor.GetBlockEntity(pos)!=press) throw new TaskFail("fruit press removed");
                        if (bucket.Empty || !(bucket.Itemstack.Collectible is BlockLiquidContainerBase receiver) || receiver.IsFull(bucket.Itemstack))
                            throw new TaskFail("fruit press receiver is missing or full; squeezing stopped");
                        press.OnBlockInteractStep(1,null,EnumFruitPressSection.Screw);
                        Progress("pressing " + (string)recipe["input"] + "; " + mash.Itemstack.Attributes.GetDouble("juiceableLitresLeft").ToString("0.00") + " L remaining");
                        yield return .25;
                    }
                }
                finally { press.OnBlockInteractStop(0,null);press.MarkDirty(true); }
                ProductionCall(press,"convertDryMash");
                ProductionCall(animation,"StopAnimation","compress");
                record["phase"] = "collecting";SaveProduction(record);
            }
            ProductionTake(bucket);ProductionTake(mash);press.MarkDirty(true);
        }

        IEnumerable<object> ProductionIgnite(Action ignite)
        {
            if (!Equip(IsIgniter)) foreach(object s in Fetch("firestarter|torch-basic-lit")) yield return s;
            if (!IsIgniter(bot.RightHandItemSlot.Itemstack)) throw new TaskFail("need firestarter or lit torch");
            PlayAnim("interactstatic");yield return 3.0;StopAnim("interactstatic");
            ignite();
            var hand=bot.RightHandItemSlot;
            if (hand.Itemstack.Collectible.Code.Path.StartsWith("firestarter")) hand.Itemstack.Collectible.DamageItem(sapi.World,bot,hand);
            hand.MarkDirty();SaveBag();
        }

        IEnumerable<object> ProductionDistill(JObject recipe, JObject record)
        {
            var pos=ProductionPos(record);
            var boiler=sapi.World.BlockAccessor.GetBlockEntity(pos) as BlockEntityBoiler;
            if(boiler==null) throw new TaskFail("boiler missing");
            BlockEntityCondenser condenser=null;
            foreach(var face in BlockFacing.HORIZONTALS)
                if(sapi.World.BlockAccessor.GetBlockEntity(pos.AddCopy(face)) is BlockEntityCondenser found)
                {
                    if(condenser!=null) throw new TaskFail("multiple condensers; use a dedicated boiler/condenser pair");
                    condenser=found;
                }
            if(condenser==null) throw new TaskFail("boiler needs an adjacent condenser");
            string blocked=WorkBlocked(condenser.Pos,null);if(blocked!=null) throw new TaskFail(blocked);
            var receiver=condenser.Inventory[1];
            if((string)record["phase"]=="new")
            {
                if(boiler.InputStack!=null || !receiver.Empty) throw new TaskFail("distillation station is occupied","busy");
                // Cooling water is a real input. No-water distillation loses half
                // the output in the game, so it cannot promise this recipe yield.
                var cool=condenser.Inventory[0];
                if(cool.Empty || cool.Itemstack.Collectible.Code.Path!="waterportion" || cool.StackSize/LiquidUnits(cool.Itemstack)<1)
                {
                    if(!cool.Empty && cool.Itemstack.Collectible.Code.Path!="waterportion") throw new TaskFail("condenser holds another liquid");
                    if(((float?)HeldLiquids()["waterportion"] ?? 0)<1)
                        foreach(object s in WaterSkill(new JObject{["what"]="woodbucket"})) yield return s;
                    foreach(object s in ReachToUse(condenser.Pos)) yield return s;
                    if(PourHeldLiquid((BlockLiquidContainerBase)condenser.Block,condenser.Pos,"waterportion",1)<.999f)
                        throw new TaskFail("could not supply condenser cooling water");
                }
                foreach(object s in GatherSome(st=>ProductionVesselFits(st,(string)recipe["output"],(float)recipe["quantity"]),1,new int[1])) yield return s;
                var vessel=ProductionVessel((string)recipe["output"],(float)recipe["quantity"]);
                foreach(object s in ReachToUse(pos)) yield return s;
                record["phase"]="loading";SaveProduction(record);
                ProductionLoad(vessel,receiver,1);
                float needed=(float)recipe["needs"][0]["n"];
                float moved=PourHeldLiquid((BlockLiquidContainerBase)boiler.Block,pos,(string)recipe["input"],needed);
                if(moved+.001f<needed) throw new TaskFail("insufficient liquid; partially loaded boiler preserved");
                record["phase"]="working";SaveProduction(record);
            }
            if((string)record["phase"]=="loading") throw new TaskFail("uncertain distillation loading; inspect saved batch");
            while(boiler.InputStack!=null)
            {
                if(sapi.World.BlockAccessor.GetBlockEntity(pos)!=boiler || sapi.World.BlockAccessor.GetBlockEntity(condenser.Pos)!=condenser)
                    throw new TaskFail("distillation station changed");
                if(receiver.Empty || condenser.Inventory[0].Empty) throw new TaskFail("distillation receiver or cooling water missing");
                if(!boiler.IsBurning)
                {
                    while(boiler.firepitStage<5 || boiler.fuelHours<=0)
                    {
                        bool grass=boiler.firepitStage==0;
                        var fuel=ProductionItem(grass?"drygrass":"firewood");
                        PlayAnim("interactstatic");yield return .8;StopAnim("interactstatic");
                        fuel.TakeOut(1);fuel.MarkDirty();
                        if(boiler.firepitStage<5) boiler.firepitStage++;
                        else if(boiler.firepitStage==7) boiler.firepitStage=5;
                        if(!grass) boiler.fuelHours=Math.Max(2,boiler.fuelHours+2);
                        boiler.MarkDirty(true);SaveBag();
                    }
                    foreach(object s in ProductionIgnite(()=>boiler.TryIgnite())) yield return s;
                }
                Progress("distilling " +(string)recipe["input"]+"; "+boiler.InputStackTemp.ToString("0")+" C");yield return 1.0;
            }
            record["phase"]="collecting";SaveProduction(record);
            ProductionTake(receiver);condenser.MarkDirty(true);
        }
    }
}
