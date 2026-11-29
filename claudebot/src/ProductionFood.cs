using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    public partial class ClaudeBotSystem
    {
        IEnumerable<object> ProductionMeal(JObject recipe,JObject record)
        {
            var pos=ProductionPos(record);
            var fire=BlockEntityAt<BlockEntityFirepit>(pos);
            if(fire==null) throw new TaskFail("cooking firepit missing");
            if((string)record["phase"]=="new")
            {
                var check=CheckMeal(new JObject{["slots"]=recipe["slots"].DeepClone(),["pot"]=recipe["pot"],["servings"]=1});
                if(!(bool)check["valid"] || (string)check["recipe"]!=(string)recipe["mealRecipe"]) throw new TaskFail("exported meal recipe no longer matches the game: "+(string)check["reason"]);
                if(!fire.Inventory[1].Empty || !fire.Inventory[2].Empty) throw new TaskFail("cooking firepit occupied","busy");
                for(int i=3;i<7;i++) if(!fire.Inventory[i].Empty) throw new TaskFail("cooking slots occupied","busy");
                record["phase"]="loading";SaveProduction(record);
            }
            if((string)record["phase"]=="loading")
            {
                if(fire.Inventory[1].Empty) ProductionLoad(ProductionItem((string)recipe["pot"]),fire.Inventory[1],1);
                if(fire.Inventory[1].Itemstack.Collectible.Code.Path!=(string)recipe["pot"]) throw new TaskFail("cooking pot changed");
                for(int i=0;i<((JArray)recipe["slots"]).Count;i++)
                {
                    string code=(string)recipe["slots"][i];var slot=fire.Inventory[3+i];
                    if(!slot.Empty && (slot.StackSize!=1 || slot.Itemstack.Collectible.Code.Path!=code)) throw new TaskFail("cooking ingredient changed");
                    if(slot.Empty) ProductionLoad(ProductionItem(code),slot,1);
                    fire.MarkDirty(true);yield return .4;
                }
                var parts=new ItemStack[4];for(int i=0;i<4;i++) parts[i]=fire.Inventory[3+i].Itemstack;
                var matched=((BlockCookingContainer)fire.Inventory[1].Itemstack.Collectible).GetMatchingCookingRecipe(sapi.World,parts,out int portions);
                if(matched==null || matched.Code!=(string)recipe["mealRecipe"] || portions!=1) throw new TaskFail("cooking ingredients do not match the exported recipe");
                record["phase"]="working";SaveProduction(record);
            }
            while(fire.Inventory[2].Empty)
            {
                if(BlockEntityAt<BlockEntityFirepit>(pos)!=fire || fire.Inventory[1].Empty) throw new TaskFail("cooking batch missing");
                if(fire.Inventory[0].StackSize<2) Feed(fire,2);
                if(!fire.IsBurning) foreach(object s in LightFirepit(pos)) yield return s;
                Progress("cooking "+(string)recipe["mealRecipe"]);yield return 1.0;
            }
            if(fire.Inventory[2].Itemstack.Collectible.Code.Path!=(string)recipe["output"]) throw new TaskFail("unexpected cooking output");
            record["phase"]="collecting";SaveProduction(record);ProductionTake(fire.Inventory[2]);fire.MarkDirty(true);
        }

        IEnumerable<object> ProductionPie(JObject recipe,JObject record)
        {
            var o=new JObject{["table"]=record["pos"].DeepClone(),["fill"]=recipe["input"],["top"]=true,["wood"]=10};
            // PieSkill continues the real pie on the table. Baking has its own
            // native resume adapter; never form a new pie while one is in an oven.
            if((string)record["phase"]=="new" || (string)record["phase"]=="forming")
            {
                record["phase"]="forming";SaveProduction(record);o["bake"]=false;
                foreach(object s in PieSkill(o)) yield return s;
                record["phase"]="baking";SaveProduction(record);
            }
            if(record["oven"]==null)
            {
                var oven=BlockToUse(new JObject(),"oven",b=>b is BlockClayOven,"clay oven");
                var be=oven==null?null:OvenAt(oven);
                if(be==null || OvenBakeables(be)>0) throw new TaskFail("pie needs an empty clay oven","busy");
                record["oven"]=new JArray(oven.X,oven.Y,oven.Z);SaveProduction(record);
            }
            foreach(object s in BakeSkill(new JObject{["what"]="pie",["n"]=1,["wood"]=10,["resume"]=true,["oven"]=record["oven"].DeepClone()})) yield return s;
        }
    }
}
