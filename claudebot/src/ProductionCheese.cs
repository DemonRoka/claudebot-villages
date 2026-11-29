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
        IEnumerable<object> ProductionCurds(JObject recipe,JObject record)
        {
            var pos=ProductionPos(record);var ba=sapi.World.BlockAccessor;
            BlockPos table;
            if(record["table"] is JArray at) table=new BlockPos((int)at[0],(int)at[1],(int)at[2],0);
            else
            {
                table=PieTable(new JObject());
                if(table==null) throw new TaskFail("cheese needs a clear work table within 16 m");
                record["table"]=new JArray(table.X,table.Y,table.Z);SaveProduction(record);
            }
            var top=table.UpCopy();string blocked=WorkBlocked(top,null);if(blocked!=null) throw new TaskFail(blocked);
            if((string)record["phase"]=="returning")
            {
                if(ba.GetBlock(top).Code.Path=="linen-normal-down")
                    foreach(object s in DigBlock(top,new string[3],null,false,BreakWhy.Own)) yield return s;
                foreach(object s in PickupSkill("=linen-normal-down",5)) yield return s;
                yield break;
            }
            if((string)record["phase"]=="new")
            {
                var barrel=ba.GetBlockEntity(pos) as BlockEntityBarrel;
                if(barrel==null || barrel.Sealed || barrel.Inventory[1].Itemstack?.Collectible.Code.Path!="cottagecheeseportion"
                    || barrel.Inventory[1].StackSize/LiquidUnits(barrel.Inventory[1].Itemstack)<25)
                    throw new TaskFail("cheese requires 25 L cottage cheese in one open barrel");
                if(ba.GetBlock(top).Id!=0) throw new TaskFail("cheese table is occupied","busy");
                var linen=ProductionItem("linen-normal-down");
                PlayAnim("interactstatic");yield return .8;StopAnim("interactstatic");
                record["phase"]="bundling";SaveProduction(record);
                EnumHandHandling handling=EnumHandHandling.NotHandled;
                linen.Itemstack.Collectible.OnHeldInteractStart(linen,bot,new BlockSelection{Position=pos,Face=BlockFacing.UP},null,true,ref handling);
                StoreLookClose(pos);                // it saw into the barrel it took from (StoreLooks.cs)
                if(CountCarried(Matcher("=curdbundle"))==0) throw new TaskFail("linen did not take curds from barrel");
                record["phase"]="placing";SaveProduction(record);
            }
            if((string)record["phase"]=="bundling") throw new TaskFail("uncertain curd transfer; inspect carried bundle and barrel");
            if((string)record["phase"]=="placing")
            {
                if(!(ba.GetBlockEntity(top) is BECheeseCurdsBundle))
                {
                    var cells=new JArray();cells.Add(new JArray(top.X,top.Y,top.Z,"curdbundle"));
                    foreach(object s in PlaceSkill(new JObject{["cells"]=cells,["lay"]=false})) yield return s;
                }
                record["phase"]="working";SaveProduction(record);
            }
            var bundle=ba.GetBlockEntity(top) as BECheeseCurdsBundle;
            if(bundle==null) throw new TaskFail("curd bundle missing from table");
            foreach(object s in ReachToUse(table)) yield return s;
            if(bundle.Rotten || bundle.Inventory.Empty) throw new TaskFail("curds spoiled; no cheese produced");
            if(bundle.State==EnumCurdsBundleState.Bundled)
            {
                var stick=ProductionItem("stick");stick.TakeOut(1);stick.MarkDirty();
                bundle.State=EnumCurdsBundleState.BundledStick;SaveBag();
            }
            if(bundle.State==EnumCurdsBundleState.BundledStick)
            {
                if(!bundle.Squuezed) ProductionCall(bundle,"StartSqueeze",new object[]{null});
                while(!bundle.Squuezed)
                {
                    if(ba.GetBlockEntity(top)!=bundle || bundle.Rotten) throw new TaskFail("curd bundle changed");
                    PlayAnim("interactstatic");yield return .25;
                }
                StopAnim("interactstatic");
                bundle.State=EnumCurdsBundleState.Opened;
                var rest=PutInBag(new ItemStack(sapi.World.GetItem(new AssetLocation("stick"))));
                if(rest!=null) sapi.World.SpawnItemEntity(rest,top.ToVec3d());SaveBag();
            }
            if(bundle.State==EnumCurdsBundleState.Opened)
            {
                var salt=ProductionItem("salt",5);salt.TakeOut(5);salt.MarkDirty();
                bundle.State=EnumCurdsBundleState.OpenedSalted;SaveBag();
            }
            if(bundle.State!=EnumCurdsBundleState.OpenedSalted) throw new TaskFail("curds not squeezed and salted");
            record["phase"]="collecting";SaveProduction(record);
            // Player extraction replaces the consumed curd bundle with its linen.
            var cheese=new ItemStack(sapi.World.GetItem(new AssetLocation("rawcheese-salted")));
            ba.SetBlock(sapi.World.GetBlock(new AssetLocation("linen-normal-down")).Id,top);
            var remainder=PutInBag(cheese);if(remainder!=null) sapi.World.SpawnItemEntity(remainder,top.ToVec3d());SaveBag();
            record["phase"]="returning";SaveProduction(record);
            foreach(object s in DigBlock(top,new string[3],null,false,BreakWhy.Own)) yield return s;
            foreach(object s in PickupSkill("=linen-normal-down",5)) yield return s;
        }

        IEnumerable<object> ProductionRipen(JObject recipe,JObject record)
        {
            var pos=ProductionPos(record);var be=sapi.World.BlockAccessor.GetBlockEntity(pos) as BlockEntityContainer;
            if(be==null) throw new TaskFail("ripening shelf missing");
            if((string)record["phase"]=="new")
            {
                int index=-1;for(int i=0;i<be.Inventory.Count;i++) if(be.Inventory[i].Empty){index=i;break;}
                if(index<0) throw new TaskFail("ripening shelf is full","busy");
                var input=ProductionItem((string)recipe["input"]);
                record["slot"]=index;record["phase"]="loading";SaveProduction(record);
                ProductionLoad(input,be.Inventory[index],1);be.MarkDirty(true);
                record["phase"]="working";SaveProduction(record);
            }
            if((string)record["phase"]=="loading") throw new TaskFail("uncertain shelf transfer; inspect saved slot");
            var slot=be.Inventory[(int)record["slot"]];
            while(!slot.Empty && slot.Itemstack.Collectible.Code.Path==(string)recipe["input"])
            {
                if(sapi.World.BlockAccessor.GetBlockEntity(pos)!=be) throw new TaskFail("ripening shelf removed");
                // Native transition calculation uses elapsed game time and the
                // shelf's own cellar/temperature multipliers, never forced age.
                slot.Itemstack.Collectible.UpdateAndGetTransitionStates(sapi.World,slot);
                if(slot.Itemstack?.Collectible.Code.Path==(string)recipe["input"]
                    && slot.Itemstack.Collectible.GetTransitionRateMul(sapi.World,slot,EnumTransitionType.Ripen)<=0)
                    throw new TaskFail("shelf is unsuitable for ripening: improve cellar conditions; cheese remains in its saved slot");
                be.MarkDirty(true);Progress("ripening "+(string)recipe["input"]+" on shelf "+P(pos));yield return 10.0;
            }
            if(slot.Empty || slot.Itemstack.Collectible.Code.Path!=(string)recipe["output"])
                throw new TaskFail("ripening produced another result or spoiled; inspect cellar conditions");
            foreach(object s in ReachToUse(pos)) yield return s;
            record["phase"]="collecting";SaveProduction(record);ProductionTake(slot);be.MarkDirty(true);
        }
    }
}
