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
        IEnumerable<object> ProductionWeld(JObject recipe,JObject record)
        {
            var forge=ProductionPos(record);BlockPos at;
            if(record["workAt"] is JArray saved) at=new BlockPos((int)saved[0],(int)saved[1],(int)saved[2],0);
            else
            {
                at=PickAnvilPlace(forge,new JObject());record["workAt"]=new JArray(at.X,at.Y,at.Z);
                record["phase"]="working";SaveProduction(record);
            }
            if((string)record["phase"]!="collecting" && sapi.World.BlockAccessor.GetBlock(at).Code.Path!=(string)recipe["output"])
                foreach(object s in WeldAnvilSkill(new JObject{["at"]=record["workAt"].DeepClone(),["metal"]=recipe["metal"],["forge"]=record["pos"].DeepClone()})) yield return s;
            record["phase"]="collecting";SaveProduction(record);
            var anvil=BlockEntityAt<BlockEntityAnvil>(at);
            if(anvil!=null)
            {
                if(anvil.WorkItemStack!=null || anvil.Block.Code.Path!=(string)recipe["output"]) throw new TaskFail("welded anvil is in use; leave it intact");
                foreach(object s in DigBlock(at,new string[3],()=>BlockEntityAt<BlockEntityAnvil>(at)==anvil && anvil.WorkItemStack==null ? null:"anvil changed",false,BreakWhy.Own)) yield return s;
            }
            foreach(object s in PickupSkill("="+(string)recipe["output"],5)) yield return s;
        }

        IEnumerable<object> ProductionCharcoal(JObject recipe,JObject record)
        {
            var pilePos=ProductionPos(record);var lid=pilePos.UpCopy();var ba=sapi.World.BlockAccessor;
            if((string)record["phase"]=="new")
            {
                if(ba.GetBlock(pilePos).Id==0)
                {
                    var cells=new JArray();cells.Add(new JArray(pilePos.X,pilePos.Y,pilePos.Z));
                    foreach(object s in PlaceSkill(new JObject{["cells"]=cells,["what"]="firewood",["n"]=32,["lay"]=true})) yield return s;
                }
                if(!IsFirewoodPile(ba,pilePos)) throw new TaskFail("charcoal requires a prepared firewood pile in a covered pit");
                var gs=ba.GetBlockEntity(pilePos) as BlockEntityGroundStorage;
                if(gs.Inventory[0].StackSize!=32) throw new TaskFail("this charcoal batch requires a 32-firewood pile");
                record["coverBefore"]=ba.GetBlock(lid.UpCopy()).Code.Path;
                record["phase"]="working";SaveProduction(record);
            }
            if((string)record["phase"]=="working")
            {
                if(IsFirewoodPile(ba,pilePos))
                {
                    // The cover's gaps filled with earth first, as a player closes the pit (07.11 «Брод» №57: Мирослав's anvil
                    // stood «the pit is not closed: 5 gaps» and paused, the gaps never filled).
                    var covered=new string[1];
                    foreach(object s in CoverPitGaps(lid,covered)) yield return s;
                    foreach(object s in CharcoalSkill(new JObject{["at"]=new JArray(lid.X,lid.Y,lid.Z)})) yield return s;
                }
                if(ba.GetBlockEntity(lid) is BlockEntityCharcoalPit)
                {
                    // It smoulders by itself for hours: not stood by (15.11 «Проба», Ярополк ~20 min «waiting for native
                    // smouldering»). Recorded in works.json by CharcoalSkill; the batch is taken up again when it is done.
                    if(!WorkKnown(lid)) RecordWork("charcoal",lid,"firewood smouldering",18.5);   // (one lit before the list knew it)
                    job.Status="the charcoal pit at "+P(lid)+" smoulders by itself";
                    record["burns"]=true;
                    yield break;
                }
                if(!ba.GetBlock(pilePos).Code.Path.StartsWith("charcoalpile")) throw new TaskFail("charcoal pit did not produce charcoal; inspect enclosure");
                record["phase"]="collecting";SaveProduction(record);
            }
            // Open only this batch's cap, then collect every native layer. A
            // charcoal pile drops one layer per interaction, not the whole pile.
            var cap=lid.UpCopy();
            foreach(var p in new[]{cap,lid})
            {
                var block=ba.GetBlock(p);
                if(block.Id==0) continue;
                bool ownCover=p.Equals(cap) && ((string)record["coverBefore"]==block.Code.Path
                    || (string)record["coverBefore"]=="air" && block.BlockMaterial==EnumBlockMaterial.Soil);
                if(!ownCover && !(block is BlockCharcoalPit) && !(block is BlockFirepit))
                    throw new TaskFail("charcoal access cover changed; inspect before removing it at "+P(p));
                int expected=block.Id;
                foreach(object s in DigBlock(p,new string[3],()=>ba.GetBlock(p).Id==expected?null:"pit cover changed",false,BreakWhy.Own)) yield return s;
            }
            while(ba.GetBlock(pilePos).Code.Path.StartsWith("charcoalpile"))
                foreach(object s in DigBlock(pilePos,new string[3],()=>ba.GetBlock(pilePos).Code.Path.StartsWith("charcoalpile")?null:"charcoal pile changed",false,BreakWhy.Own)) yield return s;
            foreach(object s in PickupSkill("=charcoal",5)) yield return s;
        }
    }
}
