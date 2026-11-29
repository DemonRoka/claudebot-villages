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
        IEnumerable<object> ProductionBloom(JObject recipe,JObject record)
        {
            var pos=ProductionPos(record);
            if((string)record["phase"]=="new")
            {
                var be=BlockEntityAt<BlockEntityBloomery>(pos);
                if(be==null && sapi.World.BlockAccessor.GetBlock(pos).Id==0)
                {
                    foreach(object s in BloomerySkill(new JObject{["pos"]=record["pos"].DeepClone(),["action"]="build"})) yield return s;
                    be=BlockEntityAt<BlockEntityBloomery>(pos);
                }
                if(be==null || be.IsBurning || !BloomInv(be)[1].Empty || !BloomInv(be)[2].Empty)
                    throw new TaskFail("bloomery is missing or occupied","busy");
                record["phase"]="working";SaveProduction(record);
            }
            if((string)record["phase"]=="working")
            {
                var be=BlockEntityAt<BlockEntityBloomery>(pos);
                if(be==null) throw new TaskFail("loaded bloomery missing");
                if(!be.IsBurning && BloomInv(be)[2].Empty)
                    foreach(object s in BloomerySkill(new JObject { ["pos"]=record["pos"].DeepClone(),["what"]=recipe["input"],
                        ["n"]=recipe["needs"][0]["n"],["action"]="start" })) yield return s;
                if(be.IsBurning)
                {
                    // It smelts 10 game hours by itself: the resident is free meanwhile (15.11 parked.py). BloomerySkill
                    // recorded it in works.json; the batch is taken up again when the bloom is done.
                    if(!WorkKnown(pos)) RecordWork("bloomery",pos,"smelting",10.0);     // (one lit before the list knew it)
                    job.Status="the bloomery at "+P(pos)+" smelts by itself";
                    record["burns"]=true;
                    yield break;
                }
                record["phase"]="collecting";SaveProduction(record);
            }
            if(BlockEntityAt<BlockEntityBloomery>(pos)!=null)
                foreach(object s in BloomerySkill(new JObject { ["pos"]=record["pos"].DeepClone(),["action"]="take" })) yield return s;
            else foreach(object s in PickupSkill("="+(string)recipe["output"],5)) yield return s;
        }

        IEnumerable<object> ProductionCoalLoad(BlockPos pos,string code,int target)
        {
            string why=WorkBlocked(pos,null);if(why!=null) throw new TaskFail(why);
            var ba=sapi.World.BlockAccessor;
            // An empty cell has no selection box. Aim at its supporting block
            // to place the first piece, then at the actual pile for refills.
            foreach(object s in ReachToUse(ba.GetBlock(pos).Id==0 ? pos.DownCopy() : pos)) yield return s;
            var pile=ba.GetBlockEntity(pos) as BlockEntityCoalPile;
            if(pile==null)
            {
                if(ba.GetBlock(pos).Id!=0 || ba.GetBlock(pos.DownCopy()).Id==0 || AnyoneIn(pos)) throw new TaskFail("coal pile site is obstructed: "+P(pos));
                ProductionItem(code);
                ba.SetBlock(sapi.World.GetBlock(new AssetLocation("coalpile")).Id,pos);
                pile=ba.GetBlockEntity(pos) as BlockEntityCoalPile;
            }
            if(pile==null || (!((InventoryBase)ProductionRead(pile,"inventory"))[0].Empty && ((InventoryBase)ProductionRead(pile,"inventory"))[0].Itemstack.Collectible.Code.Path!=code))
                throw new TaskFail("coal pile contains another fuel");
            while(((InventoryBase)ProductionRead(pile,"inventory"))[0].StackSize<target)
            {
                var slot=ProductionItem(code);
                int n=Math.Min(target-((InventoryBase)ProductionRead(pile,"inventory"))[0].StackSize,slot.StackSize);
                PlayAnim("interactstatic");yield return .8;StopAnim("interactstatic");
                ProductionLoad(slot,((InventoryBase)ProductionRead(pile,"inventory"))[0],n);ProductionCall(pile,"TriggerPileChanged");pile.MarkDirty(true);
            }
        }

        IEnumerable<object> ProductionCoke(JObject recipe,JObject record)
        {
            var doorPos=ProductionPos(record);var ba=sapi.World.BlockAccessor;
            var door=ba.GetBlock(doorPos) as BlockCokeOvenDoor;
            if(door==null) throw new TaskFail("coke oven door missing");
            BlockPos inside=null;
            if(record["inside"] is JArray saved) inside=new BlockPos((int)saved[0],(int)saved[1],(int)saved[2],0);
            if(inside==null)
            {
                foreach(var face in BlockFacing.HORIZONTALS)
                {
                    var p=doorPos.AddCopy(face);
                    if(ba.GetBlock(p).Id==0 && (ba.GetBlock(p.UpCopy()).Attributes?["cokeOvenViable"].AsBool(false) ?? false))
                    {
                        if(inside!=null) throw new TaskFail("ambiguous coke oven chamber");
                        inside=p;
                    }
                }
                if(inside==null) throw new TaskFail("no empty chamber behind coke oven door");
                record["inside"]=new JArray(inside.X,inside.Y,inside.Z);
                record["phase"]="loading";SaveProduction(record);
            }
            if((string)record["phase"]=="loading")
            {
                if(door.Variant["state"]=="closed") door.OnBlockInteractStart(sapi.World,null,new BlockSelection{Position=doorPos});
                foreach(object s in ProductionCoalLoad(inside,(string)recipe["input"],16)) yield return s;
                door=(BlockCokeOvenDoor)ba.GetBlock(doorPos);
                if(door.Variant["state"]!="closed") door.OnBlockInteractStart(sapi.World,null,new BlockSelection{Position=doorPos});
                record["phase"]="working";SaveProduction(record);
            }
            var pile=ba.GetBlockEntity(inside) as BlockEntityCoalPile;
            if(pile==null) throw new TaskFail("coking charge missing");
            if(((InventoryBase)ProductionRead(pile,"inventory"))[0].Itemstack?.Collectible.Code.Path!=(string)recipe["output"])
            {
                if(!(bool)ProductionCall(pile,"TestCokable")) throw new TaskFail("coke oven is not sealed or refractory lining is incomplete; fuel preserved");
                if(!pile.IsBurning) foreach(object s in ProductionIgnite(()=>pile.TryIgnite())) yield return s;
                while(((InventoryBase)ProductionRead(pile,"inventory"))[0].Itemstack?.Collectible.Code.Path!=(string)recipe["output"])
                {
                    if(ba.GetBlockEntity(inside)!=pile || !(bool)ProductionCall(pile,"TestCokable")) throw new TaskFail("coke oven changed during coking");
                    Progress("coking: sealed charge at "+P(inside));yield return 3.0;
                }
            }
            record["phase"]="collecting";SaveProduction(record);
            door=(BlockCokeOvenDoor)ba.GetBlock(doorPos);
            if(door.Variant["state"]=="closed") door.OnBlockInteractStart(sapi.World,null,new BlockSelection{Position=doorPos});
            ProductionTake(((InventoryBase)ProductionRead(pile,"inventory"))[0]);if(((InventoryBase)ProductionRead(pile,"inventory"))[0].Empty) ba.SetBlock(0,inside);
        }

        IEnumerable<object> ProductionFurnaceRetreat(BlockPos furnace)
        {
            if(bot.ServerPos.XYZ.DistanceTo(furnace.ToVec3d())>=5) yield break;
            BlockPos best=null;double distance=double.MaxValue;
            for(int dx=-7;dx<=7;dx++) for(int dz=-7;dz<=7;dz++) for(int dy=-3;dy<=0;dy++)
            {
                if(dx*dx+dz*dz<25 || dx*dx+dz*dz>49) continue;
                var p=furnace.AddCopy(dx,dy,dz);
                if(!Standable(p) || OthersIn(p)) continue;
                double d=bot.ServerPos.XYZ.DistanceTo(p.ToVec3d());
                if(d<distance){best=p;distance=d;}
            }
            if(best==null) throw new TaskFail("no safe waiting spot outside cementation furnace heat; provide access at least five blocks away");
            foreach(object s in WalkTo(new Vec3d(best.X+.5,best.Y,best.Z+.5),.2)) yield return s;
        }

        IEnumerable<object> ProductionCement(JObject recipe,JObject record)
        {
            var pos=ProductionPos(record);var ba=sapi.World.BlockAccessor;
            if(ba.GetBlockEntity(pos)==null && ba.GetBlock(pos) is BlockStoneCoffinSection section)
            {
                var master=pos.AddCopy(section.Orientation.Opposite);
                if(ba.GetBlockEntity(master) is BlockEntityStoneCoffin)
                {
                    pos=master;record["pos"]=new JArray(pos.X,pos.Y,pos.Z);SaveProduction(record);
                }
            }
            var coffin=ba.GetBlockEntity(pos) as BlockEntityStoneCoffin;
            if(coffin==null) throw new TaskFail("stone coffin missing");
            if((string)record["phase"]=="closing")
            {
                foreach(object s in PlaceSkill(new JObject{["cells"]=record["lids"].DeepClone(),["lay"]=false})) yield return s;
                yield break;
            }
            if((string)record["phase"]=="new")
            {
                if(!coffin.Inventory[1].Empty) throw new TaskFail("stone coffin already occupied","busy");
                if(!coffin.StructureComplete || !(bool)ProductionCall(coffin,"hasLid")) throw new TaskFail("cementation furnace or lids incomplete");
                var other=pos.AddCopy(((BlockStoneCoffinSection)coffin.Block).Orientation.Opposite);
                var lids=new JArray();foreach(var p in new[]{pos.UpCopy(),other.UpCopy()})
                    lids.Add(new JArray(p.X,p.Y,p.Z,ba.GetBlock(p).Code.Path));
                record["lids"]=lids;
                record["phase"]="loading";SaveProduction(record);
            }
            if((string)record["phase"]=="loading")
            {
                foreach(JArray lid in (JArray)record["lids"])
                {
                    var p=new BlockPos((int)lid[0],(int)lid[1],(int)lid[2],0);
                    if(ba.GetBlock(p).Id==0) continue;
                    if(ba.GetBlock(p).Code.Path!=(string)lid[3]) throw new TaskFail("coffin lid changed");
                    foreach(object s in DigBlock(p,new string[3],null,false,BreakWhy.Own)) yield return s;
                    foreach(object s in PickupSkill("="+(string)lid[3],5)) yield return s;
                }
                // The same alternating layers and acceptance methods as a player.
                while(!coffin.IsFull)
                {
                    bool coal=coffin.IngotCount/4>=coffin.CoalLayerCount;
                    var slot=ProductionItem(coal?"charcoal":(string)recipe["input"],coal?8:1);
                    PlayAnim("interactstatic");yield return .8;StopAnim("interactstatic");
                    if(!(bool)ProductionCall(coffin,coal?"AddCoal":"AddIngot",slot)) throw new TaskFail("stone coffin refused layer; existing layers preserved");
                    slot.MarkDirty();SaveBag();
                }
                foreach(object s in PlaceSkill(new JObject{["cells"]=record["lids"].DeepClone(),["lay"]=false})) yield return s;
                record["phase"]="working";SaveProduction(record);
            }
            while((string)record["phase"]!="collecting" && coffin.Inventory[1].Itemstack?.Collectible.Code.Path!=(string)recipe["output"])
            {
                if(ba.GetBlockEntity(pos)!=coffin || !coffin.StructureComplete || !(bool)ProductionCall(coffin,"hasLid"))
                    throw new TaskFail("cementation furnace damaged or opened; charge preserved");
                foreach(var p in coffin.FuelPositions)
                {
                    var fuel=ba.GetBlockEntity(p) as BlockEntityCoalPile;
                    if(fuel==null || ((InventoryBase)ProductionRead(fuel,"inventory"))[0].StackSize<4)
                    {
                        foreach(object s in ProductionCoalLoad(p,"charcoal",16)) yield return s;
                        fuel=ba.GetBlockEntity(p) as BlockEntityCoalPile;
                    }
                    if(!fuel.IsBurning)
                    {
                        foreach(object s in ReachToUse(p)) yield return s;
                        foreach(object s in ProductionIgnite(()=>fuel.TryIgnite())) yield return s;
                    }
                }
                foreach(object s in ProductionFurnaceRetreat(pos)) yield return s;
                Progress("cementation: "+((double)ProductionRead(coffin,"progress")*100).ToString("0.0")+"%; fuel checked");
                yield return 5.0;
            }
            while((bool)ProductionRead(coffin,"receivesHeat"))
            {
                foreach(object s in ProductionFurnaceRetreat(pos)) yield return s;
                Progress("cementation complete: waiting outside the furnace until fuel burns out safely");yield return 5.0;
            }
            foreach(object s in FetchTo("tongs",true,16)) yield return s;
            foreach(object s in ReachToUse(pos)) yield return s;
            record["phase"]="collecting";SaveProduction(record);
            foreach(JArray lid in (JArray)record["lids"])
            {
                var p=new BlockPos((int)lid[0],(int)lid[1],(int)lid[2],0);
                if(ba.GetBlock(p).Id==0) continue;
                if(ba.GetBlock(p).Code.Path!=(string)lid[3]) throw new TaskFail("coffin lid changed before collection");
                foreach(object s in DigBlock(p,new string[3],null,false,BreakWhy.Own)) yield return s;
                foreach(object s in PickupSkill("="+(string)lid[3],5)) yield return s;
            }
            ProductionTake(coffin.Inventory[1]);ProductionTake(coffin.Inventory[0]);
            ProductionWrite(coffin,"processComplete",false);ProductionWrite(coffin,"progress",0d);
            ProductionCall(coffin,"updateSelectiveElements");coffin.MarkDirty(true);
            record["phase"]="closing";SaveProduction(record);
            foreach(object s in PlaceSkill(new JObject{["cells"]=record["lids"].DeepClone(),["lay"]=false})) yield return s;
        }
    }
}
